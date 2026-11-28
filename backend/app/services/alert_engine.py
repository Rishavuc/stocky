import itertools
from datetime import datetime
from typing import List, Dict, Any, Optional
from app.services.market_ingest import market_ingest
from app.schemas.schemas import AlertCreateRequest, AlertRuleResponse

class AlertEngineService:
    def __init__(self):
        # Keyed by user_id, so one user never sees or deletes another's alerts.
        self.rules: Dict[str, List[Dict]] = {}
        self.events_history: Dict[str, List[Dict]] = {}
        self._ids = itertools.count(1)  # global, so rule ids never repeat

    def get_rules(self, user_id: str) -> List[AlertRuleResponse]:
        return [
            AlertRuleResponse(
                id=r["id"],
                symbol=r["symbol"],
                condition_type=r["condition_type"],
                target_value=r["target_value"],
                channels=r["channels"],
                active=r["active"],
                created_at=r["created_at"]
            )
            for r in self.rules.get(user_id, [])
        ]

    def create_rule(self, user_id: str, req: AlertCreateRequest) -> AlertRuleResponse:
        new_rule = {
            "id": next(self._ids),
            "symbol": req.symbol.upper(),
            "condition_type": req.condition_type,
            "target_value": req.target_value,
            "channels": req.channels,
            "active": True,
            "created_at": datetime.utcnow()
        }
        self.rules.setdefault(user_id, []).append(new_rule)
        return AlertRuleResponse(**new_rule)

    def delete_rule(self, user_id: str, rule_id: int) -> bool:
        rules = self.rules.get(user_id, [])
        idx = next((i for i, r in enumerate(rules) if r["id"] == rule_id), None)
        if idx is not None:
            rules.pop(idx)
            return True
        return False

    def evaluate_ticks(self) -> List[Dict]:
        """Check all rules against live prices"""
        fired = []
        for user_id, rules in self.rules.items():
            history = self.events_history.setdefault(user_id, [])
            for r in rules:
                if not r["active"]:
                    continue
                quote = market_ingest.get_quote(r["symbol"])
                if not quote:
                    continue

                # Simple evaluation
                if r["condition_type"] == "PRICE_CROSSES_ABOVE" and quote.price >= r["target_value"]:
                    msg = f"ALERT: {r['symbol']} price reached ₹{quote.price:.2f} (Target was ₹{r['target_value']:.2f})"
                    event = {"symbol": r["symbol"], "message": msg, "channels": r["channels"], "user_id": user_id}
                    fired.append(event)
                    history.insert(0, {
                        "id": len(history) + 1,
                        "symbol": r["symbol"],
                        "message": msg,
                        "channel": r["channels"],
                        "time": "Just now",
                        "status": "DELIVERED"
                    })
        return fired

alert_engine = AlertEngineService()
