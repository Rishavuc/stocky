"""Database-backed unified trade book, broker links, and holdings."""
import csv
import hashlib
import io
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.entities import BrokerAccount, UnifiedTrade
from app.schemas.schemas import UnifiedTradeItem
from app.services.market_ingest import market_ingest


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return default


class TradeSyncService:
    async def get_unified_trade_book(self, broker: Optional[str], user_id: str,
                                     db: AsyncSession) -> List[UnifiedTradeItem]:
        stmt = select(UnifiedTrade).where(UnifiedTrade.user_id == user_id)
        if broker and broker.lower() != "all":
            stmt = stmt.where(UnifiedTrade.broker.ilike(broker))
        stmt = stmt.order_by(UnifiedTrade.traded_at.desc(), UnifiedTrade.id.desc())
        result = await db.execute(stmt)
        return [
            UnifiedTradeItem(
                id=t.id,
                broker=t.broker,
                symbol=t.symbol,
                segment=t.segment,
                side=t.side,
                qty=t.qty,
                price=t.price,
                traded_at=t.traded_at.isoformat() if t.traded_at else "",
            )
            for t in result.scalars().all()
        ]

    async def get_holdings_summary(self, user_id: str, db: AsyncSession) -> Dict[str, Any]:
        result = await db.execute(
            select(UnifiedTrade)
            .where(UnifiedTrade.user_id == user_id)
            .order_by(UnifiedTrade.traded_at.asc(), UnifiedTrade.id.asc())
        )
        trades = result.scalars().all()

        positions: Dict[str, Dict[str, Any]] = {}
        realized_pnl = 0.0
        for trade in trades:
            sym = trade.symbol.upper()
            pos = positions.setdefault(sym, {
                "qty": 0.0, "avg_cost": 0.0, "broker": trade.broker,
                "realized_pnl": 0.0, "symbol": sym,
            })
            qty = float(trade.qty or 0)
            price = float(trade.price or 0)
            if qty <= 0 or price <= 0:
                continue
            if trade.side.upper() == "BUY":
                if pos["qty"] >= 0:
                    old_qty = pos["qty"]
                    pos["avg_cost"] = (
                        (pos["avg_cost"] * old_qty + price * qty) / (old_qty + qty)
                        if old_qty + qty else price
                    )
                    pos["qty"] = old_qty + qty
                else:
                    cover = min(qty, abs(pos["qty"]))
                    gain = (pos["avg_cost"] - price) * cover
                    realized_pnl += gain
                    pos["realized_pnl"] += gain
                    pos["qty"] += qty
                    if pos["qty"] > 0:
                        pos["avg_cost"] = price
            elif trade.side.upper() == "SELL":
                if pos["qty"] <= 0:
                    old_qty = abs(pos["qty"])
                    pos["avg_cost"] = (
                        (pos["avg_cost"] * old_qty + price * qty) / (old_qty + qty)
                        if old_qty + qty else price
                    )
                    pos["qty"] = -(old_qty + qty)
                else:
                    close = min(qty, pos["qty"])
                    gain = (price - pos["avg_cost"]) * close
                    realized_pnl += gain
                    pos["realized_pnl"] += gain
                    pos["qty"] -= qty
                    if pos["qty"] < 0:
                        pos["avg_cost"] = price

        symbols = [s for s, p in positions.items() if abs(p["qty"]) > 1e-9]
        quotes = {
            sym: await run_in_threadpool(market_ingest.get_quote, sym)
            for sym in symbols
        }
        priced_value = 0.0
        unrealized = 0.0
        unpriced: List[str] = []
        holdings: Dict[str, Dict[str, Any]] = {}
        for sym in symbols:
            pos = positions[sym]
            quote = quotes.get(sym)
            current = None
            if quote and not quote.is_synthetic and quote.price and quote.price > 0:
                current = round(float(quote.price), 4)
                direction = 1 if pos["qty"] > 0 else -1
                qty_abs = abs(pos["qty"])
                value = current * qty_abs
                priced_value += value
                pnl = direction * (current - pos["avg_cost"]) * qty_abs
                unrealized += pnl
            else:
                unpriced.append(sym)
            holdings[sym] = {
                "qty": round(pos["qty"], 8),
                "avg_cost": round(pos["avg_cost"], 4),
                "current_price": current,
                "current_value": round(current * abs(pos["qty"]), 2) if current is not None else None,
                "pnl": round(
                    (1 if pos["qty"] > 0 else -1) * (current - pos["avg_cost"]) * abs(pos["qty"]), 2
                ) if current is not None else None,
                "realized_pnl": round(pos["realized_pnl"], 2),
                "broker": pos["broker"],
            }

        broker_result = await db.execute(
            select(BrokerAccount)
            .where(BrokerAccount.user_id == user_id)
            .order_by(BrokerAccount.id.desc())
        )
        connected = [
            {
                "broker": b.broker,
                "client_id": b.account_ref,
                "status": b.status,
                "last_synced": b.last_synced_at.isoformat() if b.last_synced_at else None,
            }
            for b in broker_result.scalars().all()
        ]
        cost_basis = sum(abs(p["qty"]) * p["avg_cost"] for p in positions.values())
        return {
            "total_invested": round(cost_basis, 2),
            "current_value": round(priced_value, 2) if not unpriced else None,
            "total_pnl": round(realized_pnl + unrealized, 2) if not unpriced else None,
            "total_pnl_pct": round((realized_pnl + unrealized) / cost_basis * 100, 2)
            if cost_basis and not unpriced else None,
            "realized_pnl": round(realized_pnl, 2),
            "unrealized_pnl": round(unrealized, 2) if not unpriced else None,
            "holdings": holdings,
            "connected_brokers": connected,
            "unpriced_symbols": unpriced,
            "pricing_complete": not unpriced,
        }

    async def import_csv_tradebook(self, csv_content: str, broker_name: str,
                                   user_id: str, db: AsyncSession) -> Dict[str, Any]:
        existing = await db.execute(
            select(UnifiedTrade.source_trade_id).where(UnifiedTrade.user_id == user_id)
        )
        known = {row[0] for row in existing.all() if row[0]}
        imported = 0
        skipped = 0
        errors: List[str] = []
        for index, row in enumerate(csv.DictReader(io.StringIO(csv_content)), start=2):
            try:
                sym = str(row.get("Symbol") or row.get("symbol") or "").strip().upper()
                side = str(row.get("Side") or row.get("side") or "").strip().upper()
                qty_raw = row.get("Qty") or row.get("qty") or row.get("Quantity")
                price_raw = row.get("Price") or row.get("price") or row.get("Trade Price")
                qty = int(_num(qty_raw))
                price = Decimal(str(_num(price_raw)))
                if not sym or side not in {"BUY", "SELL"} or qty <= 0 or price <= 0:
                    raise ValueError("invalid symbol, side, quantity or price")
                fingerprint = "|".join([
                    user_id, broker_name, sym, side, str(qty),
                    f"{price:.4f}", str(row.get("Date") or row.get("Trade Date") or ""),
                ])
                source_id = str(
                    row.get("Trade ID") or row.get("Order ID") or row.get("trade_id") or ""
                ).strip() or hashlib.sha256(fingerprint.encode()).hexdigest()[:20]
                if source_id in known:
                    skipped += 1
                    continue
                traded_at = datetime.utcnow()
                date_text = str(row.get("Date") or row.get("Trade Date") or "").strip()
                for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
                    if date_text:
                        try:
                            traded_at = datetime.strptime(date_text, fmt)
                            break
                        except ValueError:
                            continue
                db.add(UnifiedTrade(
                    user_id=user_id,
                    broker=broker_name,
                    source_trade_id=source_id,
                    symbol=sym,
                    segment=str(row.get("Segment") or "EQ").strip().upper(),
                    side=side,
                    qty=qty,
                    price=float(price),
                    product=str(row.get("Product") or "CNC").strip().upper(),
                    traded_at=traded_at,
                ))
                known.add(source_id)
                imported += 1
            except (ValueError, TypeError, InvalidOperation) as exc:
                errors.append(f"Row {index}: {exc}")
        await db.commit()
        return {
            "success": not errors,
            "imported_trades": imported,
            "skipped_duplicates": skipped,
            "errors": errors,
            "message": f"Imported {imported} trades; skipped {skipped} duplicates.",
        }

    async def connect_broker(self, broker_name: str, client_id: str,
                             user_id: str, db: AsyncSession) -> Dict[str, Any]:
        broker_name = broker_name.strip()
        client_id = client_id.strip()
        if not broker_name or not client_id:
            raise ValueError("Broker name and client id are required")
        result = await db.execute(
            select(BrokerAccount).where(
                BrokerAccount.user_id == user_id,
                BrokerAccount.broker == broker_name,
                BrokerAccount.account_ref == client_id,
            )
        )
        account = result.scalar_one_or_none()
        if account:
            account.last_synced_at = datetime.utcnow()
            account.status = "LINKED"
        else:
            db.add(BrokerAccount(
                user_id=user_id,
                broker=broker_name,
                account_ref=client_id,
                status="LINKED",
                last_synced_at=datetime.utcnow(),
            ))
        await db.commit()
        return {
            "success": True,
            "message": f"Linked {broker_name} account ({client_id}) to your private trade book.",
        }


trade_sync = TradeSyncService()
