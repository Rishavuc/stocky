from fastapi import APIRouter, HTTPException, Depends, Header
from pydantic import BaseModel, EmailStr
from typing import Optional, Dict, Any
from datetime import datetime
import json
import time
import hashlib
import secrets
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from fastapi.concurrency import run_in_threadpool

# Google auth is optional: the rest of the API must import and run even when
# google-auth is not installed locally. Production includes it in requirements.
try:
    from google.oauth2 import id_token as google_id_token
    from google.auth.transport import requests as google_requests
    GOOGLE_AUTH_AVAILABLE = True
except ImportError:
    google_id_token = None
    google_requests = None
    GOOGLE_AUTH_AVAILABLE = False

from app.config import settings, is_configured
from app.security import issue_session_token, optional_user_id, current_user_id
from app.database import get_db
from app.models.entities import User, PaperAccount, UserActivity
from app.services.activity_logger import record_activity

router = APIRouter(prefix="/v1/auth", tags=["Authentication & User Management"])

# ========================================================
# CRYPTOGRAPHIC PASSWORD HASHING (PBKDF2-HMAC-SHA256)
# ========================================================
def hash_password(password: str, salt: Optional[str] = None) -> tuple[str, str]:
    if not salt:
        salt = secrets.token_hex(16)
    hashed = hashlib.pbkdf2_hmac(
        'sha256', 
        password.encode('utf-8'), 
        salt.encode('utf-8'), 
        100000
    ).hex()
    return hashed, salt

def verify_password(password: str, hashed_password: str, salt: str) -> bool:
    hashed, _ = hash_password(password, salt)
    return secrets.compare_digest(hashed, hashed_password)

def avatar_initials(name: str) -> str:
    parts = name.split()
    initials = "".join(p[0] for p in parts[:2]).upper()
    return initials or "IE"

# ========================================================
# SCHEMAS
# ========================================================
class LoginRequest(BaseModel):
    username_or_email: str
    password: str

class RegisterRequest(BaseModel):
    name: str
    email: str
    password: str
    trading_interest: Optional[str] = "stocks"

class AuthResponse(BaseModel):
    success: bool
    access_token: str
    token_type: str = "Bearer"
    user: Dict[str, Any]

# Helper to ensure seed demo accounts exist in database
async def ensure_demo_users(db: AsyncSession):
    demo_email = "demo@investorseye.com"
    stmt = select(User).where(func.lower(User.email) == demo_email)
    res = await db.execute(stmt)
    existing = res.scalars().first()
    
    if not existing:
        pwd_hash, salt = hash_password("demo")
        demo_user = User(
            user_id="usr_demo_1001",
            name="Demo Trader",
            email=demo_email,
            hashed_password=pwd_hash,
            salt=salt,
            plan="Institutional Alpha",
            avatar="DT",
            trading_interest="stocks",
            virtual_balance=1000000.0,
            created_at=datetime.utcnow()
        )
        db.add(demo_user)
        paper_acc = PaperAccount(
            user_id="usr_demo_1001",
            initial_cash=1000000.0,
            cash=1000000.0
        )
        db.add(paper_acc)
        await db.commit()

# ========================================================
# REGISTER ENDPOINT (DATABASE STORED)
# ========================================================
@router.post("/register", response_model=AuthResponse)
async def register(req: RegisterRequest, db: AsyncSession = Depends(get_db)):
    clean_email = req.email.lower().strip()
    clean_name = req.name.strip()

    if not clean_email or not clean_name:
        raise HTTPException(status_code=400, detail="Name and email are required.")

    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters long.")

    # 1. Check if user already exists in database
    stmt = select(User).where(func.lower(User.email) == clean_email)
    res = await db.execute(stmt)
    existing_user = res.scalars().first()

    if existing_user:
        raise HTTPException(status_code=400, detail="An account with this email already exists. Please sign in.")

    # 2. Hash password securely
    hashed_pwd, salt = hash_password(req.password)

    user_uid = f"usr_{secrets.token_hex(6)}"

    # 4. Insert User Profile and Virtual Trading Wallet into Database
    new_user = User(
        user_id=user_uid,
        name=clean_name,
        email=clean_email,
        hashed_password=hashed_pwd,
        salt=salt,
        plan="Pro Trader",
        avatar=avatar_initials(clean_name),
        trading_interest=req.trading_interest or "stocks",
        virtual_balance=1000000.0,
        created_at=datetime.utcnow(),
        last_login_at=datetime.utcnow()
    )
    db.add(new_user)

    # Initialize associated paper account
    paper_wallet = PaperAccount(
        user_id=user_uid,
        initial_cash=1000000.0,
        cash=1000000.0
    )
    db.add(paper_wallet)

    await db.commit()
    await db.refresh(new_user)

    session_token = issue_session_token(user_uid)
    await record_activity(
        user_id=user_uid,
        event_type="register",
        method="POST",
        path="/v1/auth/register",
        status_code=200,
        details={"email": clean_email, "plan": new_user.plan},
    )

    return {
        "success": True,
        "access_token": session_token,
        "token_type": "Bearer",
        "user": {
            "id": new_user.user_id,
            "name": new_user.name,
            "email": new_user.email,
            "plan": new_user.plan,
            "avatar": new_user.avatar,
            "virtual_balance": new_user.virtual_balance,
            "created_at": new_user.created_at.isoformat()
        }
    }

