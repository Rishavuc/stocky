<div align="center">

<img src="docs/assets/hero-banner.svg" alt="StockVista: markets, LSTM estimates and paper trading for India and crypto" width="100%"/>

<br/>

[![Live demo](https://img.shields.io/badge/live%20demo-vercel-000000?style=for-the-badge&logo=vercel&logoColor=white)](https://stockvista-analysis-platform.vercel.app)
[![API docs](https://img.shields.io/badge/API%20docs-swagger-85EA2D?style=for-the-badge&logo=swagger&logoColor=black)](https://stockvista-api.onrender.com/docs)
[![Tests](https://img.shields.io/github/actions/workflow/status/Rishavuc/stocky/tests.yml?branch=main&style=for-the-badge&label=tests)](https://github.com/Rishavuc/stocky/actions/workflows/tests.yml)

![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)
![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-2.0-D71F00?logo=sqlalchemy&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-prod-4169E1?logo=postgresql&logoColor=white)
![PyTorch](https://img.shields.io/badge/PyTorch-LSTM-EE4C2C?logo=pytorch&logoColor=white)
![Render](https://img.shields.io/badge/backend-Render-46E3B7?logo=render&logoColor=black)
![License: MIT](https://img.shields.io/badge/license-MIT-yellow.svg)

**A web terminal for Indian equities, F&O, mutual funds and crypto.**<br/>
Live quotes, technical and fundamental analysis, LSTM price estimates with backtests, and a ₹10 lakh paper trading desk.

[Live demo](https://stockvista-analysis-platform.vercel.app) · [API docs](https://stockvista-api.onrender.com/docs) · [Quick start](#-quick-start) · [Architecture](#-architecture) · [Deployment](DEPLOYMENT.md)

</div>

---

## 📚 Table of contents

- [What it does](#-what-it-does)
- [Architecture](#-architecture)
- [How the pieces work](#-how-the-pieces-work)
  - [Live market data and alerts](#live-market-data-and-alerts)
  - [LSTM estimates](#lstm-estimates)
  - [Paper trading](#paper-trading)
  - [Authentication and audit trail](#authentication-and-audit-trail)
- [Tech stack](#-tech-stack)
- [Quick start](#-quick-start)
- [Configuration](#-configuration)
- [API reference](#-api-reference)
- [Project structure](#-project-structure)
- [Testing](#-testing)
- [Deployment](#-deployment)
- [Contributing](#-contributing)
- [Security](#-security)
- [Disclaimer](#%EF%B8%8F-disclaimer)
- [License](#-license)

---

## ✨ What it does

| | Feature | Highlights |
|---|---|---|
| 📡 | **Live markets** | NIFTY 50, SENSEX, BANK NIFTY, global indices, sectors, market breadth, FII/DII flows, currencies and crypto. Streams ticks over a WebSocket. |
| 🔬 | **Analysis terminal** | RSI, MACD and moving averages, option chain with PCR, OI buildup and Greeks, mutual fund NAV, alpha, beta, Sharpe and a SIP calculator. |
| 🧠 | **LSTM estimates** | LSTM, Bi-LSTM or GRU models trained with pinball quantile loss. Forecast bands for 3, 7, 14 and 30 days, a walk-forward backtest scorecard and CSV export. |
| 💸 | **Paper trading** | ₹10,00,000 virtual cash. `MARKET` and `LIMIT` orders on `CNC` delivery or 5x `MIS` intraday, with live P&L and an equity curve. |
| 🔔 | **Alerts** | Price and indicator rules checked by a background worker and delivered to Telegram, with a cooldown so you are not spammed. |
| 🔌 | **Broker integrations** | Zerodha Kite Connect login and quotes, Binance account and market data, plus CSV trade import into one unified trade book. |
| 🎓 | **Learn** | Curated courses (Zerodha Varsity, NSE Academy, YouTube, Coursera), quizzes and bookmarks. |
| 🔐 | **Accounts** | Email and Google sign-in, PBKDF2 password hashing, JWT sessions and an activity audit trail with secrets stripped. |

---

## 🏗️ Architecture

<p align="center">
  <img src="docs/assets/architecture.svg" alt="StockVista system architecture" width="100%"/>
</p>

- **Frontend:** static HTML, CSS and vanilla JS pages hosted on Vercel. Every page talks to the backend through one client, [`api-client.js`](api-client.js), over REST and a WebSocket.
- **Backend:** one async FastAPI app ([`backend/app/main.py`](backend/app/main.py)) on Render. Routes stay thin and hand work to services in [`backend/app/services/`](backend/app/services).
- **Data:** SQLAlchemy async engine. SQLite for local development, PostgreSQL in production. The app refuses to start in production on SQLite unless you override it on purpose.
- **Outside world:** Binance, Zerodha Kite Connect and yfinance (NSE/BSE) for market data, Telegram for alert delivery.

---

## 🔍 How the pieces work

### Live market data and alerts

<p align="center">
  <img src="docs/assets/realtime-flow.svg" alt="Live market data and alert worker flow" width="100%"/>
</p>

- **One door to the outside:** `market_ingest` is the only service that calls data providers. Quotes come from Zerodha Kite when a token is set, Binance for crypto (via `data-api.binance.vision`, since `api.binance.com` geo-blocks Render), and yfinance for NSE/BSE with `.NS`, then `.BO` fallbacks. Results are cached for 5 to 45 seconds.
- **No fake prices in production:** if every source fails, production returns no price. Only development returns a quote flagged `is_synthetic`.
- **WebSocket:** `/ws/stream` sends an `INITIAL_SNAPSHOT`, then a `TICK` snapshot every 1.5 seconds, and answers `PING` with `PONG`. The browser reconnects 5 seconds after a drop.
- **Alert worker:** starts with the app (FastAPI lifespan) and checks `PRICE_CROSSES_ABOVE` and `PRICE_CROSSES_BELOW` rules every `ALERT_CHECK_INTERVAL_SECONDS` (default 60, minimum 15). Each rule waits `ALERT_COOLDOWN_SECONDS` (default 300) before firing again. Events always show in-app, and go to Telegram when the bot token and chat ID are set.
- **Same loop, second job:** it also fills pending paper trading limit orders.

### LSTM estimates

<p align="center">
  <img src="docs/assets/lstm-pipeline.svg" alt="LSTM estimates pipeline" width="100%"/>
</p>

- **Bands, not single guesses:** the model learns the 10th, 50th and 90th percentile of future prices (pinball loss, q = 0.1, 0.5, 0.9), so the UI shows a range.
- **Input:** up to 500 daily candles, close-price log returns in 60-bar windows, scaled on the training split only.
- **Network:** LSTM(48) → Dropout(0.2) → LSTM(24) → Dense(3), with Bi-LSTM and GRU variants. Early stopping, fixed seed.
- **Honest backtest:** walk-forward on the last 20% of windows, no shuffling. It reports Sharpe, win/loss, max drawdown, directional accuracy, MAE, RMSE and R², and compares against naive and moving-average baselines. If a baseline wins, the scorecard says `CHALLENGER_BASELINE_WINS`.
- **NumPy fallback:** PyTorch is optional ([`backend/requirements-ml.txt`](backend/requirements-ml.txt)). Without it, or with fewer than 90 closes, the service builds bands from the stock's own empirical return percentiles.
- **Production note:** Render skips torch to keep the free build small, so the live demo serves the NumPy fallback. Install the ML requirements locally to run the real LSTM.

### Paper trading

<p align="center">
  <img src="docs/assets/paper-trading.svg" alt="Paper trading order lifecycle" width="100%"/>
</p>

- **Start:** every user gets ₹10,00,000 of virtual cash.
- **Margin:** `CNC` needs the full order value. `MIS` needs one fifth (5x leverage) and is NSE stocks only. Crypto can be fractional and is converted at the live USD/INR rate.
- **Fills:** a `MARKET` order, or a `LIMIT` that is already marketable, fills at the live price. Other limits wait as `PENDING` until the background worker fills them at the limit or better.
- **Real prices only:** orders never fill on synthetic quotes.
- **P&L:** positions track a weighted average price. Realized and unrealized P&L feed an equity curve, and you can square off or reset at any time.

### Authentication and audit trail

<p align="center">
  <img src="docs/assets/auth-flow.svg" alt="Authentication flow" width="100%"/>
</p>

- **Passwords:** PBKDF2-HMAC-SHA256, 100,000 iterations, a random per-user salt, and a constant-time compare.
- **Sessions:** HS256 JWTs that last 24 hours, sent as `Authorization: Bearer`. Production refuses to start with a default or short secret.
- **Google sign-in:** verified server side and requires a verified email. It only turns on when `GOOGLE_CLIENT_ID` is set.
- **Audit trail:** signups, logins (including failed ones), logouts and authenticated `/v1/` calls go to `user_activities`. Any key that looks like a password, token or API key is stripped first, and each user keeps at most 5,000 rows.

---

# 📊 StockVista
### AI-Powered Stock Market Analysis and Prediction Platform

<p align="center">
  <img src="D:\downloads\StockVista_Capstone_CPG339\StockVista_Capstone_CPG339\3_Poster"
       alt="StockVista Project Poster"
       width="100%">
</p>

---

## 🧰 Tech stack

| Layer | Tools |
|---|---|
| Frontend | HTML5, CSS3, vanilla JavaScript, day/night theme |
| API | FastAPI, Uvicorn, Pydantic v2, WebSockets |
| Data | SQLAlchemy 2 (async), aiosqlite, asyncpg, pandas, NumPy, SciPy |
| ML | PyTorch LSTM (optional), NumPy fallback |
| Market data | Binance, Zerodha Kite Connect, yfinance, Groww FII/DII table |
| Auth | PBKDF2-HMAC-SHA256, PyJWT, Google Identity |
| Hosting | Vercel (frontend), Render (API + PostgreSQL), GitHub Actions |

---

## 🚀 Quick start

**Prerequisites:** Python 3.10+ and Git.

```bash
git clone https://github.com/Rishavuc/stocky.git
cd stocky
```

```bash
python -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r backend/requirements.txt
```

Optional, for the real LSTM instead of the NumPy fallback:

```bash
pip install -r backend/requirements-ml.txt
```

```bash
cp .env.example .env
python backend/run.py
```

Then open:

| Page | URL |
|---|---|
| Web terminal | http://localhost:8000/ |
| Sign in / register | http://localhost:8000/login.html |
| LSTM estimates | http://localhost:8000/estimates.html |
| Mock trading | http://localhost:8000/mock-trading.html |
| OpenAPI docs | http://localhost:8000/docs |

**Read-only database viewer:** run `venv/bin/python tools/db_viewer.py` and open http://127.0.0.1:8011/. It opens `backend/investors_eye.db` read-only, hides password hashes and salts, and has no write or raw SQL endpoints.

---

## ⚙️ Configuration

All settings live in `.env` (see [`.env.example`](.env.example)). Broker keys are optional; the app runs on public data without them.

| Variable | Purpose |
|---|---|
| `APP_ENV`, `DEBUG` | Environment name and debug mode |
| `DATABASE_URL` | SQLite locally, PostgreSQL in production |
| `ALLOW_SQLITE_PRODUCTION` | Safety switch, keep `false` in production |
| `JWT_SECRET_KEY`, `JWT_ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES` | Session tokens |
| `SERVE_FRONTEND`, `FRONTEND_URL`, `CORS_ORIGINS` | Frontend hosting and CORS |
| `ADMIN_USER_IDS` | Users allowed to update the shared Kite token |
| `GOOGLE_CLIENT_ID` | Google sign-in |
| `ZERODHA_API_KEY`, `ZERODHA_API_SECRET` (or `KITE_*`) | Zerodha Kite Connect |
| `BINANCE_API_KEY`, `BINANCE_API_SECRET`, `BINANCE_DATA_URL` | Binance |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_DEFAULT_CHAT_ID` | Alert delivery |
| `ALERT_WORKER_ENABLED`, `ALERT_CHECK_INTERVAL_SECONDS`, `ALERT_COOLDOWN_SECONDS` | Alert worker |

---

## 📖 API reference

Full interactive docs are at [`/docs`](https://stockvista-api.onrender.com/docs). The main groups:

| Prefix | What it covers |
|---|---|
| `/v1/auth` | Register, login, Google sign-in, `me`, logout, activity |
| `/v1/markets` | Indices, global indices, trending, sectors, breadth, FII/DII, stocks, crypto, currencies, mutual funds |
| `/v1/instruments`, `/v1/quotes`, `/v1/candles` | Search, quotes and OHLCV candles |
| `/v1/analysis` | Technicals, option chain, fund growth and details, crypto metrics |
| `/v1/estimates/{symbol}` | LSTM forecast and `/backtest` (legacy `/v1/predictions` still works) |
| `/v1/paper` | Portfolio, place and cancel orders, square off, reset |
| `/v1/trades`, `/v1/portfolio/holdings`, `/v1/brokers/connect` | Unified trade book and CSV upload |
| `/v1/alerts` | Create, list and delete rules, alert history |
| `/v1/learn` | Courses and quizzes |
| `/v1/integrations` | Broker status, Kite login and token, Binance account |
| `/ws/stream` | Real-time tick stream |

---

## 🗂️ Project structure

```text
stocky/
├── index.html, markets.html, analysis.html,   # frontend pages
│   predictions.html, mock-trading.html, ...
├── api-client.js                               # one REST + WebSocket client
├── backend/
│   ├── app/
│   │   ├── main.py                             # FastAPI app and lifespan
│   │   ├── config.py, database.py, security.py
│   │   ├── routes/                             # thin HTTP and WS handlers
│   │   ├── services/                           # ingest, ML, trading, alerts
│   │   ├── models/, schemas/                   # SQLAlchemy and Pydantic
│   ├── scripts/migrate_sqlite_to_postgres.py
│   └── tests/
├── tools/                                      # db viewer, backup, smoke test
├── docs/assets/                                # animated diagrams
├── render.yaml, vercel.json                    # deployment
└── .github/workflows/                          # tests and keep-alive
```

---

## 🧪 Testing

```bash
pip install pytest
cd backend && python -m pytest -q
```

Tests cover security, paper trading and predictions, alerts and FX, and the SQLite to PostgreSQL migration. They also run on every push and pull request through [GitHub Actions](.github/workflows/tests.yml).

After a deploy, [`tools/smoke_test.py`](tools/smoke_test.py) checks the live API end to end.

---

## ☁️ Deployment

<p align="center">
  <img src="docs/assets/deploy-pipeline.svg" alt="Deployment pipeline" width="100%"/>
</p>

- **Frontend:** Vercel serves the static pages. `vercel.json` rewrites `/estimates.html` to `predictions.html`, and `config.js` points the pages at the API.
- **Backend:** Render builds from [`render.yaml`](render.yaml) (Python 3.12, `uvicorn app.main:app`) and health-checks `/health`.
- **Redeploys are manual** on both Vercel and Render. Pushing to GitHub does not ship by itself.
- **Database:** Render PostgreSQL through `DATABASE_URL`. Back it up with [`tools/backup_postgres.sh`](tools/backup_postgres.sh) (`pg_dump` custom format).
- **Keep-alive:** a GitHub Action curls `/health` every 10 minutes so the free instance does not sleep.
- **Smoke test:** [`tools/smoke_test.py`](tools/smoke_test.py) registers two throwaway users and checks that neither can see the other's alerts or orders. Non-local targets need `--yes-production`.

Full steps are in [DEPLOYMENT.md](DEPLOYMENT.md).

---

## 🤝 Contributing

Pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) for setup, conventions and the PR checklist.

## 🔒 Security

Secrets stay out of git through `.gitignore` and are only set as environment variables. To report a vulnerability, follow [SECURITY.md](SECURITY.md) instead of opening a public issue.

## ⚠️ Disclaimer

StockVista is for education and analysis only. Estimates are statistical models, not investment advice, and paper trading uses virtual money. Do your own research before trading real capital.

## 📄 License

[MIT](LICENSE). Built for learning and analysis.
