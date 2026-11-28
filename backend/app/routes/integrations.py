from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional
from app.services.market_ingest import market_ingest, KITE_TOKEN_RE
from app.config import settings, is_configured
from app.security import current_user_id

router = APIRouter(prefix="/v1/integrations", tags=["Broker & Exchange Integrations"])


def require_admin(user_id: str = Depends(current_user_id)) -> str:
    """Broker sessions are server-wide, and sign-up is open: admins only."""
    if user_id not in settings.admin_user_ids:
        raise HTTPException(status_code=403, detail="Only the site administrator can do this.")
    return user_id


class TokenPayload(BaseModel):
    request_token: Optional[str] = None
    access_token: Optional[str] = None

@router.get("/status")
async def get_integrations_status():
    binance_account = market_ingest.get_binance_account_status()
    kite_login_url = market_ingest.get_kite_login_url()
    kite_configured = is_configured(settings.KITE_API_KEY or settings.ZERODHA_API_KEY)
    kite_token_active = is_configured(settings.KITE_ACCESS_TOKEN)

    return {
        "binance": {
            "status": "connected" if binance_account.get("authenticated") else "ready",
            "api_key_configured": is_configured(settings.BINANCE_API_KEY),
            "account_verified": binance_account.get("authenticated", False),
            "can_trade": binance_account.get("canTrade", False),
            "account_type": binance_account.get("accountType", "SPOT"),
            "supported_pairs": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "DOGEUSDT", "XRPUSDT"]
        },
        "zerodha_kite": {
            "status": "authorized" if kite_token_active else ("credentials_configured" if kite_configured else "not_configured"),
            "api_key_configured": kite_configured,
            "access_token_active": kite_token_active,
            "login_url": kite_login_url,
            "broker": "Zerodha Kite Connect"
        }
    }

@router.get("/kite/login-url")
async def get_kite_login_url():
    return {
        "login_url": market_ingest.get_kite_login_url(),
        "api_key_configured": is_configured(settings.KITE_API_KEY or settings.ZERODHA_API_KEY)
    }

@router.post("/kite/token")
async def set_kite_token(payload: TokenPayload, user_id: str = Depends(require_admin)):
    token = payload.access_token or payload.request_token
    # The access token is written into .env, so a newline here would inject config.
    if token and not KITE_TOKEN_RE.fullmatch(token):
        raise HTTPException(status_code=400, detail="Invalid Kite token format.")
    if payload.access_token:
        market_ingest.set_kite_access_token(payload.access_token)
        return {"success": True, "message": "Kite access token activated successfully"}
    elif payload.request_token:
        result = market_ingest.generate_kite_session(payload.request_token)
        if not result.get("success"):
            raise HTTPException(status_code=400, detail=result.get("error", "Failed to generate session"))
        return {"success": True, "data": result.get("data")}
    else:
        raise HTTPException(status_code=400, detail="Must provide either request_token or access_token")

@router.get("/binance/account")
async def get_binance_account(user_id: str = Depends(require_admin)):
    return market_ingest.get_binance_account_status()