# ========================================================
# LOGIN ENDPOINT (DATABASE VERIFIED)
# ========================================================
@router.post("/login", response_model=AuthResponse)
async def login(req: LoginRequest, db: AsyncSession = Depends(get_db)):
    await ensure_demo_users(db)
    identifier = req.username_or_email.lower().strip()

    # Handle demo shorthand
    if identifier in ["demo", "guest"]:
        identifier = "demo@investorseye.com"

    # 1. Query database for user by email or name or user_id
    stmt = select(User).where(
        (func.lower(User.email) == identifier) | 
        (func.lower(User.name) == identifier) |
        (User.user_id == identifier)
    )
    res = await db.execute(stmt)
    user = res.scalars().first()

    if not user:
        await record_activity(
            user_id=None,
            event_type="login_failed",
            method="POST",
            path="/v1/auth/login",
            status_code=401,
            details={"reason": "user_not_found"},
        )
        raise HTTPException(
            status_code=401, 
            detail="User not found. Please verify your email or click Create Account to register."
        )

    # 2. Verify password with database salt & hashed password
    is_valid = verify_password(req.password, user.hashed_password, user.salt)
    if not is_valid:
        await record_activity(
            user_id=user.user_id,
            event_type="login_failed",
            method="POST",
            path="/v1/auth/login",
            status_code=401,
            details={"reason": "incorrect_password"},
        )
        raise HTTPException(
            status_code=401, 
            detail="Incorrect password. Please verify your credentials and try again."
        )

    # 3. Update last login timestamp in database
    user.last_login_at = datetime.utcnow()
    await db.commit()
    await db.refresh(user)

    session_token = issue_session_token(user.user_id)
    await record_activity(
        user_id=user.user_id,
        event_type="login_success",
        method="POST",
        path="/v1/auth/login",
        status_code=200,
        details={"last_login": user.last_login_at.isoformat()},
    )

    return {
        "success": True,
        "access_token": session_token,
        "token_type": "Bearer",
        "user": {
            "id": user.user_id,
            "name": user.name,
            "email": user.email,
            "plan": user.plan,
            "avatar": user.avatar,
            "virtual_balance": user.virtual_balance,
            "last_login": user.last_login_at.isoformat()
        }
    }

# ========================================================
# GOOGLE SIGN-IN (Google Identity Services ID token)
# ========================================================
class GoogleLoginRequest(BaseModel):
    credential: str  # the ID token (JWT) Google's button hands the browser

def google_enabled() -> bool:
    return GOOGLE_AUTH_AVAILABLE and is_configured(settings.GOOGLE_CLIENT_ID)

@router.get("/google/config")
async def google_config():
    """Public: tells login.html whether to render the Google button."""
    enabled = google_enabled()
    return {"enabled": enabled, "client_id": settings.GOOGLE_CLIENT_ID if enabled else None}

