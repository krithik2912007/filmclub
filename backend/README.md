# FILM FEST 2027 — Backend (Django + PostgreSQL)

## Local Setup (PostgreSQL Required)

1. Ensure PostgreSQL is running locally on `localhost:5432`.
2. Create the local development database and user (run once as your PostgreSQL superuser in `psql` or pgAdmin):

```sql
CREATE USER filmfest_user WITH PASSWORD 'filmfest_dev_pass';
ALTER USER filmfest_user CREATEDB;
CREATE DATABASE filmfest2027_dev OWNER filmfest_user;
```

3. Copy `.env.example` from the repository root to `.env` (or `backend/.env`) and update values if needed.
4. Apply migrations:

```powershell
backend\.venv\Scripts\python.exe backend\manage.py migrate
```

5. Create an Admin account (for Django Admin & the frontend Admin Event Studio):

```powershell
backend\.venv\Scripts\python.exe backend\manage.py createsuperuser
```

6. (Optional) Seed the 11 official proposal events for quick setup/demo:

```powershell
backend\.venv\Scripts\python.exe backend\manage.py seed_official_events
```

7. Run automated tests against PostgreSQL:

```powershell
backend\.venv\Scripts\pytest.exe backend\tests -v
```

8. Start the Django development server:

```powershell
backend\.venv\Scripts\python.exe backend\manage.py runserver 8000
```

## Render Deployments & Operations Runbook

> **Detailed Backup, Restore, Oregon → Singapore Migration, and Razorpay Checklists:** See [`../docs/OPERATIONS_RUNBOOK.md`](../docs/OPERATIONS_RUNBOOK.md) and Windows PowerShell helpers under [`../scripts/ops/`](../scripts/ops/). Do not run backup, restore, or infrastructure cutover steps without following that runbook.

- [`render.yaml`](../render.yaml) — Existing production static frontend (`frames-27-film-club-rec`).
- [`render.preview.yaml`](../render.preview.yaml) — Isolated Preview stack (`rec-film-fest-2027` static site, `rec-film-fest-2027-api` Django API, `rec-film-fest-2027-db` PostgreSQL).

### Post-Provision Environment Checklist
1. On the backend API service:
   - Set `ALLOWED_HOSTS` to your API host (e.g. `rec-film-fest-2027-api.onrender.com`; `RENDER_EXTERNAL_HOSTNAME` is also auto-appended).
   - Set `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`, and `FRONTEND_URL` to your exact frontend HTTPS origin.
   - Set `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`, `EMAIL_PROVIDER` (`brevo` or `resend`), `EMAIL_PROVIDER_API_KEY`, `DEFAULT_FROM_EMAIL`, `INTERNAL_CRON_SECRET`, `OPS_ALERT_EMAILS`, `DRF_NUM_PROXIES`, and `CLOUDINARY_URL` (recommended for persistent uploaded disc images; `/var/data/media` with `SERVE_MEDIA=true` only applies where a persistent disk is attached).
2. On the frontend static site:
   - Set `VITE_API_BASE_URL` to `https://<your-api-service>.onrender.com` and trigger a manual rebuild.
3. In Razorpay Dashboard → Webhooks:
   - Point webhook endpoint to `https://<your-api-service>.onrender.com/api/webhooks/razorpay/` with `payment.captured`, `order.paid`, and `payment.failed` (plus optional financial-event audit webhooks documented in `docs/OPERATIONS_RUNBOOK.md`).
4. Verify production settings locally before deploying:
   ```powershell
   $env:DJANGO_SETTINGS_MODULE='config.settings.production'; $env:SECRET_KEY='verify-only-long-random-secret'; backend\.venv\Scripts\python.exe backend\manage.py check --deploy
   ```