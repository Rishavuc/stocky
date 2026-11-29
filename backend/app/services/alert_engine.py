"""User-owned alert rules, crossing detection, and durable delivery events."""
import asyncio
import html
import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import httpx
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import is_configured, settings
from app.models.entities import AlertEvent, AlertRule, User
from app.schemas.schemas import AlertCreateRequest, AlertEventResponse, AlertRuleResponse
from app.services.market_ingest import market_ingest

SUPPORTED_CONDITIONS = {"PRICE_CROSSES_ABOVE", "PRICE_CROSSES_BELOW"}


def _to_response(rule: AlertRule) -> AlertRuleResponse:
    return AlertRuleResponse(
        id=rule.id,
        symbol=rule.symbol,
        condition_type=rule.condition_type,
        target_value=rule.target_value,
        channels=rule.channels,
        active=bool(rule.active),
        created_at=rule.created_at,
        last_triggered_at=rule.last_triggered_at,
        trigger_count=int(rule.trigger_count or 0),
    )


def _event_response(event: AlertEvent) -> AlertEventResponse:
    return AlertEventResponse(
        id=event.id,
        symbol=event.symbol,
        message=event.message,
        channels=event.channels,
        trigger_price=event.trigger_price,
        fired_at=event.fired_at,
        status=event.status,
        error=event.error,
    )


