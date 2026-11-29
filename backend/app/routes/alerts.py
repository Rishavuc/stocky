from fastapi import APIRouter, HTTPException, Depends
from typing import List
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.alert_engine import alert_engine
from app.schemas.schemas import (
    AlertCreateRequest, AlertRuleResponse, AlertEventResponse,
)
from app.security import current_user_id

router = APIRouter(prefix="/v1/alerts", tags=["Alerts"])


@router.get("", response_model=List[AlertRuleResponse])
async def get_alerts(user_id: str = Depends(current_user_id),
                     db: AsyncSession = Depends(get_db)):
    # The JWT identity is authoritative; users can only read their own rules.
    return await alert_engine.get_rules(user_id, db)


@router.post("", response_model=AlertRuleResponse)
async def create_alert(req: AlertCreateRequest,
                       user_id: str = Depends(current_user_id),
                       db: AsyncSession = Depends(get_db)):
    try:
        return await alert_engine.create_rule(user_id, req, db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/{rule_id}")
async def delete_alert(rule_id: int,
                       user_id: str = Depends(current_user_id),
                       db: AsyncSession = Depends(get_db)):
    if not await alert_engine.delete_rule(user_id, rule_id, db):
        raise HTTPException(status_code=404, detail="Alert rule not found")
    return {"success": True, "message": "Alert deleted"}


@router.get("/history", response_model=List[AlertEventResponse])
async def get_alert_history(user_id: str = Depends(current_user_id),
                            db: AsyncSession = Depends(get_db)):
    return await alert_engine.get_events(user_id, db)
