from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional
from app.services.market_ingest import market_ingest
from app.config import settings, is_configured
from app.security import current_user_id, require_admin

router = APIRouter(prefix="/v1/integrations", tags=["Broker & Exchange Integrations"])


class TokenPayload(BaseModel):
    request_token: Optional[str] = None
    access_token: Optional[str] = None


@router.get("/status")
async def get_integrations_status(user_id: str = Depends(current_user_id)):
    """Private configuration status. Never exposes secret values."""
    admin_ids = {item.strip() for item in (settings.ADMIN_USER_IDS or "").split(",") if item.strip()}
    is_admin = user_id in admin_ids
    # Shared exchange account details are administrator-only. Avoid a signed
    # Binance call and redact account flags for ordinary users.
    binance_account = market_ingest.get_binance_account_status() if is_admin else {}
    kite_login_url = market_ingest.get_kite_login_url()
    kite_configured = is_configured(settings.KITE_API_KEY or settings.ZERODHA_API_KEY)
    kite_token_active = is_configured(settings.KITE_ACCESS_TOKEN)

    return {
        "binance": {
            "status": "connected" if binance_account.get("authenticated") else (
                "ready" if is_configured(settings.BINANCE_API_KEY) else "not_configured"
            ),
            "api_key_configured": is_configured(settings.BINANCE_API_KEY),
            "account_verified": binance_account.get("authenticated") if is_admin else None,
            "can_trade": binance_account.get("canTrade") if is_admin else None,
            "account_type": binance_account.get("accountType") if is_admin else None,
            "supported_pairs": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "DOGEUSDT", "XRPUSDT"],
        },
        "zerodha_kite": {
            "status": "authorized" if kite_token_active else (
                "credentials_configured" if kite_configured else "not_configured"
            ),
            "api_key_configured": kite_configured,
            "access_token_active": kite_token_active,
            "login_url": kite_login_url,
            "broker": "Zerodha Kite Connect",
        },
    }


@router.get("/kite/login-url")
async def get_kite_login_url(user_id: str = Depends(current_user_id)):
    return {
        "login_url": market_ingest.get_kite_login_url(),
        "api_key_configured": is_configured(settings.KITE_API_KEY or settings.ZERODHA_API_KEY),
    }


@router.post("/kite/token")
async def set_kite_token(payload: TokenPayload, admin_user_id: str = Depends(require_admin)):
    # The shared Kite token may only be changed by an authorized admin user.
    if payload.access_token:
        market_ingest.set_kite_access_token(payload.access_token)
        return {"success": True, "message": "Kite access token activated successfully"}
    if payload.request_token:
        result = market_ingest.generate_kite_session(payload.request_token)
        if not result.get("success"):
            raise HTTPException(status_code=400, detail=result.get("error", "Failed to generate session"))
        return {"success": True, "data": result.get("data")}
    raise HTTPException(status_code=400, detail="Must provide either request_token or access_token")


@router.get("/binance/account")
async def get_binance_account(admin_user_id: str = Depends(require_admin)):
    """Shared exchange account details are administrator-only."""
    return market_ingest.get_binance_account_status()