@router.post("/google", response_model=AuthResponse)
async def google_login(req: GoogleLoginRequest, db: AsyncSession = Depends(get_db)):
    if not google_enabled():
        raise HTTPException(status_code=503, detail="Google sign-in is not configured on this server.")

    # 1. Verify the token really came from Google, for OUR client ID, and
    #    hasn't expired. verify_oauth2_token checks signature, aud, iss, exp.
    #    It does blocking HTTP (fetches Google's certs), so run it off the loop.
    try:
        info = await run_in_threadpool(
            google_id_token.verify_oauth2_token,
            req.credential,
            google_requests.Request(),
            settings.GOOGLE_CLIENT_ID,
        )
    except ValueError:
        raise HTTPException(status_code=401, detail="Google sign-in could not be verified. Please try again.")

    # 2. Only trust emails Google has verified, or anyone could claim any address.
    email = (info.get("email") or "").lower().strip()
    if not email or not info.get("email_verified"):
        raise HTTPException(status_code=401, detail="Your Google account email is not verified.")

    # 3. Find or create the user. An existing password account with the same
    #    verified email is the same person, so they get logged in to it.
    res = await db.execute(select(User).where(func.lower(User.email) == email))
    user = res.scalars().first()

    if not user:
        name = (info.get("name") or email.split("@")[0]).strip()[:100]
        # Google users have no password: store a random one nobody knows,
        # so password login can never succeed for this account.
        unusable_hash, salt = hash_password(secrets.token_urlsafe(32))
        user = User(
            user_id=f"usr_{secrets.token_hex(6)}",
            name=name,
            email=email,
            hashed_password=unusable_hash,
            salt=salt,
            plan="Pro Trader",
            avatar=avatar_initials(name),
            trading_interest="stocks",
            virtual_balance=1000000.0,
            created_at=datetime.utcnow(),
        )
        db.add(user)
        db.add(PaperAccount(user_id=user.user_id, initial_cash=1000000.0, cash=1000000.0))

    user.last_login_at = datetime.utcnow()
    await db.commit()
    await db.refresh(user)

    await record_activity(
        user_id=user.user_id,
        event_type="login_success",
        method="POST",
        path="/v1/auth/google",
        status_code=200,
        details={"provider": "google"},
    )

    return {
        "success": True,
        "access_token": issue_session_token(user.user_id),
        "token_type": "Bearer",
        "user": {
            "id": user.user_id,
            "name": user.name,
            "email": user.email,
            "plan": user.plan,
            "avatar": user.avatar,
            "virtual_balance": user.virtual_balance,
            "auth_provider": "google",
        },
    }

# ========================================================
# CURRENT USER ME ENDPOINT
# ========================================================
@router.get("/me")
async def get_current_user(user_uid: Optional[str] = Depends(optional_user_id), db: AsyncSession = Depends(get_db)):
    # optional_user_id has already checked the JWT signature and expiry;
    # a forged or expired token arrives here as None.
    if not user_uid:
        return {"authenticated": False, "user": None}

    res = await db.execute(select(User).where(User.user_id == user_uid))
    user = res.scalars().first()
    if not user:
        return {"authenticated": False, "user": None}

    return {
        "authenticated": True,
        "user": {
            "id": user.user_id,
            "name": user.name,
            "email": user.email,
            "plan": user.plan,
            "avatar": user.avatar,
            "virtual_balance": user.virtual_balance
        }
    }

@router.post("/logout")
async def logout(user_id: Optional[str] = Depends(optional_user_id)):
    # JWTs are stateless, so logout just records the event; the browser
    # drops its token. Forged tokens resolve to None and log nothing.
    if user_id:
        await record_activity(
            user_id=user_id,
            event_type="logout",
            method="POST",
            path="/v1/auth/logout",
            status_code=200,
        )
    return {"success": True}

# ========================================================
# USER ACTIVITY HISTORY
# ========================================================
@router.get("/activity")
async def get_user_activity(
    user_id: str = Depends(current_user_id),
    limit: int = 50,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
):
    # current_user_id verifies the signed token, so a user can only ever
    # read their own trail (IPs and user agents included).
    limit = max(1, min(limit, 200))
    offset = max(0, offset)

    stmt = (
        select(UserActivity)
        .where(UserActivity.user_id == user_id)
        .order_by(UserActivity.created_at.desc(), UserActivity.id.desc())
        .offset(offset)
        .limit(limit)
    )
    result = await db.execute(stmt)
    activities = []

    for item in result.scalars().all():
        parsed_details = None
        if item.details:
            try:
                parsed_details = json.loads(item.details)
            except (TypeError, ValueError):
                parsed_details = None
        activities.append({
            "id": item.activity_id,
            "event_type": item.event_type,
            "method": item.method,
            "path": item.path,
            "status_code": item.status_code,
            "ip_address": item.ip_address,
            "user_agent": item.user_agent,
            "details": parsed_details,
            "created_at": item.created_at.isoformat() if item.created_at else None,
        })

    return {"user_id": user_id, "count": len(activities), "activities": activities}
