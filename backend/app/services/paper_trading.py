import asyncio
import itertools
import json
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, TypeVar

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.market_ingest import market_ingest, CRYPTO_MAP
from app.services.universe import INDIAN_STOCKS_MAP
from app.schemas.schemas import PaperOrderRequest, PaperPortfolioResponse, PaperPositionResponse
from app.models.entities import PaperBook

T = TypeVar("T")

MIS_LEVERAGE = 5
QTY_EPSILON = 1e-9  # treat float dust left after selling crypto as zero
IST = timezone(timedelta(hours=5, minutes=30))


def _ist_time(moment: Optional[datetime] = None) -> str:
    """Order-history display time in IST; audit timestamps stay UTC."""
    moment = moment or datetime.utcnow()
    return moment.replace(tzinfo=timezone.utc).astimezone(IST).strftime("%I:%M %p")


def _usd_inr() -> Optional[float]:
    """Return the live USD/INR rate, or ``None`` when it is unavailable."""
    try:
        rate = market_ingest.get_usd_inr_rate()
        if rate and rate > 0:
            return float(rate)
    except Exception:
        pass
    return None


def _fx(symbol: str) -> Optional[float]:
    """Multiplier from the instrument's quote currency to INR (cash is INR)."""
    if symbol.endswith("USDT"):
        return _usd_inr()
    return 1.0


def _ccy(symbol: str) -> str:
    return "$" if symbol.endswith("USDT") else "₹"


def _fmt_qty(qty: float) -> str:
    return str(int(qty)) if float(qty).is_integer() else f"{qty:.8f}".rstrip("0")


