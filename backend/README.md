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

## Render Production Deployment (`render.yaml`)

The root [`render.yaml`](../render.yaml) Blueprint provisions:
- `filmfest2027-db` — Managed PostgreSQL database
- `filmfest2027-api` — Django + Gunicorn + WhiteNoise backend (`rootDir: backend`, `/api/health/`)
- `frames-27-film-club-rec` — Vite static frontend

### Post-Provision Environment Checklist
1. On `filmfest2027-api`:
   - Set `ALLOWED_HOSTS` to your API host (e.g. `filmfest2027-api.onrender.com`; `RENDER_EXTERNAL_HOSTNAME` is also auto-appended).
   - Set `CORS_ALLOWED_ORIGINS` and `CSRF_TRUSTED_ORIGINS` to your exact frontend HTTPS origin (e.g. `https://frames-27-film-club-rec.onrender.com`).
   - Set `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`, `EMAIL_PROVIDER` (`brevo` or `resend`), `EMAIL_PROVIDER_API_KEY`, and `DEFAULT_FROM_EMAIL` (must be verified in Brevo Senders if using `brevo`).
   - Attach a Render Persistent Disk at `/var/data` and set `MEDIA_ROOT=/var/data/media` (`SERVE_MEDIA=true`) if organizers upload disc images directly in Admin Studio.
2. On `frames-27-film-club-rec`:
   - Set `VITE_API_BASE_URL` to `https://<your-api-service>.onrender.com` and trigger a manual rebuild.
3. In Razorpay Dashboard → Webhooks:
   - Point webhook endpoint to `https://<your-api-service>.onrender.com/api/webhooks/razorpay/` with events `payment.captured`, `order.paid`, `payment.failed`.
4. Verify production settings locally before deploying:
   ```powershell
   $env:DJANGO_SETTINGS_MODULE='config.settings.production'; $env:SECRET_KEY='verify-only-long-random-secret'; backend\.venv\Scripts\python.exe backend\manage.py check --deploy
   ```