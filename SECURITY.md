# Security policy

## Reporting a vulnerability

Please do not open a public issue for security problems.

Report it privately through GitHub instead:

1. Go to https://github.com/Rishavuc/stocky/security/advisories/new
   (or the repository's **Security** tab, then **Report a vulnerability**).
2. Describe the issue, the affected endpoint or file, and steps to reproduce.
3. Include the impact you expect, such as data exposure or account takeover.

We aim to acknowledge reports within 7 days and will keep you updated while we work on a fix. Please give us a reasonable chance to fix the issue before disclosing it publicly.

## Scope

In scope:

- The FastAPI backend in `backend/app` (authentication, sessions, paper trading, alerts, admin endpoints)
- The static frontend in this repository
- Deployment configuration in this repository (`render.yaml`, `vercel.json`, GitHub workflows)

Out of scope:

- Third-party services we call, such as market data providers, brokers or Telegram. Report those to the vendor.
- Issues that need a compromised device or browser
- Denial of service through high request volume
- Findings from automated scanners without a working proof of concept

## Secrets

- Never commit `.env`, API keys, broker tokens, JWT secrets or database files.
- Use `.env.example` for setting names only, with empty values.
- If a secret is committed by mistake, rotate it at the provider right away. Removing it from Git history alone is not enough.