class PaperTradingEngine:
    def __init__(self):
        self.initial_capital: float = 1000000.0
        self.cash: float = self.initial_capital
        self.realized_pnl: float = 0.0
        self.positions: Dict[str, Dict] = {}
        self.orders: List[Dict] = []
        self.pending_orders: List[Dict] = []
        self._ids = itertools.count(1)

    # ----------------------------------------------------------------
    # Persistence: the whole book round-trips through a plain dict
    # ----------------------------------------------------------------
    def to_state(self) -> Dict:
        next_id = next(self._ids)
        self._ids = itertools.count(next_id)  # peeking consumed one id; put it back
        return {
            "version": 1,
            "cash": self.cash,
            "realized_pnl": self.realized_pnl,
            "positions": self.positions,
            "orders": self.orders[:200],  # keep the saved history bounded
            "pending_orders": self.pending_orders,
            "next_id": next_id,
        }

    @classmethod
    def from_state(cls, state: Optional[Dict]) -> "PaperTradingEngine":
        engine = cls()
        if state:
            engine.cash = float(state.get("cash", engine.initial_capital))
            engine.realized_pnl = float(state.get("realized_pnl", 0.0))
            engine.positions = dict(state.get("positions", {}))
            engine.orders = list(state.get("orders", []))
            engine.pending_orders = list(state.get("pending_orders", []))
            engine._ids = itertools.count(int(state.get("next_id", 1)))
        return engine

    # ----------------------------------------------------------------
    # Guards
    # ----------------------------------------------------------------
    @staticmethod
    def _is_crypto(symbol: str) -> bool:
        return symbol in CRYPTO_MAP

    def _validate(self, req: PaperOrderRequest) -> None:
        sym = req.symbol
        if sym not in INDIAN_STOCKS_MAP and not self._is_crypto(sym):
            raise ValueError(f"{sym} is not a tradable instrument. Pick a listed NSE stock or crypto pair.")
        if not self._is_crypto(sym) and not float(req.qty).is_integer():
            raise ValueError("Stock quantity must be a whole number of shares.")
        if self._is_crypto(sym) and req.product == "MIS":
            raise ValueError("Intraday (MIS) is only available for NSE stocks. Use Delivery (CNC) for crypto.")

    @staticmethod
    def _live_price(symbol: str) -> float:
        quote = market_ingest.get_quote(symbol)
        if not quote or quote.is_synthetic or not quote.price or quote.price <= 0:
            raise ValueError(f"No verified live price for {symbol} right now. Please try again shortly.")
        return float(quote.price)

    # ----------------------------------------------------------------
    # Core fill: the only place cash and positions change
    # ----------------------------------------------------------------
    def _fill(self, sym: str, side: str, prod: str, qty: float, price: float,
              status: str = "EXECUTED", order_type: str = "MARKET",
              order_id: Optional[int] = None, limit_price: Optional[float] = None,
              placed_at: Optional[str] = None) -> Optional[float]:
        fx = _fx(sym)
        if fx is None:
            raise ValueError("Live USD/INR rate unavailable. Crypto fills are paused until the FX feed recovers.")
        pos_key = f"{sym}_{prod}"
        profit: Optional[float] = None

        if side == "BUY":
            value_inr = qty * price * fx
            margin_req = value_inr / MIS_LEVERAGE if prod == "MIS" else value_inr
            if self.cash < margin_req:
                raise ValueError(
                    f"Insufficient virtual cash! Required: ₹{margin_req:,.2f}, Available: ₹{self.cash:,.2f}"
                )
            self.cash -= margin_req
            existing = self.positions.get(pos_key)
            if existing:
                new_qty = existing["qty"] + qty
                existing["buy_price"] = round(
                    (existing["buy_price"] * existing["qty"] + price * qty) / new_qty, 8
                )
                existing["qty"] = new_qty
            else:
                self.positions[pos_key] = {"symbol": sym, "product": prod, "qty": qty, "buy_price": price}
        else:  # SELL
            existing = self.positions.get(pos_key)
            if not existing or existing["qty"] + QTY_EPSILON < qty:
                raise ValueError(f"You do not hold {_fmt_qty(qty)} units of {sym} ({prod}) to sell.")
            profit = round((price - existing["buy_price"]) * qty * fx, 2)
            cost_inr = existing["buy_price"] * qty * fx
            margin_to_return = cost_inr / MIS_LEVERAGE if prod == "MIS" else cost_inr
            self.cash += margin_to_return + profit
            self.realized_pnl += profit
            existing["qty"] -= qty
            if existing["qty"] <= QTY_EPSILON:
                del self.positions[pos_key]

        now = datetime.utcnow()
        if order_id is None:
            order_id = next(self._ids)
            self._ids = itertools.count(max(order_id + 1, next(self._ids)))
        self.orders.insert(0, {
            "id": order_id,
            "time": _ist_time(now),
            "placed_at": placed_at or now.isoformat(),
            "filled_at": now.isoformat(),
            "side": side,
            "symbol": sym,
            "product": prod,
            "order_type": order_type,
            "qty": qty,
            "price": price,
            "limit_price": limit_price,
            "status": status,
            "pnl": profit,
        })
        return profit

    # ----------------------------------------------------------------
    # Pending LIMIT orders
    # ----------------------------------------------------------------
    @staticmethod
    def _limit_reached(side: str, ltp: float, limit: float) -> bool:
        # BUY limit: fill at or below your price. SELL limit: at or above it.
        return ltp <= limit if side == "BUY" else ltp >= limit

    def _process_pending(self) -> bool:
        """Process resting limits with verified prices. Return True on any change."""
        still_pending: List[Dict] = []
        changed = False
        for order in self.pending_orders:
            try:
                ltp = self._live_price(order["symbol"])
            except ValueError:
                still_pending.append(order)  # no verified price yet; keep waiting
                continue
            if not self._limit_reached(order["side"], ltp, order["price"]):
                still_pending.append(order)
                continue
            try:
                # Fill at the better of the verified market price and the
                # limit: if price gapped past the limit, execute at market.
                limit = float(order["price"])
                fill_price = min(ltp, limit) if order["side"] == "BUY" else max(ltp, limit)
                self._fill(
                    order["symbol"], order["side"], order["product"],
                    order["qty"], fill_price,
                    status="EXECUTED", order_type="LIMIT",
                    order_id=int(order["id"]), limit_price=limit,
                    placed_at=order.get("placed_at") or order.get("time"),
                )
                changed = True
            except ValueError as e:
                self.orders.insert(0, {
                    **order,
                    "status": "REJECTED",
                    "reason": str(e),
                    "pnl": None,
                    "time": _ist_time(),
                    "filled_at": datetime.utcnow().isoformat(),
                    "limit_price": float(order["price"]),
                })
                changed = True
        self.pending_orders = still_pending
        return changed

    # ----------------------------------------------------------------
    # Public API (called by routes/paper_trading.py)
    # ----------------------------------------------------------------
    def get_portfolio(self) -> PaperPortfolioResponse:
        self._process_pending()
        positions_res: List[PaperPositionResponse] = []
        unrealized_pnl = 0.0
        margin_used = 0.0

        for pos in self.positions.values():
            sym, qty, buy_price = pos["symbol"], pos["qty"], pos["buy_price"]
            fx = _fx(sym)
            if fx is None:
                raise ValueError(
                    "Live USD/INR rate unavailable. Crypto portfolio valuation is paused "
                    "until the verified FX feed recovers."
                )
            quote = market_ingest.get_quote(sym)
            if not quote or quote.is_synthetic or not quote.price or quote.price <= 0:
                raise ValueError(
                    f"No verified live price for {sym}. Portfolio valuation is paused "
                    "until the market feed recovers."
                )
            ltp = float(quote.price)

            cost_inr = buy_price * qty * fx
            value_inr = ltp * qty * fx
            pnl = value_inr - cost_inr

            unrealized_pnl += pnl
            margin_used += cost_inr / MIS_LEVERAGE if pos["product"] == "MIS" else cost_inr

            positions_res.append(PaperPositionResponse(
                symbol=sym,
                product=pos["product"],
                qty=qty,
                avg_price=buy_price,
                ltp=ltp,
                current_value=round(value_inr, 2),
                pnl=round(pnl, 2),
                pnl_pct=round(pnl / cost_inr * 100, 2) if cost_inr > 0 else 0.0,
            ))

        return PaperPortfolioResponse(
            total_portfolio_value=round(self.cash + margin_used + unrealized_pnl, 2),
            cash_balance=round(self.cash, 2),
            margin_used=round(margin_used, 2),
            unrealized_pnl=round(unrealized_pnl, 2),
            realized_pnl=round(self.realized_pnl, 2),
            total_trades_count=len(self.orders),
            positions=positions_res,
            orders=[dict(o) for o in self.orders],
            pending_orders=[dict(o) for o in self.pending_orders],
            usd_inr_rate=_usd_inr(),
        )

    def execute_order(self, req: PaperOrderRequest) -> Dict:
        self._process_pending()
        self._validate(req)
        sym, side, prod, qty = req.symbol, req.side, req.product, req.qty
        ltp = self._live_price(sym)
        cur = _ccy(sym)

        if req.order_type == "MARKET" or self._limit_reached(side, ltp, req.price):
            # A LIMIT that is already marketable fills now at the live price,
            # which is equal to or better than the limit.
            placed = datetime.utcnow()
            profit = self._fill(
                sym, side, prod, qty, ltp, order_type=req.order_type,
                limit_price=req.price if req.order_type == "LIMIT" else None,
                placed_at=placed.isoformat(),
            )
            return {
                "success": True,
                "status": "EXECUTED",
                "price": ltp,
                "pnl": profit,
                "message": f"{side} {_fmt_qty(qty)}x {sym} executed @ {cur}{ltp:,.2f}",
            }

        # Resting LIMIT order: check it could fill today, then park it.
        if side == "SELL":
            held = self.positions.get(f"{sym}_{prod}", {}).get("qty", 0)
            if held + QTY_EPSILON < qty:
                raise ValueError(f"You do not hold {_fmt_qty(qty)} units of {sym} ({prod}) to sell.")
        else:
            fx = _fx(sym)
            if fx is None:
                raise ValueError(
                    "Live USD/INR rate unavailable. Crypto LIMIT orders are paused "
                    "until the verified FX feed recovers."
                )
            value_inr = qty * req.price * fx
            need = value_inr / MIS_LEVERAGE if prod == "MIS" else value_inr
            if self.cash < need:
                raise ValueError(f"Insufficient virtual cash! Required: ₹{need:,.2f}, Available: ₹{self.cash:,.2f}")

        placed = datetime.utcnow()
        order = {
            "id": next(self._ids),
            "time": _ist_time(placed),
            "placed_at": placed.isoformat(),
            "filled_at": None,
            "side": side,
            "symbol": sym,
            "product": prod,
            "order_type": "LIMIT",
            "qty": qty,
            "price": req.price,
            "limit_price": req.price,
            "status": "PENDING",
        }
        self.pending_orders.append(order)
        return {
            "success": True,
            "status": "PENDING",
            "order_id": order["id"],
            "message": (f"LIMIT {side} {_fmt_qty(qty)}x {sym} placed @ {cur}{req.price:,.2f}. "
                        f"It fills when the price reaches your limit (now {cur}{ltp:,.2f})."),
        }

    def cancel_order(self, order_id: int) -> Dict:
        for order in self.pending_orders:
            if order["id"] == order_id:
                self.pending_orders.remove(order)
                self.orders.insert(0, {**order, "status": "CANCELLED", "pnl": None,
                                       "time": _ist_time()})
                return {"success": True, "message": f"Cancelled LIMIT {order['side']} {order['symbol']}"}
        raise ValueError(f"No pending order with id {order_id}")

    def square_off_position(self, symbol: str, product: str) -> Dict:
        sym, prod = symbol.upper().strip(), product.upper().strip()
        pos = self.positions.get(f"{sym}_{prod}")
        if not pos:
            raise ValueError(f"No active position found for {sym} ({prod})")
        ltp = self._live_price(sym)
        profit = self._fill(sym, "SELL", prod, pos["qty"], ltp, status="SQUARED OFF")
        pnl_ccy = _ccy(sym)
        return {"success": True, "pnl": profit,
                "message": f"Squared off {sym} @ {pnl_ccy}{ltp:,.2f} (P&L: {pnl_ccy}{profit:+,.2f})"}

    def reset_account(self) -> Dict:
        self.cash = self.initial_capital
        self.realized_pnl = 0.0
        self.positions.clear()
        self.orders.clear()
        self.pending_orders.clear()
        return {"success": True, "message": "Paper portfolio reset to ₹10,00,000 cash balance"}