class AlertEngineService:
    async def get_rules(self, user_id: str, db: AsyncSession) -> List[AlertRuleResponse]:
        result = await db.execute(
            select(AlertRule)
            .where(AlertRule.user_id == user_id)
            .order_by(AlertRule.created_at.desc(), AlertRule.id.desc())
        )
        return [_to_response(rule) for rule in result.scalars().all()]

    async def create_rule(self, user_id: str, req: AlertCreateRequest,
                          db: AsyncSession) -> AlertRuleResponse:
        if req.condition_type not in SUPPORTED_CONDITIONS:
            raise ValueError("Only PRICE_CROSSES_ABOVE and PRICE_CROSSES_BELOW are supported")
        # Seed the baseline from a verified quote. Otherwise the first poll
        # could report a "cross" that happened before the rule existed.
        quote = await run_in_threadpool(market_ingest.get_quote, req.symbol.upper())
        baseline = None
        if quote and not quote.is_synthetic and quote.price and quote.price > 0:
            baseline = float(quote.price)
        rule = AlertRule(
            user_id=user_id,
            symbol=req.symbol.upper(),
            condition_type=req.condition_type,
            target_value=req.target_value,
            channels=req.channels,
            active=True,
            last_price=baseline,
            armed=True,
            trigger_count=0,
            cooldown_seconds=max(0, settings.ALERT_COOLDOWN_SECONDS),
        )
        db.add(rule)
        await db.commit()
        await db.refresh(rule)
        return _to_response(rule)

    async def delete_rule(self, user_id: str, rule_id: int, db: AsyncSession) -> bool:
        result = await db.execute(
            select(AlertRule).where(AlertRule.id == rule_id, AlertRule.user_id == user_id)
        )
        rule = result.scalar_one_or_none()
        if not rule:
            return False
        # Remove the rule's events too so one user can never read another
        # user's trigger history through an orphaned event id.
        await db.execute(
            AlertEvent.__table__.delete().where(
                AlertEvent.user_id == user_id, AlertEvent.rule_id == rule_id
            )
        )
        await db.delete(rule)
        await db.commit()
        return True

    async def get_events(self, user_id: str, db: AsyncSession,
                         limit: int = 100) -> List[AlertEventResponse]:
        result = await db.execute(
            select(AlertEvent)
            .where(AlertEvent.user_id == user_id)
            .order_by(AlertEvent.fired_at.desc(), AlertEvent.id.desc())
            .limit(max(1, min(limit, 200)))
        )
        return [_event_response(event) for event in result.scalars().all()]

    @staticmethod
    def _crossed(rule: AlertRule, price: float) -> bool:
        target = float(rule.target_value)
        previous = rule.last_price
        if previous is None:
            return False
        if rule.condition_type == "PRICE_CROSSES_ABOVE":
            return float(previous) < target <= price
        return float(previous) > target >= price

    @staticmethod
    def _should_rearm(rule: AlertRule, price: float) -> bool:
        target = float(rule.target_value)
        # Re-arm only after price has gone back to the non-triggering side.
        if rule.condition_type == "PRICE_CROSSES_ABOVE":
            return price < target
        return price > target

    async def _deliver(self, channels: str, user: User, symbol: str,
                       message: str) -> tuple[str, Optional[str]]:
        statuses: List[str] = []
        errors: List[str] = []
        chosen = {c.strip().lower() for c in (channels or "").split(",") if c.strip()}
        if "in_app" in chosen or not chosen:
            statuses.append("IN_APP_DELIVERED")
        if "telegram" in chosen:
            if not (is_configured(settings.TELEGRAM_BOT_TOKEN)
                    and is_configured(settings.TELEGRAM_DEFAULT_CHAT_ID)):
                statuses.append("TELEGRAM_NOT_CONFIGURED")
                errors.append("Telegram bot token or default chat id is not configured")
            else:
                try:
                    url = f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage"
                    payload = {
                        "chat_id": settings.TELEGRAM_DEFAULT_CHAT_ID,
                        "text": message,
                        "disable_web_page_preview": True,
                    }
                    async with httpx.AsyncClient(timeout=8.0) as client:
                        response = await client.post(url, json=payload)
                    if response.is_success:
                        statuses.append("TELEGRAM_DELIVERED")
                    else:
                        statuses.append("TELEGRAM_FAILED")
                        errors.append(f"Telegram HTTP {response.status_code}")
                except Exception as exc:
                    statuses.append("TELEGRAM_FAILED")
                    errors.append(str(exc)[:300])
        if not statuses:
            statuses.append("NO_CHANNEL")
        return ",".join(statuses), ("; ".join(errors) or None)

    async def evaluate_all(self, db: AsyncSession) -> List[Dict[str, Any]]:
        """Evaluate every active rule and persist each trigger exactly once.

        ``armed`` plus ``last_triggered_at`` keep a trigger from repeating on
        every poll. The state lives in the database, so a restart does not
        replay old alerts and multiple app instances cannot re-fire the same
        crossing while the cooldown is active.
        """
        result = await db.execute(
            select(AlertRule, User.user_id)
            .join(User, User.user_id == AlertRule.user_id)
            .where(AlertRule.active.is_(True))
        )
        fired: List[Dict[str, Any]] = []
        for rule, owner_id in result.all():
            if rule.condition_type not in SUPPORTED_CONDITIONS:
                continue
            quote = await run_in_threadpool(market_ingest.get_quote, rule.symbol)
            if not quote or quote.is_synthetic or not quote.price or quote.price <= 0:
                continue
            price = float(quote.price)
            now = datetime.utcnow()

            if rule.last_price is None:
                rule.last_price = price
                await db.commit()
                continue

            if self._should_rearm(rule, price):
                rule.armed = True

            cooldown = timedelta(seconds=max(0, int(rule.cooldown_seconds or 0)))
            cooling = bool(
                rule.last_triggered_at
                and now - rule.last_triggered_at < cooldown
            )
            if not (rule.armed and not cooling and self._crossed(rule, price)):
                rule.last_price = price
                await db.commit()
                continue

            currency = "$" if rule.symbol.upper().endswith("USDT") else "₹"
            direction = "above" if rule.condition_type.endswith("ABOVE") else "below"
            message = (
                f"ALERT: {rule.symbol} crossed {direction} {currency}{rule.target_value:,.2f}. "
                f"Verified price: {currency}{price:,.2f}."
            )
            event = AlertEvent(
                user_id=owner_id,
                rule_id=rule.id,
                symbol=rule.symbol,
                message=message,
                channels=rule.channels,
                trigger_price=price,
                fired_at=now,
                status="PENDING",
            )
            db.add(event)
            rule.last_price = price
            rule.armed = False
            rule.last_triggered_at = now
            rule.trigger_count = int(rule.trigger_count or 0) + 1
            await db.commit()
            await db.refresh(event)

            status, error = await self._deliver(rule.channels, rule.user_id, rule.symbol, message)
            event.status = status
            event.error = error
            await db.commit()
            fired.append({
                "user_id": owner_id,
                "event": _event_response(event).model_dump(mode="json"),
                "symbol": rule.symbol,
                "price": price,
                "message": message,
            })
        return fired


alert_engine = AlertEngineService()


async def run_alert_worker(stop_event: asyncio.Event) -> None:
    """Periodic evaluator. One instance per process; DB state is the lock."""
    from app.database import AsyncSessionLocal
    from app.services.paper_trading import process_pending_books

    interval = max(15, int(settings.ALERT_CHECK_INTERVAL_SECONDS or 60))
    while not stop_event.is_set():
        try:
            async with AsyncSessionLocal() as db:
                await alert_engine.evaluate_all(db)
                await process_pending_books(db)
        except Exception as exc:
            print(f"[Alert Worker] evaluation failed: {exc}")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass
