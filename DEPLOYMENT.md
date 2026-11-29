# Deployment: Vercel frontend + Render backend

## Current deployed URLs

- Frontend: https://stockvista-analysis-platform.vercel.app
- Backend: https://stockvista-api.onrender.com
- Health: https://stockvista-api.onrender.com/health
- API docs: disabled in production (`APP_ENV=production`). They are available
  locally at `http://localhost:8000/docs`.

These URLs are **not** proof that the latest source is live. Always check the
commit SHA shown by your Render/Vercel dashboard and the `/health` response
after a user-triggered redeploy.

## Architecture

- Frontend: static HTML/CSS/JS in the repository root, deployed to Vercel.
- Backend: FastAPI app in `backend/`, deployed to the existing Render service
  `stockvista-api`.
- Browser requests use `window.SV_BACKEND_URL` from `config.js`. On `vercel.app`
  hosts it points at the Render service; elsewhere it uses relative local URLs.
- User-owned alerts, trades, holdings, activity and portfolios are authorized
  from the signed JWT, not from a request-supplied user ID.
- Production storage is PostgreSQL via `DATABASE_URL`. SQLite is only for local
  development/testing unless `ALLOW_SQLITE_PRODUCTION=true` is explicitly set.

## Environment variables

Set these on the existing Render service. Values marked **secret** must never be
committed or printed in logs.

| Variable | Required in production | Purpose |
| --- | --- | --- |
| `APP_ENV` | Yes | Must be `production`; disables `/docs`, `/redoc` and `/openapi.json`. |
| `DEBUG` | No | Keep `false`. |
| `FRONTEND_URL` | Yes | Canonical Vercel origin; always appended to the CORS allowlist. |
| `SERVE_FRONTEND` | No | Keep `false` on Render; Vercel serves the UI. Local defaults to `true`. |
| `DATABASE_URL` | Yes | `postgresql+asyncpg://...` for the existing PostgreSQL database. |
| `ALLOW_SQLITE_PRODUCTION` | No | Keep `false`. Only set `true` for a deliberate short-lived SQLite test. |
| `JWT_SECRET_KEY` | Yes | Secret used to sign sessions. Rotate after the database exposure. |
| `ADMIN_USER_IDS` | No | Comma-separated user IDs allowed to update shared Kite/Binance credentials. Read a user's ID from `GET /v1/auth/me`. |
| `CORS_ORIGINS` | Yes | Extra comma-separated browser origins (e.g. local `http://localhost:5173`). Do not use `*` with credentials. |
| `GOOGLE_CLIENT_ID` | No | Public OAuth Web client ID for Google sign-in. |
| `ZERODHA_API_KEY`, `ZERODHA_API_SECRET`, `ZERODHA_ACCESS_TOKEN` | No | Shared broker data credentials; `*_ACCESS_TOKEN` is admin-managed at runtime. |
| `BINANCE_API_KEY`, `BINANCE_API_SECRET` | No | Optional authenticated Binance access; public market data works without them. |
| `BINANCE_DATA_URL` | No | Public market-data mirror; defaults to `https://data-api.binance.vision` because `api.binance.com` blocks some Render hosts. |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_DEFAULT_CHAT_ID` | No | Required for `telegram` alert delivery. Without them the event records `TELEGRAM_NOT_CONFIGURED`. |
| `ALERT_WORKER_ENABLED` | No | Default `true`; polls alerts and resting paper limit orders inside the web process. |
| `ALERT_CHECK_INTERVAL_SECONDS` | No | Default `60`. |
| `ALERT_COOLDOWN_SECONDS` | No | Default `300`; prevents repeated notifications for the same cross. |

Render free-tier web services can sleep, so in-process alert polling is
**best-effort** while the service is awake. Guaranteed delivery would require an
always-on process; no new Render service is created by this repository.

## Rotate the JWT secret safely

The old `backend/investors_eye.db` was publicly exposed. Rotate the signing key:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

1. Paste the generated value into Render as `JWT_SECRET_KEY` (do not commit it).
2. Save/redeploy the service.
3. All existing sessions become invalid; users must log in again.
4. Confirm `/health` returns `200`.

Legacy rows in the exposed SQLite file are migrated with user-owned activity
reassigned to `legacy_unassigned`, so old demo data cannot appear in a real
account. User rows keep their IDs for deliberate account recovery/password
reset.

## Migrate SQLite to PostgreSQL

Do this before pointing production at PostgreSQL. The tool is read-only against
SQLite, preserves primary keys, reports verification results, records a
migration version, and never deletes the source file.

```bash
# 1. Inspect the source and record counts.
python backend/scripts/migrate_sqlite_to_postgres.py --dry-run

# 2. Migrate to the existing PostgreSQL database. Use the same URL format Render uses.
TARGET_DATABASE_URL='postgresql+asyncpg://USER:PASSWORD@HOST:5432/DBNAME' \
  python backend/scripts/migrate_sqlite_to_postgres.py

# 3. Verify the applied version, row counts, IDs and alert relationships.
TARGET_DATABASE_URL='postgresql+asyncpg://USER:PASSWORD@HOST:5432/DBNAME' \
  python backend/scripts/migrate_sqlite_to_postgres.py --verify-only
```

When migrating from a local machine to Render's external PostgreSQL hostname,
add `TARGET_DATABASE_SSL=1` to the migration and verification commands. The
Render service itself uses the internal connection string and does not need it.

If the target is not empty and has no matching migration version, the migration
aborts instead of overwriting rows. Keep `backend/investors_eye.db` until you
have verified the PostgreSQL deployment and taken a backup. Do not delete it as
part of this release.

## Backend deploy/redeploy (user-led)

1. In Render, open the existing `stockvista-api` service.
2. Confirm the environment variables above are set. `DATABASE_URL` must be the
   PostgreSQL connection string, not SQLite.
3. Trigger **Manual Deploy → Deploy latest commit**. Do not create a new service.
4. Wait for the build and health check. Verify:
   ```text
   https://stockvista-api.onrender.com/health
   ```
   The response should be `200`; `/docs` should be unavailable in production.
5. Smoke test in the browser: register/login, add an alert, place a paper order,
   open Analyze from a Markets row, and check that token-protected requests work.

## Frontend redeploy (user-led)

Vercel auto-deploy is not enabled for this project. After the backend is healthy:

1. Open the existing Vercel project `stockvista-analysis-platform`.
2. Choose **Deployments → Redeploy** the latest commit from `main`.
3. Confirm the served `config.js` points at `https://stockvista-api.onrender.com`
   on the `vercel.app` domain.
4. Verify from the production frontend: no session-expiry banner on login,
   Analyze opens the selected symbol, Markets shows `—`/unavailable instead of
   invented numbers, and private requests carry the JWT.

## Local verification

Render installs only `backend/requirements.txt` (no PyTorch), so estimates use
the verified NumPy quantile fallback there. To exercise the real local LSTM,
install `backend/requirements-ml.txt` before running the backend locally.

```bash
cd backend
python -m compileall -q app scripts tests
python -m pytest -q tests
APP_ENV=testing DATABASE_URL='sqlite+aiosqlite:///:memory:' \
  JWT_SECRET_KEY='test_only_key_at_least_32_characters' \
  python - <<'PY'
from app.main import app
print('IMPORT_OK', len(app.routes))
PY
```

Then run the backend and open `http://localhost:8000/`. Leave
`window.SV_BACKEND_URL = ""` in `config.js` for local use.

## Demo preparation

- Create fresh demo users after JWT rotation; do not reuse credentials from the
  exposed database.
- Set `ADMIN_USER_IDS` to the demo admin's user ID before testing Kite token
  updates. Non-admin tokens must receive `403`.
- If Telegram alerts are part of the demo, set both Telegram variables.
  Otherwise expect `TELEGRAM_NOT_CONFIGURED` in alert history.
- Use open-market hours for live-price demos. Outside market hours the UI shows
  the last verified anchor and labels it as closed; simulated ticks do not move.
- Do not claim production verification until the user has redeployed Render and
  Vercel and confirmed the checks above.

## Before 2026-12-29: free Postgres expiry

The free Render PostgreSQL database expires on 2026-12-29. After that date the
data is gone. Pick one option before then:

1. **Upgrade in place (simplest).** In Render, open the database and change its
   plan to a paid instance type. The connection string stays the same, so the
   `stockvista-api` service needs no changes.
2. **Back up and move to a new database.**
   - Copy the database's External Database URL from Render.
   - Run `DATABASE_URL='<external url>' tools/backup_postgres.sh`. It writes
     `backups/stockvista-YYYYmmdd-HHMMSS.dump` (ignored by git) and prints the
     matching `pg_restore` command. It needs `pg_dump` and `pg_restore`
     (`brew install libpq` on macOS).
   - Create the new database, then run the printed `pg_restore` command with
     `NEW_DATABASE_URL` set to its external URL.
   - Set `DATABASE_URL` on the `stockvista-api` service to the new database's
     internal URL and redeploy. Check `/health` and log in with a known user.

Take a backup with the script either way, so there is a copy before any change.

## Keeping alerts alive

The alert worker runs inside the web process, so it stops when the free Render
instance sleeps after about 15 minutes without traffic.
`.github/workflows/keep-alive.yml` calls `/health` every 10 minutes to keep it
awake. It uses `https://stockvista-api.onrender.com` unless the repo variable
`BACKEND_URL` is set, and the job fails if `/health` does not return 200.
Run it by hand from the Actions tab with "Run workflow".

Limits:

- It is best-effort. GitHub can delay scheduled runs, so short sleeps can
  still happen.
- Render free gives 750 instance hours per month. That covers one always-on
  service, not two.
- GitHub may disable scheduled workflows after 60 days with no repo activity.
  Re-enable it from the Actions tab.
- The real fix is a paid always-on instance, or moving the worker to a Render
  background worker.
