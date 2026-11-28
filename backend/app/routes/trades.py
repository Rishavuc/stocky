from fastapi import APIRouter, Depends, UploadFile, File, Form
from typing import List, Optional
from app.security import current_user_id
from app.services.trade_sync import trade_sync
from app.schemas.schemas import UnifiedTradeItem, BrokerConnectRequest

router = APIRouter(prefix="/v1", tags=["Unified Trade Book & Brokers"])

# Trade books are per user: every call passes the signed-in user_id down.

@router.get("/trades", response_model=List[UnifiedTradeItem])
async def get_trades(broker: Optional[str] = None, user_id: str = Depends(current_user_id)):
    return trade_sync.get_unified_trade_book(user_id, broker)

@router.get("/portfolio/holdings")
async def get_unified_holdings(user_id: str = Depends(current_user_id)):
    return trade_sync.get_holdings_summary(user_id)

@router.post("/brokers/connect")
async def connect_broker(req: BrokerConnectRequest, user_id: str = Depends(current_user_id)):
    return trade_sync.connect_broker(user_id, req.broker_name, req.client_id)

@router.post("/trades/upload-csv")
async def upload_tradebook_csv(file: UploadFile = File(...), broker_name: str = Form("CSV Import"),
                               user_id: str = Depends(current_user_id)):
    contents = await file.read()
    csv_text = contents.decode("utf-8")
    return trade_sync.import_csv_tradebook(user_id, csv_text, broker_name)
