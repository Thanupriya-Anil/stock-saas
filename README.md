# Stock SaaS

Multi-tenant inventory and warehouse management SaaS built with Django, Django REST Framework, PostgreSQL, Next.js (App Router, TypeScript, Tailwind CSS), and Docker Compose.

## Prerequisites

- **Docker** and **Docker Compose** (v2+, `docker compose`)
- **Git**

## Setup & Running

1. **Create your local environment file** (never commit `.env`):
   ```bash
   cp .env.example .env
   ```
   Update `DJANGO_SECRET_KEY` and `POSTGRES_PASSWORD` in `.env` before deploying outside local development.

2. **Build and start all services** (`postgres`, `backend`, `frontend`):
   ```bash
   docker compose up --build
   ```
   - Backend API: http://localhost:8000/api/v1/health/
   - OpenAPI / Swagger Docs: http://localhost:8000/api/docs/
   - Frontend: http://localhost:3000

## Database Migrations & Verification

The `backend` container runs `python manage.py migrate` on startup, and you can also run migrations manually at any time:

```bash
docker compose exec backend python manage.py migrate
```

To verify PostgreSQL directly with `psql` (the Compose service name is `postgres`):

```bash
docker compose exec postgres psql -U stock_user -d stock_saas -c "\dt"
```

*(Replace `stock_user` / `stock_saas` if you changed `POSTGRES_USER` / `POSTGRES_DB` in `.env`.)*

## Environment Variables

| Variable | Used By | Purpose |
| :--- | :--- | :--- |
| `POSTGRES_DB` | `postgres`, `backend` | PostgreSQL database name (single source of truth). |
| `POSTGRES_USER` | `postgres`, `backend` | PostgreSQL username. |
| `POSTGRES_PASSWORD` | `postgres`, `backend` | PostgreSQL password. |
| `POSTGRES_HOST` | `backend` | Database hostname (`postgres` inside Docker Compose). |
| `POSTGRES_PORT` | `backend` | Database port (`5432`). |
| `DJANGO_SECRET_KEY` | `backend` | Django cryptographic signing key. |
| `DJANGO_DEBUG` | `backend` | Enable debug mode (`True` for local dev, `False` in prod). |
| `DJANGO_ALLOWED_HOSTS` | `backend` | Comma-separated allowed `Host` headers. |
| `CORS_ALLOWED_ORIGINS` | `backend` | Comma-separated frontend origins allowed for CORS. |
| `JWT_ACCESS_TOKEN_MINUTES` | `backend` | Access JWT lifetime in minutes (default `15`). |
| `JWT_REFRESH_TOKEN_DAYS` | `backend` | Refresh JWT lifetime in days (default `7`). |
| `AUTH_THROTTLE_RATE` | `backend` | DRF `ScopedRateThrottle` rate for auth endpoints (e.g. `10/min`). |
| `NEXT_PUBLIC_API_URL` | `frontend` | Base URL for backend API requests from the browser. |

## Code Quality & Tests

Run inside the running Docker containers:

```bash
# Backend checks
docker compose exec backend ruff check config apps
docker compose exec backend black --check config apps manage.py
docker compose exec backend pytest

# Frontend checks
docker compose exec frontend npm run lint
```

## Stock Movement Permissions Assumption

- **All authenticated company members** (`ADMIN`, `MANAGER`, `STAFF`) can read `/api/v1/stock-levels/` and `/api/v1/movements/`.
- **`STAFF`** can record operational day-to-day movements (`PURCHASE_IN`, `SALE_OUT`, `RETURN`).
- **`MANAGER` and `ADMIN`** are required to record `TRANSFER` and `ADJUSTMENT` movements because warehouse transfers and manual inventory adjustments carry higher shrinkage/audit risk.

## Demo Data & Credentials

Seed two isolated demo companies (**Acme Traders** with 30 products and 150 movements over 45 days, and **Globex Supplies** with 3 products) via `record_movement()`:

```bash
docker compose exec backend python manage.py seed_demo
```

Pass `--reset` to remove and re-seed only the two demo tenants:

```bash
docker compose exec backend python manage.py seed_demo --reset
```

| Company | Role | Email | Password |
| :--- | :--- | :--- | :--- |
| Acme Traders | Admin | `admin@acme.test` | `DemoPass123!` |
| Acme Traders | Manager | `manager@acme.test` | `DemoPass123!` |
| Acme Traders | Staff | `staff@acme.test` | `DemoPass123!` |
| Globex Supplies | Admin | `admin@globex.test` | `DemoPass123!` |


