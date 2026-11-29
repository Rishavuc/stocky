from fastapi import APIRouter, UploadFile, File, Form, Depends, HTTPException
from typing import List, Optional
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.trade_sync import trade_sync
from app.schemas.schemas import UnifiedTradeItem, BrokerConnectRequest
from app.security import current_user_id

router = APIRouter(prefix="/v1", tags=["Unified Trade Book & Brokers"])


@router.get("/trades", response_model=List[UnifiedTradeItem])
async def get_trades(broker: Optional[str] = None,
                     user_id: str = Depends(current_user_id),
                     db: AsyncSession = Depends(get_db)):
    # The JWT user ID is authoritative; users can only read their own trades.
    return await trade_sync.get_unified_trade_book(broker, user_id, db)


@router.get("/portfolio/holdings")
async def get_unified_holdings(user_id: str = Depends(current_user_id),
                               db: AsyncSession = Depends(get_db)):
    return await trade_sync.get_holdings_summary(user_id, db)


@router.post("/brokers/connect")
async def connect_broker(req: BrokerConnectRequest,
                         user_id: str = Depends(current_user_id),
                         db: AsyncSession = Depends(get_db)):
    try:
        return await trade_sync.connect_broker(req.broker_name, req.client_id, user_id, db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/trades/upload-csv")
async def upload_tradebook_csv(
    file: UploadFile = File(...),
    broker_name: str = Form("CSV Import"),
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
):
    contents = await file.read()
    if len(contents) > 2_000_000:
        raise HTTPException(status_code=413, detail="Trade book CSV is too large (2 MB limit)")
    try:
        csv_text = contents.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="CSV must be UTF-8 encoded")
    return await trade_sync.import_csv_tradebook(csv_text, broker_name, user_id, db)
