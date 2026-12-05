# Dependencies

Nothing is vendored and nothing is implicit — this is the complete list, and every
version is pinned exactly. Runtime images come from the Compose file; language
dependencies from [`backend/requirements.txt`](../backend/requirements.txt) and
[`frontend/package.json`](../frontend/package.json). Bumping them is
[`upgrade.sh`](../upgrade.sh)'s job — see [Upgrading](upgrading.md).

## Runtime images

| Image | Version | Role |
|---|---|---|
| `python` | 3.15-slim | Backend, Celery worker, Celery beat |
| `node` | 26-alpine | Next.js build and server (multi-stage, standalone output) |
| `postgres` | 19-alpine | Ledger of record — ACID, row-level locking |
| `redis` | 8-alpine | Celery broker, market-data cache, rate limits, WebAuthn challenges |

## Backend — Python

| Package | Version | What it does here |
|---|---|---|
| `fastapi` | 0.165.2 | HTTP routing, dependency injection, OpenAPI generation |
| `uvicorn[standard]` | 0.55.0 | ASGI server |
| `SQLAlchemy` | 2.1.10 | ORM and the `SELECT … FOR UPDATE` locking the ledger relies on |
| `psycopg[binary]` | 3.3.9 | PostgreSQL driver |
| `pydantic` | 2.14.4 | Request/response validation, every API boundary |
| `pydantic-settings` | 2.16.4 | Typed settings from the environment (`app/config.py`) |
| `email-validator` | 2.4.0 | Backs Pydantic's `EmailStr` |
| `redis` | 8.2.0 | Cache, rate limiter, and challenge/OTP store |
| `celery` | 5.7.0 | Scheduled orders, recurring buys, dividends, statements |
| `argon2-cffi` | 25.1.0 | Argon2id password hashing |
| `PyJWT` | 2.15.1 | Access, refresh, MFA and email-action tokens |
| `pyotp` | 2.12.4 | TOTP verification for authenticator apps |
| `cryptography` | 51.0.1 | Fernet sealing of TOTP secrets; TLS for SMTP |
| `webauthn` | 3.0.1 | Passkey registration and authentication ceremonies |
| `httpx` | 0.29.0 | Market-data provider HTTP client |
| `segno` | 1.6.6 | QR code for authenticator enrolment |
| `reportlab` | 5.1.3 | Monthly account statement PDFs |
| `openpyxl` | 3.1.5 | Excel exports of orders, transactions and dividends |
| `packaging` | 26.4 | Needed at runtime by Kombu's Redis transport (Celery worker and beat), which doesn't declare it |

Development only (`requirements-dev.txt`): `pytest` 9.1.1 — the suite runs on SQLite
with the synthetic market-data provider, so it needs no services.

## Frontend — npm

| Package | Version | What it does here |
|---|---|---|
| `next` | 16.5.0 | App Router, server components, the `/api` proxy to the backend |
| `react` · `react-dom` | 19.3.1 | UI runtime |
| `recharts` | 3.11.3 | Portfolio, allocation and performance charts |

| Dev dependency | Version | Role |
|---|---|---|
| `typescript` | 7.0.2 | Native/Go compiler; `tsc --noEmit` is the typecheck gate |
| `tailwindcss` · `@tailwindcss/postcss` | 4.3.5 | Styling |
| `postcss` | 8.5.34 | CSS pipeline |
| `@types/node` | 26.6.11 | Node type definitions |
| `@types/react` · `@types/react-dom` | 19.3.3 · 19.3.0 | React type definitions |

There is **no** UI component library, CSS-in-JS runtime, state manager, data-fetching
library or icon package: the API client is ~600 lines of `fetch` in
[`frontend/lib/api.ts`](../frontend/lib/api.ts), and components are plain React.

