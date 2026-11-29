import asyncio
import html
import os
import time
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.config import settings
from app.database import init_db
from app.security import check_database_config, check_jwt_config
from app.services.activity_logger import record_activity, resolve_user_id_from_header
from app.routes import (
    instruments_router,
    markets_router,
    analysis_router,
    predictions_router, estimates_router,
    paper_trading_router,
    trades_router,
    alerts_router,
    learn_router,
    ws_router,
    integrations_router,
    auth_router
)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Fail fast: never serve production with a guessable token secret or an
    # ephemeral SQLite database pretending to be persistent storage.
    check_jwt_config()
    check_database_config()
    await init_db()
    print("Database initialized successfully.")

    stop_worker = asyncio.Event()
    worker_task = None
    if settings.ALERT_WORKER_ENABLED and settings.APP_ENV.lower() != "testing":
        from app.services.alert_engine import run_alert_worker

        worker_task = asyncio.create_task(run_alert_worker(stop_worker))
        print("Alert worker started.")
    try:
        yield
    finally:
        stop_worker.set()
        if worker_task:
            worker_task.cancel()
            try:
                await worker_task
            except asyncio.CancelledError:
                pass
        print("Shutting down StockVista Analysis Platform API...")

# API docs are useful in development but are disabled in production: they list
# private routes and are not needed by the deployed frontend.
_is_production = settings.APP_ENV.lower() == "production"
app = FastAPI(
    title="StockVista Analysis Platform — Market Analysis & Trading API",
    description="Real-time Indian Stocks, F&O, Mutual Funds & Crypto Analysis, LSTM Predictions, Mock Trading & Unified Trade Book API.",
    version=settings.APP_VERSION,
    lifespan=lifespan,
    docs_url=None if _is_production else "/docs",
    redoc_url=None if _is_production else "/redoc",
    openapi_url=None if _is_production else "/openapi.json",
)

MEANINGFUL_GET_PATHS = ("/v1/auth/me", "/v1/auth/activity", "/v1/paper/portfolio")


