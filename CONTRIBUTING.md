# Contributing to StockVista

Thanks for helping out. This guide covers local setup, tests and how to open a pull request.

## Local setup

You need Python 3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt

# Optional: the real LSTM model. Without torch, predictions use the NumPy fallback.
pip install -r backend/requirements-ml.txt

cp .env.example .env   # then fill in JWT_SECRET_KEY and any keys you need
python backend/run.py
```

The app runs at http://localhost:8000 and the API docs at http://localhost:8000/docs.

Never commit `.env` or real credentials. See [SECURITY.md](SECURITY.md).

## Running tests

Tests live in `backend/tests` and must be run from the `backend` directory so `app` is importable:

```bash
pip install pytest
cd backend
python -m pytest -q
```

The test suite sets its own environment (temporary SQLite database, test JWT secret, alert worker off), so it does not need a `.env` file or network access to your real services. CI runs the same command on every push and pull request to `main`.

## Branches and commits

- Branch from `main`. Use a short prefix: `feat/`, `fix/`, `chore/`, `docs/` or `test/`, for example `fix/alert-duplicate-trigger`.
- Keep each commit focused on one change.
- Write commit subjects in the imperative, under about 72 characters: "Fix FX rate cache expiry", not "fixed stuff".
- Rebase on `main` or merge it in before opening a pull request if your branch is behind.

## Pull request checklist

- [ ] Tests pass locally (`cd backend && python -m pytest -q`)
- [ ] New behaviour has a test, or the PR explains why not
- [ ] No secrets, `.env` files, database files or logs are committed
- [ ] `.env.example` is updated if you added a new setting
- [ ] The PR description says what changed and how you checked it