# --------------------------------------------------------------------
# Per-user books: load from the DB, run one operation, save it back.
# --------------------------------------------------------------------
_user_locks: Dict[str, asyncio.Lock] = {}


def _lock_for(user_id: str) -> asyncio.Lock:
    # One lock per user so two quick clicks can't both read the old cash
    # and overwrite each other's trade (a lost update).
    return _user_locks.setdefault(user_id, asyncio.Lock())


async def run_on_book(db: AsyncSession, user_id: str, operation: Callable[[PaperTradingEngine], T],
                      save: bool = True, save_if: Optional[Callable[[T], bool]] = None) -> T:
    async with _lock_for(user_id):
        res = await db.execute(select(PaperBook).where(PaperBook.user_id == user_id))
        row = res.scalars().first()
        engine = PaperTradingEngine.from_state(json.loads(row.state) if row else None)

        # Engine methods fetch quotes over the network (blocking), so keep
        # them off the event loop.
        result = await run_in_threadpool(operation, engine)

        if save and (save_if is None or save_if(result)):
            state = json.dumps(engine.to_state())
            if row:
                row.state = state
            else:
                db.add(PaperBook(user_id=user_id, state=state))
            await db.commit()
        return result


async def process_pending_books(db: AsyncSession) -> int:
    """Fill eligible resting limits for every user. Returns number of fills/rejections."""
    result = await db.execute(select(PaperBook.user_id))
    user_ids = [row[0] for row in result.all()]
    changed_books = 0
    for uid in user_ids:
        try:
            changed = await run_on_book(db, uid, lambda book: book._process_pending(), save_if=bool)
        except Exception as exc:
            # One bad user's book must not stop every other user's limits.
            print(f"[Paper Limit Worker] user {uid} failed: {exc}")
            continue
        if changed:
            changed_books += 1
    return changed_books