@app.middleware("http")
async def log_user_activity(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    response.headers["X-Response-Time-ms"] = str(elapsed_ms)

    path = request.url.path
    method = request.method.upper()
    meaningful_get = method == "GET" and (
        path in MEANINGFUL_GET_PATHS or path.startswith("/v1/auth/")
    )
    if path.startswith("/v1/") and (method != "GET" or meaningful_get):
        user_id = resolve_user_id_from_header(request.headers.get("authorization"))
        if user_id:
            await record_activity(
                user_id=user_id,
                event_type="api_request",
                method=method,
                path=path,
                status_code=response.status_code,
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                details={"duration_ms": elapsed_ms},
            )
    return response

# CORS Middleware — only explicitly approved browser origins may call the API
# with credentials. Wildcard origins are intentionally not allowed.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)

# Include all API Routers
app.include_router(instruments_router)
app.include_router(markets_router)
app.include_router(analysis_router)
app.include_router(predictions_router)
app.include_router(estimates_router)
app.include_router(paper_trading_router)
app.include_router(trades_router)
app.include_router(alerts_router)
app.include_router(learn_router)
app.include_router(ws_router)
app.include_router(integrations_router)
app.include_router(auth_router)

@app.get("/health", tags=["Health"])
async def health_check():
    return {
        "status": "healthy",
        "service": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "environment": settings.APP_ENV
    }

project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

def _serve_html(filename: str):
    """Serve frontend pages only when this process is configured to do so."""
    if not settings.SERVE_FRONTEND:
        raise HTTPException(status_code=404, detail="Frontend is hosted separately.")
    file_path = os.path.join(project_root, filename)
    if not os.path.isfile(file_path):
        raise HTTPException(status_code=404, detail="Frontend file not found.")
    return FileResponse(file_path)


# Dedicated HTML route fallbacks for local development only.
@app.get("/", include_in_schema=False)
async def serve_index():
    if not settings.SERVE_FRONTEND:
        return {"message": "StockVista Analysis Platform API is running."}
    return _serve_html("index.html")

@app.get("/login", include_in_schema=False)
@app.get("/login.html", include_in_schema=False)
async def serve_login():
    return _serve_html("login.html")

@app.get("/markets.html", include_in_schema=False)
async def serve_markets():
    return _serve_html("markets.html")

@app.get("/analysis.html", include_in_schema=False)
async def serve_analysis():
    return _serve_html("analysis.html")

@app.get("/predictions.html", include_in_schema=False)
async def serve_predictions():
    return _serve_html("predictions.html")

@app.get("/estimates.html", include_in_schema=False)
async def serve_estimates():
    return _serve_html("predictions.html")

@app.get("/mock-trading.html", include_in_schema=False)
async def serve_mock_trading():
    return _serve_html("mock-trading.html")

@app.get("/courses.html", include_in_schema=False)
async def serve_courses():
    return _serve_html("courses.html")

@app.get("/kite/callback", include_in_schema=False)
@app.get("/v1/integrations/kite/callback", include_in_schema=False)
async def kite_callback(request_token: str = None, action: str = None, status: str = None):
    """Build a callback page without mutating shared broker credentials.

    The old callback exchanged a request token for a process-wide Kite session
    for anyone who hit the URL, and interpolated query strings into HTML. Both
    are unsafe. An administrator now signs in and uses the authenticated admin
    endpoint to exchange the token.
    """
    from fastapi.responses import HTMLResponse

    safe_action = html.escape(action or "unknown", quote=True)
    safe_status = html.escape(status or "received", quote=True)
    message = (
        "The Kite redirect was received. No shared token was changed. "
        "Sign in as an administrator and submit the request token through "
        "POST /v1/integrations/kite/token."
    )
    html_page = f"""<!DOCTYPE html>
    <html>
    <head>
        <title>Kite Authentication Status — StockVista Analysis Platform</title>
        <style>
            body {{ font-family: 'Inter', system-ui, sans-serif; background: #0b0e14; color: #fff; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; }}
            .card {{ background: #151922; border: 1px solid #3b82f6; border-radius: 16px; padding: 40px; max-width: 480px; text-align: center; box-shadow: 0 10px 40px rgba(0,0,0,0.5); }}
            h1 {{ font-size: 24px; margin-bottom: 12px; color: #60a5fa; }}
            p {{ color: #94a3b8; line-height: 1.6; margin-bottom: 24px; font-size: 14px; }}
            .btn {{ display: inline-block; padding: 12px 24px; background: #00d09c; color: #0b0e14; font-weight: 600; border-radius: 8px; text-decoration: none; }}
        </style>
    </head>
    <body>
        <div class="card">
            <div style="font-size: 48px; margin-bottom: 16px;">ℹ️</div>
            <h1>Kite Authentication Status</h1>
            <p>{message}</p>
            <p style="font-size: 12px; color: #64748b;">Redirect action: {safe_action} · status: {safe_status}</p>
            <a href="/dashboard.html" class="btn">Back to Dashboard</a>
        </div>
    </body>
    </html>"""
    return HTMLResponse(content=html_page)

# Serve only the explicitly allow-listed public frontend assets. The previous
# catch-all StaticFiles mount exposed repository files such as backend source,
# databases and logs, so it has been removed.
_PUBLIC_ASSETS = {
    "/dashboard.css": "dashboard.css",
    "/styles.css": "styles.css",
    "/ui.css": "ui.css",
    "/api-client.js": "api-client.js",
    "/dashboard.js": "dashboard.js",
    "/script.js": "script.js",
    "/shell.js": "shell.js",
    "/theme.js": "theme.js",
    "/config.js": "config.js",
}


def _serve_public_asset(filename: str):
    if not settings.SERVE_FRONTEND:
        raise HTTPException(status_code=404, detail="Frontend is hosted separately.")
    safe_name = os.path.basename(filename)
    file_path = os.path.join(project_root, safe_name)
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Public asset not found.")
    return FileResponse(file_path)


@app.get("/dashboard.css", include_in_schema=False)
async def dashboard_css():
    return _serve_public_asset("dashboard.css")


@app.get("/styles.css", include_in_schema=False)
async def styles_css():
    return _serve_public_asset("styles.css")


@app.get("/ui.css", include_in_schema=False)
async def ui_css():
    return _serve_public_asset("ui.css")


@app.get("/api-client.js", include_in_schema=False)
async def api_client_js():
    return _serve_public_asset("api-client.js")


@app.get("/dashboard.js", include_in_schema=False)
async def dashboard_js():
    return _serve_public_asset("dashboard.js")


@app.get("/script.js", include_in_schema=False)
async def script_js():
    return _serve_public_asset("script.js")


@app.get("/shell.js", include_in_schema=False)
async def shell_js():
    return _serve_public_asset("shell.js")


@app.get("/theme.js", include_in_schema=False)
async def theme_js():
    return _serve_public_asset("theme.js")


@app.get("/config.js", include_in_schema=False)
async def config_js():
    return _serve_public_asset("config.js")

