#!/usr/bin/env python3
"""Live authenticated smoke test for the StockVista API.

Registers two throwaway users, exercises alerts, paper trading and the
read-only portfolio/activity routes as user A, then checks that user B
cannot see or touch user A's data. Cleans up what it created.

Stdlib only. Usage:
    python tools/smoke_test.py                       # http://127.0.0.1:8000
    python tools/smoke_test.py --base-url http://localhost:8765
    python tools/smoke_test.py --base-url https://api.example.com --yes-production

It creates real accounts, so non-local URLs need --yes-production.
Passwords are generated here and never printed.
"""
import argparse
import json
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

# Resting LIMIT BUY far below market: never fills, costs nothing, cancellable.
# Crypto first (24/7 feed), then an NSE stock as fallback.
PAPER_CANDIDATES = [
    {"symbol": "BTCUSDT", "qty": 0.0001, "price": 1.0},
    {"symbol": "RELIANCE", "qty": 1, "price": 1.0},
]


class Smoke:
    def __init__(self, base_url: str, timeout: float):
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.failures = 0
        self.passes = 0
        self.skips = 0

    # ---------- HTTP ----------
    def call(self, method, path, token=None, body=None, query=None):
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", "stockvista-smoke-test/1.0")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.status, _json(resp.read())
        except urllib.error.HTTPError as err:
            return err.code, _json(err.read())
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            return 0, {"error": str(err)}

    # ---------- reporting ----------
    def check(self, name, ok, detail=""):
        if ok:
            self.passes += 1
            print(f"PASS  {name}")
        else:
            self.failures += 1
            print(f"FAIL  {name}" + (f"  ({detail})" if detail else ""))
        return ok

    def skip(self, name, reason):
        self.skips += 1
        print(f"SKIP  {name}  ({reason})")


def _json(raw: bytes):
    try:
        return json.loads(raw.decode() or "null")
    except ValueError:
        return {"raw": raw[:200].decode(errors="replace")}


def _detail(status, body):
    msg = body.get("detail") if isinstance(body, dict) else None
    return f"HTTP {status}" + (f": {msg}" if msg else "")


def register_and_login(s: Smoke, label: str):
    email = f"smoke-{secrets.token_hex(6)}@example.com"
    password = secrets.token_urlsafe(18)  # never printed
    status, body = s.call("POST", "/v1/auth/register", body={
        "name": f"Smoke {label} {secrets.token_hex(3)}",
        "email": email,
        "password": password,
        "trading_interest": "stocks",
    })
    if not s.check(f"register user {label}", status == 200 and body.get("access_token"),
                   _detail(status, body)):
        return None, None
    status, body = s.call("POST", "/v1/auth/login",
                          body={"username_or_email": email, "password": password})
    ok = status == 200 and bool(body.get("access_token"))
    s.check(f"login user {label}", ok, _detail(status, body))
    if not ok:
        return None, None
    token, uid = body["access_token"], body["user"]["id"]
    status, me = s.call("GET", "/v1/auth/me", token=token)
    s.check(f"/v1/auth/me returns user {label}",
            status == 200 and me.get("authenticated") and me["user"]["id"] == uid,
            _detail(status, me))
    return token, uid


def main():
    ap = argparse.ArgumentParser(description="Authenticated API smoke test")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--yes-production", action="store_true",
                    help="allow a non-localhost URL (creates real throwaway accounts)")
    ap.add_argument("--strict-market", action="store_true",
                    help="fail instead of skip when no verified live price is available")
    args = ap.parse_args()

    host = urllib.parse.urlparse(args.base_url).hostname or ""
    if host not in LOCAL_HOSTS and not args.yes_production:
        print(f"Refusing to run against non-local host '{host}'. This script creates "
              "accounts; pass --yes-production if you really mean it.", file=sys.stderr)
        return 2

    s = Smoke(args.base_url, args.timeout)
    print(f"Smoke test against {s.base}")

    # 1. Health
    status, body = s.call("GET", "/health")
    if not s.check("GET /health is 200", status == 200, _detail(status, body)):
        print("Server unreachable or unhealthy; stopping.")
        return 1

    # 2. Unauthenticated access is rejected
    for path in ("/v1/alerts", "/v1/paper/portfolio", "/v1/auth/activity", "/v1/portfolio/holdings"):
        status, body = s.call("GET", path)
        s.check(f"GET {path} without token is 401", status == 401, _detail(status, body))
    status, body = s.call("GET", "/v1/alerts", token="not.a.real.token")
    s.check("GET /v1/alerts with forged token is 401", status == 401, _detail(status, body))

    # 3. Two users
    token_a, uid_a = register_and_login(s, "A")
    token_b, uid_b = register_and_login(s, "B")
    if not (token_a and token_b):
        print("Could not obtain both tokens; stopping.")
        return 1
    s.check("users A and B have distinct ids", uid_a != uid_b)

    alert_id = None
    order_id = None
    try:
        # 4. User A: alert
        status, body = s.call("POST", "/v1/alerts", token=token_a, body={
            "symbol": "RELIANCE",
            "condition_type": "PRICE_CROSSES_ABOVE",
            "target_value": 999999.0,
            "channels": "in_app",
        })
        if s.check("A creates alert", status == 200 and isinstance(body, dict) and "id" in body,
                   _detail(status, body)):
            alert_id = body["id"]

        status, body = s.call("GET", "/v1/alerts", token=token_a)
        s.check("A lists alerts and sees own alert",
                status == 200 and any(r.get("id") == alert_id for r in body or []),
                _detail(status, body))
        status, body = s.call("GET", "/v1/alerts/history", token=token_a)
        s.check("A reads alert history", status == 200 and isinstance(body, list), _detail(status, body))

        # 5. User A: paper trading (resting limit order)
        status, body = s.call("GET", "/v1/paper/portfolio", token=token_a)
        s.check("A reads paper portfolio (fresh book, cash 1,000,000)",
                status == 200 and (body or {}).get("cash_balance") == 1000000.0
                and not body.get("pending_orders"),
                _detail(status, body))

        last = None
        for cand in PAPER_CANDIDATES:
            status, body = s.call("POST", "/v1/paper/orders", token=token_a, body={
                "symbol": cand["symbol"], "side": "BUY", "product": "CNC",
                "order_type": "LIMIT", "qty": cand["qty"], "price": cand["price"],
            })
            last = (cand["symbol"], status, body)
            if status == 200 and body.get("status") == "PENDING":
                order_id = body.get("order_id")
                break
        if order_id is not None:
            s.check(f"A places resting LIMIT order ({last[0]})", True)
            status, body = s.call("GET", "/v1/paper/portfolio", token=token_a)
            pending = (body or {}).get("pending_orders") or []
            s.check("A sees pending order in portfolio",
                    status == 200 and any(o.get("id") == order_id for o in pending),
                    _detail(status, body))
        else:
            sym, status, body = last
            msg = _detail(status, body)
            if status == 400 and "live price" in msg.lower() and not args.strict_market:
                s.skip("A places resting LIMIT order", f"no verified live price: {msg}")
            else:
                s.check("A places resting LIMIT order", False, f"{sym} {msg}")

        # 6. User A: other read routes
        status, body = s.call("GET", "/v1/portfolio/holdings", token=token_a)
        s.check("A reads unified holdings", status == 200, _detail(status, body))
        status, body = s.call("GET", "/v1/trades", token=token_a)
        s.check("A reads trade book", status == 200 and isinstance(body, list), _detail(status, body))
        status, body = s.call("GET", "/v1/auth/activity", token=token_a)
        events = [a.get("event_type") for a in (body or {}).get("activities", [])]
        s.check("A reads own activity (register + login present)",
                status == 200 and body.get("user_id") == uid_a
                and "register" in events and "login_success" in events,
                _detail(status, body))

        # 7. User B: isolation
        status, body = s.call("GET", "/v1/alerts", token=token_b)
        s.check("B alert list does not contain A's alert",
                status == 200 and alert_id is not None
                and all(r.get("id") != alert_id for r in body or []),
                _detail(status, body))
        if alert_id is not None:
            status, body = s.call("DELETE", f"/v1/alerts/{alert_id}", token=token_b)
            s.check("B cannot delete A's alert (403/404)", status in (403, 404), _detail(status, body))
            status, body = s.call("GET", "/v1/alerts", token=token_a)
            s.check("A's alert still exists after B's attempt",
                    status == 200 and any(r.get("id") == alert_id for r in body or []),
                    _detail(status, body))
        status, body = s.call("GET", "/v1/paper/portfolio", token=token_b)
        s.check("B paper portfolio has no pending orders from A",
                status == 200 and not (body or {}).get("pending_orders"),
                _detail(status, body))
        if order_id is not None:
            status, body = s.call("DELETE", f"/v1/paper/orders/{order_id}", token=token_b)
            s.check("B cannot cancel A's paper order (403/404)", status in (403, 404),
                    _detail(status, body))
        status, body = s.call("GET", "/v1/auth/activity", token=token_b)
        s.check("B activity is only B's own",
                status == 200 and body.get("user_id") == uid_b
                and uid_a not in json.dumps(body),
                _detail(status, body))
    finally:
        # 8. Cleanup (accounts themselves have no delete endpoint)
        if order_id is not None:
            status, body = s.call("DELETE", f"/v1/paper/orders/{order_id}", token=token_a)
            s.check("cleanup: A cancels paper order", status == 200, _detail(status, body))
        if alert_id is not None:
            status, body = s.call("DELETE", f"/v1/alerts/{alert_id}", token=token_a)
            s.check("cleanup: A deletes alert", status == 200, _detail(status, body))
            status, body = s.call("GET", "/v1/alerts", token=token_a)
            s.check("cleanup: alert gone from A's list",
                    status == 200 and all(r.get("id") != alert_id for r in body or []),
                    _detail(status, body))
        for tok in (token_a, token_b):
            s.call("POST", "/v1/auth/logout", token=tok)

    print(f"\n{s.passes} passed, {s.failures} failed, {s.skips} skipped")
    print("Note: the two smoke-*@example.com accounts remain; there is no account delete endpoint.")
    return 1 if s.failures else 0


if __name__ == "__main__":
    sys.exit(main())
