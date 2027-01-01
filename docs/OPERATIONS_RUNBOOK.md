# FILM FEST 2027 — Database Continuity & Infrastructure Operations Runbook

> **Scope & Purpose:** Operator-ready runbook for PostgreSQL backup, isolated local restore verification, disaster recovery, Oregon-to-Singapore API cutover, financial integrity preservation, and Razorpay production pre-flight checks for **FILM FEST 2027 (22–23 January 2027)**.

---

## Operation Label Legend & Environment Boundaries

Every step in this runbook is explicitly tagged so an operator knows where it runs and what authorization it needs:

| Tag | Meaning |
| --- | --- |
| `LOCAL ONLY` | Runs strictly on the operator's local workstation (or local `localhost` PostgreSQL). Zero remote writes. |
| `PREVIEW` | Targets the isolated preview environment defined in [`render.preview.yaml`](../render.preview.yaml): `rec-film-fest-2027` (static frontend), `rec-film-fest-2027-api` (Django API, currently Oregon), and `rec-film-fest-2027-db` (PostgreSQL in Singapore, free plan expiring `2027-01-15`). |
| `PRODUCTION` | Targets the production environment: `frames-27-film-club-rec` static site (defined in [`render.yaml`](../render.yaml)) and its dedicated production API & production PostgreSQL database (separate from Preview). |
| `MANUAL DASHBOARD ACTION` | Operator action performed inside Render Dashboard or Razorpay Dashboard web UI. |
| `REQUIRES APPROVAL` | High-impact cutover, database upgrade, live payment activation, or destructive recovery step requiring explicit lead/project-owner sign-off before execution. |

> **CRITICAL BOUNDARY RULE:** Migrating, upgrading, or verifying **`PREVIEW`** does **NOT** automatically migrate, upgrade, or validate **`PRODUCTION`**. Preview (`rec-film-fest-2027*`) and Production (`frames-27-film-club-rec*`) are completely separate services, databases, and Razorpay environments and must execute their own full runbook pass independently.

---

## 1. PostgreSQL Backup Procedure (`LOCAL ONLY` workstation → external source)

All backups use PostgreSQL custom-format archive (`pg_dump -Fc`) executed from the operator's Windows workstation using PostgreSQL client tools (`pg_dump.exe`, `psql.exe`, verified at `C:\Program Files\PostgreSQL\18\bin`).

### Security Rules (Mandatory)
1. **Never** store database passwords, connection URLs, or service keys in Git repositories, `.ps1` scripts, batch files, or `.manifest.json` files.
2. **Never** pass credentials as bare command-line flags where `PGPASSWORD` or full `postgres://...` URLs appear in process lists; use masked interactive prompts (`Read-Host -AsSecureString`) and transient process-scoped environment variables cleared in `finally {}`.
3. Store backup files **outside the Git repository** (default: `%LOCALAPPDATA%\filmfest-backups\`) so PII and financial records are never accidentally staged or pushed.

### Automated Operator Procedure (`scripts/ops/backup_postgres.ps1`)
`[LOCAL ONLY]` `[REQUIRES APPROVAL before touching PRODUCTION DB]`

1. Open **Render Dashboard → PostgreSQL service → Connect → External Database URL** (`[MANUAL DASHBOARD ACTION]`) and copy the External Database URL to your clipboard (includes TLS hostname).
2. Run the helper script in PowerShell (do **not** save the URL into command history):

```powershell
# For Preview database drill/backup:
.\scripts\ops\backup_postgres.ps1 -EnvironmentLabel preview

# For Production database backup (REQUIRES APPROVAL):
.\scripts\ops\backup_postgres.ps1 -EnvironmentLabel production
```

3. Paste the External Database URL when prompted (input is masked by `Read-Host -AsSecureString`).
4. What the script enforces automatically:
   - Extracts URI parts securely into process-scoped `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`, and `PGSSLMODE=require` (clearing them unconditionally in `finally`).
   - Checks connectivity and captures `current_database()` + `version()` via `psql.exe`.
   - Creates a collision-resistant filename: `filmfest_<env>_<yyyyMMddTHHmmssZ>_pid<PID>_<6hex>.dump` and aborts if the path already exists.
   - Runs `pg_dump.exe -Fc --no-owner --no-acl -f <backup_path>`, halting if `$LASTEXITCODE -ne 0`.
   - Verifies file existence and non-zero byte length (`Length -gt 0`), deletes any partial artifact on failure.
   - Computes SHA-256 checksum (`Get-FileHash -Algorithm SHA256`) and writes `<backup_path>.manifest.json` containing **only**: `environment_label`, `created_at_utc`, `database_name`, `postgresql_version`, `pg_dump_version`, `format`, `backup_filename`, `size_bytes`, `sha256`, `ssl_mode_used`, and `contains_secrets: false`.

### Backup Retention & Off-Machine Storage Policy
- **When to take mandatory backups:**
  1. Immediately before any Render PostgreSQL plan upgrade.
  2. Immediately before any migration involving schema or status data (`bookings.0004+`, `payments.0003+`).
  3. During Oregon → Singapore API cutover (drill backup before cutover + final freeze backup after write-freeze).
  4. Daily during active registration and twice daily across festival days (`2027-01-22` and `2027-01-23`).
- **Off-machine storage:** Immediately mirror the `.dump` + `.manifest.json` pair to a second physical location (e.g., BitLocker-encrypted external drive **or** password-protected 7-Zip AES-256 archive uploaded to the official Film Club Google Drive / institutional vault restricted to Super Admins only). Verify the `.manifest.json` SHA-256 after transfer.
- **Retention:** Retain all backups through festival settlement reconciliation + 30 days (minimum `2027-02-28`), then securely shred files containing participant PII per institution policy.

---

## 2. Isolated Local Restore Verification (`LOCAL ONLY`)

Never restore a backup onto Preview or Production directly to "test" it. Always verify backups against a freshly created **local PostgreSQL** database on `localhost`.

### Pre-check Queries on Source Database (`[LOCAL ONLY]`, Read-Only)
Before running a restore drill during a controlled window, obtain read-only baseline counts and aggregate payment sums from the source database (never write or modify source rows, and **never invent or guess expected row counts** — the restored database must match the source database **1:1** at backup timestamp):

```sql
-- Read-only baseline counts (run on source DB via Render Shell / read-only psql session)
SELECT 'events_event' AS tbl, COUNT(*) FROM events_event
UNION ALL SELECT 'bookings_booking', COUNT(*) FROM bookings_booking
UNION ALL SELECT 'bookings_bookingmember', COUNT(*) FROM bookings_bookingmember
UNION ALL SELECT 'payments_payment', COUNT(*) FROM payments_payment
UNION ALL SELECT 'payments_paymentorderattempt', COUNT(*) FROM payments_paymentorderattempt
UNION ALL SELECT 'payments_financialevent', COUNT(*) FROM payments_financialevent
UNION ALL SELECT 'payments_webhookevent', COUNT(*) FROM payments_webhookevent
UNION ALL SELECT 'tickets_ticket', COUNT(*) FROM tickets_ticket
UNION ALL SELECT 'notifications_emailoutbox', COUNT(*) FROM notifications_emailoutbox;

-- Read-only aggregate sums & status breakdowns
SELECT 'booking' AS entity, status, COUNT(*), COALESCE(SUM(amount_paise), 0) AS total_paise
FROM bookings_booking GROUP BY status
UNION ALL
SELECT 'payment', status, COUNT(*), COALESCE(SUM(amount_paise), 0)
FROM payments_payment GROUP BY status
ORDER BY entity, status;
```

### Automated Local Restore Script (`scripts/ops/verify_restore_local.ps1`)
`[LOCAL ONLY]`

```powershell
.\scripts\ops\verify_restore_local.ps1 `
    -BackupFile "$env:LOCALAPPDATA\filmfest-backups\filmfest_preview_20270110T120000Z_pid1234_abc123.dump"
```

What `verify_restore_local.ps1` verifies automatically:
1. **Safety lock:** Rejects any `-TargetHost` other than `localhost`/`127.0.0.1` and blocks reserved DB names (`rec_film_fest_2027`, `filmfest2027_prod`, `postgres`).
2. **SHA-256 verification:** Compares `Get-FileHash -Algorithm SHA256` against `<BackupFile>.manifest.json` and aborts on mismatch.
3. **Clean restore:** Creates `filmfest2027_restore_drill_<timestamp>`, runs `pg_restore --no-owner --no-acl --exit-on-error`, and verifies exit code `0`.
4. **Migration history check:** Queries `django_migrations` across `accounts`, `events`, `bookings`, `payments`, `tickets`, `notifications`, and `audit`.
5. **Required table existence check:** Verifies all 16 core tables (including `bookings_booking`, `payments_payment`, `payments_paymentorderattempt`, `payments_financialevent`, `payments_webhookevent`, `payments_reconciliationrun`, `payments_opsalertstate`, `tickets_ticket`, `tickets_checkinlog`, `notifications_emailoutbox`, `audit_auditlog`, `django_cache`).
6. **Exact row counts & aggregate financial sums:** Prints row counts and `GROUP BY status` counts + `SUM(amount_paise)` for operator 1:1 comparison with source.
7. **Referential & uniqueness invariants (all must return `0` anomalies):**
   - Orphan `bookings_booking` (missing `event` or `leader`), orphan `bookings_bookingmember`, orphan `payments_payment`, orphan `tickets_ticket`
   - Duplicate `CAPTURED` `payments_payment` rows per `booking`
   - Duplicate active bookings (`PENDING_PAYMENT`, `PAYMENT_UNCERTAIN`, `CONFIRMED`) per `(event, leader)`
   - Duplicate `tickets_ticket` rows per `booking`
   - PostgreSQL `pg_constraint` FK/PK/Unique constraint presence check.

### Restore Verification Sign-Off Checklist
- [ ] Manifest SHA-256 matches `.dump` file SHA-256.
- [ ] `pg_restore --exit-on-error` exited with code `0`.
- [ ] All 16 expected public tables exist.
- [ ] `django_migrations` shows latest expected migrations for all apps (`bookings`, `payments`, `events`, `tickets`, `notifications`, `accounts`, `audit`).
- [ ] Every source table row count matches the restored table row count **1:1**.
- [ ] Aggregate `amount_paise` totals and `status` counts match source **1:1** for `bookings_booking` and `payments_payment`.
- [ ] All 8 referential/uniqueness invariant checks returned `0` anomalies.
- [ ] Local test DB cleaned up when finished (`DROP DATABASE` or `-DropAfterVerify`).

---

## 3. Database Recovery Runbook

### Scenario A — Database Connection Failure
- **Symptoms:** `/api/health/` returns HTTP `503` / `error`, `ops_alert_check` emits `DATABASE_UNAVAILABLE`, Gunicorn logs show `OperationalError` / SSL error / host lookup failure.
- **Alert Deduplication & External Monitoring Delegation:** `ops_alert_check` deduplicates `DATABASE_UNAVAILABLE` notices per cooldown window using a host-local lock-guarded temp state file so scheduled retries do not cause email storms while the DB is unreachable. Because container restarts clear ephemeral temp storage and host-down outages stop cron delivery, pair this with external uptime monitoring (e.g., UptimeRobot / BetterStack) polling `GET /api/health/` (`HTTP 503` when DB is down).
- **Triage & Recovery:**
  1. `[MANUAL DASHBOARD ACTION]` Check Render Dashboard PostgreSQL status. **Verify plan expiry** (notably `rec-film-fest-2027-db` Free tier expires **`2027-01-15T11:12:52Z`**, 7 days before the festival).
  2. Verify `DATABASE_URL` and `DB_SSL_REQUIRE=true`: cross-region Render connections (e.g., Oregon API → Singapore DB) **must** use the External Database URL with TLS; same-region co-located services use the Internal Database URL.
  3. If Render Free PostgreSQL expired/suspended: check Render's grace recovery window immediately or restore the latest verified `.dump` into a newly provisioned paid Singapore PostgreSQL instance (`[REQUIRES APPROVAL]`) and update `DATABASE_URL`.

### Scenario B — Failed Deployment Migration (`buildCommand`)
- **Symptoms:** Render deploy fails at `python manage.py migrate --noinput`. Because migrations run in `buildCommand` *after* `collectstatic` and *before* container swap, the previous healthy container stays live while the broken build aborts.
- **Recovery:**
  1. Inspect deploy logs for the exact failing migration (constraint violation, lock timeout, or duplicate row pre-existing in DB). **Do not print `DATABASE_URL` or secrets.**
  2. Take a fresh `backup_postgres.ps1` backup before touching anything.
  3. Fix the migration conflict in a tested additive commit locally first; only after `[REQUIRES APPROVAL]` re-deploy.
  4. **Never blindly run `manage.py migrate <app> zero` or reverse irreversible data migrations** (see warning below).

### Irreversible Data Migration Warning (`bookings.0004` & `payments.0003`)
`[REQUIRES APPROVAL]`

Both [`bookings/migrations/0004_remove_booking_unique_active_booking_per_leader_event_and_more.py`](../backend/apps/bookings/migrations/0004_remove_booking_unique_active_booking_per_leader_event_and_more.py) and [`payments/migrations/0003_alter_payment_status_and_more.py`](../backend/apps/payments/migrations/0003_alter_payment_status_and_more.py) contain **irreversible `RunPython(..., reverse_code=migrations.RunPython.noop)` data transformations** that intentionally preserve all financial history without deletion:

- **`bookings.0004` (`migrate_legacy_booking_statuses`)**:
  - Rewrites `CANCELLED` and `DRAFT` bookings → `EXPIRED`.
  - Rewrites `REFUND_PENDING` and `REFUNDED` bookings → `MANUAL_REVIEW_REQUIRED`.
  - Recreates `unique_active_booking_per_leader_event` over `('PENDING_PAYMENT', 'PAYMENT_UNCERTAIN', 'CONFIRMED')`.
- **`payments.0003` (`migrate_legacy_payment_statuses`)**:
  - Rewrites `REFUND_PENDING` and `REFUNDED` payments → `MANUAL_REVIEW`.
  - Rewrites any older duplicate `CAPTURED` payment row for the same booking → `MANUAL_REVIEW` (recording explanation in `failure_reason`), then enforces `unique_captured_payment_per_booking`.

**Why blind reversal fails:** Running `python manage.py migrate bookings 0003` or `manage.py migrate payments 0002` invokes `RunPython.noop`, leaving `EXPIRED`, `PAYMENT_UNCERTAIN`, `MANUAL_REVIEW_REQUIRED`, and `MANUAL_REVIEW` values in the database. Older application code and `Status.choices` cannot map those statuses, and legacy distinctions (`CANCELLED` vs `EXPIRED`, `REFUNDED` vs `MANUAL_REVIEW`) are permanently folded.

**When restoring a verified backup is mandatory instead of reversing migrations:**
- Whenever a schema/data change touched `bookings.0004` or `payments.0003` and an application rollback to pre-Phase-4 code is required.
- Whenever partial migration corruption, unexpected constraint deletion, or mistaken manual SQL updates occurred.
- Additive-only migrations (`bookings.0005`, `payments.0004`–`0008`) *can* be left cleanly on the DB during forward-compatible code rollbacks **without** reversing `0004`/`0003`.

### Scenario C — Accidental Data Corruption (Wrong SQL Update / Accidental Event Deletion)
1. `[REQUIRES APPROVAL]` **Immediately freeze writes**: suspend the active API service or disable registrations via Super Admin so new payments/bookings stop landing on top of corrupted state.
2. Run a read-only reconciliation (`reconcile_payments`) if safe, and record current source table counts + Razorpay dashboard captured-payment timestamps since the last clean backup.
3. Restore the last verified backup to a **new clean database** (`createdb` + `pg_restore --exit-on-error`) — do not overwrite the broken DB before auditing what payments occurred *after* the backup timestamp!
4. Reconcile any genuine post-backup Razorpay captured payments into the restored database using official audit procedures before re-enabling traffic.

### Scenario D — Incomplete or Corrupt Backup
- **Rule:** If `backup_postgres.ps1` exits non-zero, size is `0`, `pg_restore --list <file>` errors, or SHA-256 fails verification in `verify_restore_local.ps1`, treat the backup as **unusable**.
- **Action:** Do **not** proceed with any upgrade, cutover, or migration. Re-run `backup_postgres.ps1` over a stable network connection and pass `verify_restore_local.ps1` locally first.

### Scenario E — Failed Restore (`pg_restore --exit-on-error`)
- **Action:** Never ignore non-zero exit codes or run partial `--clean` restores repeatedly on top of half-populated tables. Drop the failed target database, inspect whether client `pg_restore` version matches or exceeds the PostgreSQL server major version (PostgreSQL 18 tools are verified locally), fix version mismatch, and restore into a brand-new empty database.

### Scenario F — Database Upgrade Interruption
- **Action:** If a Render PostgreSQL plan upgrade stalls or fails mid-flight, do **not** run manual migrations or force-restart writers. Wait for Render platform status resolution, check `current_database()` read-only connectivity, verify counts/financial totals against the pre-upgrade backup manifest, and if Render reports unrecoverable storage failure, provision a fresh paid Singapore PostgreSQL instance and restore the pre-upgrade verified `.dump`.

---

## 4. Oregon API → Singapore API Infrastructure Migration Runbook

Currently, `rec-film-fest-2027-api` (Preview API) runs in **Oregon** while `rec-film-fest-2027-db` runs in **Singapore** (creating ~200ms cross-region RTT per SQL query). Co-locating the API in **Singapore** eliminates cross-region latency and permits internal private networking (`DATABASE_URL` Internal URL).

> **CRITICAL SINGLE-WRITER RULE:** Never allow an Oregon API service and a Singapore API service to write simultaneously to the same PostgreSQL database (`pg_try_advisory_lock`, `DatabaseCache`, `Booking`, `Payment`, and `EmailOutbox` assume all writers target one active service topology without split-brain webhooks or conflicting deployments).

Execute the **16 steps** below separately for **`PREVIEW`** first, and only later (with explicit approval) for **`PRODUCTION`**:

1. **Pre-migration checks** `[LOCAL ONLY]`
   - Confirm local Git branch (`desktop-prologue-preview` for Preview; approved production branch for Production) has clean test runs (`manage.py check`, `makemigrations --check --dry-run`, full PostgreSQL pytest suite).
   - Check Render Dashboard database plan and expiry date (`[MANUAL DASHBOARD ACTION]`).
   - Check current `proxy_diagnostics` on `GET /api/admin/ops/health/` (Super Admin) to verify exact `X-Forwarded-For` hop count (`DRF_NUM_PROXIES`).

2. **Database upgrade verification** `[MANUAL DASHBOARD ACTION]` `[REQUIRES APPROVAL]`
   - **Must complete before `2027-01-15` for Preview DB (`rec-film-fest-2027-db`), and on Production DB before launch.**
   - Take a verified pre-upgrade backup (`Step 3`) *before* clicking Upgrade in Render Dashboard.
   - Verify in Render Dashboard whether upgrading plan in-place preserves the existing database name, internal hostname, Internal Database URL, External Database URL, and automated backup retention schedule *(verify directly in Render Dashboard — do not assume URLs stay unchanged without inspecting Connect tab after upgrade!)*.

3. **Pre-cutover backup and local restore drill** `[LOCAL ONLY]`
   - Execute `.\scripts\ops\backup_postgres.ps1 -EnvironmentLabel <preview|production>`
   - Execute `.\scripts\ops\verify_restore_local.ps1 -BackupFile <path>` and sign off the Section 2 checklist.

4. **Singapore API service creation** `[MANUAL DASHBOARD ACTION]` `[REQUIRES APPROVAL]`
   - Create a **new** Render Web Service in region **Singapore (Southeast Asia)** (e.g. `rec-film-fest-2027-api-sg` for Preview; separate dedicated name for Production).
   - Configure `rootDir: backend`, Python `3.12.8`, build command `pip install -r requirements/production.txt && python manage.py collectstatic --noinput && python manage.py migrate --noinput`, start command `gunicorn config.wsgi:application --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 60`, `healthCheckPath: /api/health/`.
   - **Important:** Temporarily omit/disable automatic scheduler triggers and do **not** point frontend or Razorpay webhooks here yet.

5. **Environment variable configuration** `[MANUAL DASHBOARD ACTION]` `[REQUIRES APPROVAL]`
   - Copy and verify all required secrets/settings on the new Singapore API service:
     - `DJANGO_SETTINGS_MODULE=config.settings.production`
     - `SECRET_KEY` (must stay **identical** to existing API if preserving active user sessions and QR HMAC `SECRET_KEY` token signatures! Wait — **preserving `SECRET_KEY` is mandatory** so previously issued participant QR codes validate cleanly via `build_qr_payload`!)
     - `DATABASE_URL` (**Internal Database URL** when both API and DB are in Singapore; set `DB_SSL_REQUIRE` according to Render's internal network requirement — Render Postgres typically accepts SSL or internal TLS; keep `DB_SSL_REQUIRE=true` if supported by internal URL, else verify with `/api/health/` during Step 6).
     - `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`, `FRONTEND_URL`
     - `CROSS_SITE_COOKIES=true`, `APP_DISPLAY_NAME`
     - `RAZORPAY_TEST_MODE_ONLY` (`"true"` in Preview; `"false"` in Production only on live cutover approval)
     - `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`
     - `EMAIL_PROVIDER`, `EMAIL_PROVIDER_API_KEY`, `DEFAULT_FROM_EMAIL`, `EMAIL_ALLOWED_RECIPIENTS`
     - `INTERNAL_CRON_SECRET`, `OPS_ALERT_EMAILS`, `OPS_ALERT_COOLDOWN_MINUTES` (`30`)
     - `DRF_NUM_PROXIES` (verified from proxy diagnostic), `CLOUDINARY_URL`

6. **Isolated smoke testing on Singapore URL (read-only)** `[PREVIEW / PRODUCTION]` `[MANUAL DASHBOARD ACTION]`
   - Confirm `GET https://<singapore-api>.onrender.com/api/health/` returns HTTP `200` with PostgreSQL connected.
   - Confirm `GET https://<singapore-api>.onrender.com/api/events/` returns published events and Cloudinary media URLs load.
   - Keep external public traffic on Oregon until Step 7–12 complete.

7. **Registration write-freeze (Single-Writer Lockout)** `[REQUIRES APPROVAL]`
   - Pause incoming cron jobs targeting Oregon (`/api/internal/payments/reconcile/`, `/api/internal/outbox/flush/`, `/api/internal/ops/alert-check/`).
   - Enable write-freeze (or temporarily put Oregon API into maintenance / close event registrations + scale/suspend Oregon web service after reconciliation finishes) so no new bookings/orders originate from Oregon.

8. **Payment reconciliation before cutover** `[PREVIEW / PRODUCTION]`
   - Run `POST /api/internal/payments/reconcile/` (or `reconcile_payments`) until pending/uncertain in-flight orders settle and run `POST /api/internal/outbox/flush/` so pending emails drain cleanly.

9. **Final pre-cutover backup** `[LOCAL ONLY]`
   - With Oregon writers frozen/suspended, run `.\scripts\ops\backup_postgres.ps1 -EnvironmentLabel <preview|production>` and verify SHA-256 + file size. This becomes your instant rollback snapshot.

10. **Migration execution & schema parity check** `[MANUAL DASHBOARD ACTION]`
    - Trigger/verify `python manage.py migrate --noinput` on the Singapore API service succeeds cleanly against the upgraded Singapore DB (`No migrations to apply` or expected additive forward migrations only).

11. **Singapore API health & ops diagnostics check** `[PREVIEW / PRODUCTION]`
    - Verify `/api/health/` returns `200`.
    - Sign in as Super Admin on the Singapore API and inspect `GET /api/admin/ops/health/` (`db_ok`, `cache_ok`, `ops_alert_emails_configured`, `proxy_diagnostics`) and `GET /api/admin/payments/health/`.

12. **Frontend API URL update** `[MANUAL DASHBOARD ACTION]` `[REQUIRES APPROVAL]`
    - **Preview:** Update `VITE_API_BASE_URL` on `rec-film-fest-2027` static site to `https://<singapore-preview-api>.onrender.com` and trigger a manual rebuild.
    - **Production:** Independently update `VITE_API_BASE_URL` on `frames-27-film-club-rec` to the dedicated `https://<singapore-production-api>.onrender.com` and trigger a manual rebuild.
    - Confirm `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`, and `FRONTEND_URL` match the exact static site HTTPS origin.

13. **Razorpay webhook URL update** `[MANUAL DASHBOARD ACTION]` `[REQUIRES APPROVAL]`
    - In Razorpay Dashboard (**Test Mode** for Preview; **Live Mode** for Production), update the webhook endpoint URL to `https://<singapore-api>.onrender.com/api/webhooks/razorpay/`.
    - Ensure `RAZORPAY_WEBHOOK_SECRET` matches the active webhook's secret exactly.

14. **Scheduler activation** `[MANUAL DASHBOARD ACTION]` `[REQUIRES APPROVAL]`
    - Point external cron jobs (`X-Cron-Secret: <INTERNAL_CRON_SECRET>`) strictly at the **new Singapore API**:
      - `POST /api/internal/payments/reconcile/`
      - `POST /api/internal/outbox/flush/`
      - `POST /api/internal/ops/alert-check/`
    - Confirm all old cron targets against Oregon are **deleted/disabled**.

15. **Post-cutover verification** `[PREVIEW / PRODUCTION]`
    - On Preview (or Production staging window with `RAZORPAY_TEST_MODE_ONLY=true`), complete a full booking → payment → webhook → QR ticket → email → scanner admission test.
    - Verify `ops_alert_check` reports healthy (`no_new_alerts`) and `AdminOpsHealthView` shows `proxy_diagnostics` matching `DRF_NUM_PROXIES`.
    - Leave Oregon API **suspended** (never running concurrently as a second writer!) during the rollback observation window before eventually deleting it.

16. **Rollback decision criteria & procedure** `[REQUIRES APPROVAL]`
    - **Trigger rollback immediately if:**
      - `/api/health/` fails or DB connectivity/SSL breaks after cutover.
      - Payment signature verification, webhook delivery, or QR ticket verification (`SECRET_KEY` mismatch!) fails.
      - Sustained HTTP `5xx` errors or broken CORS/CSRF cookies prevent participant sign-in or checkout.
    - **Rollback sequence (preserve single-writer rule):**
      1. Suspend Singapore API service (`[MANUAL DASHBOARD ACTION]`) and pause Singapore cron jobs.
      2. Only if Singapore migrations made schema incompatible with Oregon code: restore the **Step 9 final backup** into a clean DB before re-starting Oregon (note `bookings.0004` / `payments.0003` warning in Section 3!).
      3. Revert Razorpay webhook URL and frontend `VITE_API_BASE_URL` back to Oregon, resume Oregon API, and run `reconcile_payments` immediately to pick up any payments completed during the window.

---

## 5. Financial Data Integrity Guarantees

These invariants are enforced in PostgreSQL & Django backend code and must be preserved across any restore or cutover:

| Guarantee | Authoritative Enforcement Mechanism |
| --- | --- |
| **No lost captured payments** | `Payment` confirmation updates inside `transaction.atomic()`, supplemented by Razorpay webhooks (`/api/webhooks/razorpay/`) and scheduled `reconcile_payments` (`fetch_order_payments` / `fetch_orders_by_receipt`). |
| **No duplicate captured payments** | PostgreSQL partial unique constraint `unique_captured_payment_per_booking` (`Payment.status == 'CAPTURED'`) + `PaymentOrderAttempt` unique `idempotency_key` & receipt-based lookup preventing blind second order creation. |
| **No duplicate tickets** | `Ticket.booking` is a `OneToOneField` backed by PostgreSQL unique key + savepoint recovery (`IntegrityError`) inside confirmation. |
| **No missing booking records** | `Booking` uses `on_delete=models.PROTECT` from `Event` and `User`; historical statuses (`EXPIRED`, `MANUAL_REVIEW_REQUIRED`) remain preserved rather than deleted. |
| **No orphaned payment records** | `Payment.booking` uses `on_delete=models.PROTECT` (PostgreSQL FK constraint prevents deleting bookings with payment history). |
| **No lost financial events** | Gateway disputes, refunds, and late anomalies write immutable `FinancialEvent` rows without downgrading confirmed bookings unless reviewed. |
| **No lost webhook event records** | `WebhookEvent` persists raw payload & `event_id` (unique) atomically before/around handling, tracking `processed` & `processing_error`. |
| **No duplicate email delivery across overlapping workers** | `EmailOutbox` uses atomic lease claiming (`locked_until`, `locked_by`), `unique_active_outbox_dedupe_key`, `pg_try_advisory_lock` in `flush_email_outbox`, and `5s` network timeouts outside locks. |

**Mandatory Lock Ordering & Topology Invariants:**
- Every capacity-mutating, order-confirming, or reconciliation flow must acquire row locks strictly in **`Event → Booking → Payment`** order to eliminate deadlocks.
- Shared DRF rate limiting relies on PostgreSQL `DatabaseCache` (`django_cache`); deploying a single primary API web service topology (no active dual-region writers) guarantees advisory locks (`reconcile_payments`, `flush_email_outbox`, `ops_alert_check`) coordinate cleanly across Gunicorn workers.

---

## 6. Razorpay Production Operational Checklist (`PRODUCTION` `[MANUAL DASHBOARD ACTION]` `[REQUIRES APPROVAL]`)

Complete every item in Razorpay Dashboard **before** switching `RAZORPAY_TEST_MODE_ONLY=false` and accepting live participant payments:

- [ ] **Auto-Capture Enabled:** Verify Razorpay Dashboard **Settings → Auto-Capture** is enabled so successful customer authorizations settle automatically into `captured` state rather than remaining indefinitely `authorized`.
- [ ] **Exact Capture & Auto-Void Window Verified:** Check your actual Razorpay Merchant Dashboard / onboarding agreement for the exact `authorized → refunded/voided` window across **UPI, Cards, and NetBanking**. *(Do **not** assume a universal "72-hour" timeout applies equally to every payment method or account configuration.)*
- [ ] **Credentials Separation:** Confirm Preview uses `rzp_test_*` keys with `RAZORPAY_TEST_MODE_ONLY=true`; confirm Production uses verified `rzp_live_*` keys (`RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`) **only** when authorized for launch, with `RAZORPAY_TEST_MODE_ONLY=false`. Never share keys between Preview and Production.
- [ ] **Webhook Secret & URL:** Configure `https://<production-api>.onrender.com/api/webhooks/razorpay/` in Razorpay Live Mode Webhooks and copy the exact signing secret into `RAZORPAY_WEBHOOK_SECRET`. Verify constant-time HMAC signature checks pass.
- [ ] **Required Webhook Event Subscriptions:**
  - `payment.captured` (authoritative confirmation trigger)
  - `order.paid` (order-level confirmation sync)
  - `payment.failed` (failed payment attempt audit & safe pre-order release logic)
  - Recommended gateway audit visibility events (recorded into `FinancialEvent` for admin review — **without** enabling app-side cancellations or refunds): `refund.created`, `refund.processed`, `payment.dispute.created`.
- [ ] **KYC & Payment-Method Activation:** Confirm merchant KYC is fully approved and **UPI**, **Cards**, and **NetBanking** are enabled in Live Mode with no test/cap limits blocking ₹500+ student team fees.
- [ ] **Test Mode Recovery Verification Completed First:** Verify browser-closed mid-UPI, `POST /api/bookings/<id>/sync-payment/`, duplicate webhook delivery, and stale-reservation protection work cleanly in Preview/Test Mode before Production go-live.
- [ ] **Gateway-Side Refund / Dispute Visibility & Zero App Refund Policy:** Confirm admins inspect any gateway-initiated refunds/chargebacks strictly read-only in **Admin Operations → Financial Events** (`GET /api/admin/payments/financial-events/`). Confirm zero participant/admin/coordinator cancellation or refund controls exist anywhere in the application per college policy.

---

## 7. Assumptions Requiring Render Verification Before Execution

Operators must verify these platform behaviours directly inside the **Render Dashboard** during Steps 2 and 5 (never assume without checking):
1. Whether upgrading `rec-film-fest-2027-db` (Free → paid Basic/Starter PostgreSQL in Singapore) preserves the exact **Internal Database URL**, **External Database URL**, hostname, database name, and credentials in-place.
2. What **automated daily backup schedule & retention window** the selected paid PostgreSQL tier includes on Render (never rely solely on platform backups when preparing for festival weekend — keep off-machine `.dump` copies per Section 1).
3. Whether Render's Singapore **Internal Database URL** works with `DB_SSL_REQUIRE=true` or requires `DB_SSL_REQUIRE=false` over private network — verify immediately during Step 6 isolated `/api/health/` smoke test.
4. Whether external cron service IP / Cloudflare proxy headers alter `DRF_NUM_PROXIES` on the new Singapore Web Service URL — verify via `GET /api/admin/ops/health/` (`proxy_diagnostics`) during Step 11.

---

## 8. External Scheduled Cron Jobs (Authoritative Topology — Not IaC)

`[PREVIEW]` — Active Singapore Preview API: `https://rec-film-fest-2027-api-sg.onrender.com` (legacy Oregon service `rec-film-fest-2027-api` is **suspended** and must NOT be reactivated).

> **IaC vs External Scheduler Distinction:** These three jobs are managed directly inside the external scheduler (**cron-job.org**) — they are intentionally **not** duplicated as Render Cron services in [`render.preview.yaml`](../render.preview.yaml). Never create duplicate cron jobs targeting the same database.

| External Job Name | Method & Endpoint | Auth Header | Internal Batch / Deadline | Expected Cadence | Responsibility |
| --- | --- | --- | --- | --- | --- |
| **`FF27 SG Reconcile`** | `POST /api/internal/payments/reconcile/` | `X-Cron-Secret: <INTERNAL_CRON_SECRET>` | `older_than_minutes=0`, `max_bookings=20`, `deadline_seconds=18.0` (advisory lock `2027012202`) | Every `≤ 15 min` during active registration (triggers `RECONCILIATION_STALE` if >15m) | Recovers ambiguous orders, checks open Razorpay orders outside DB locks, confirms captures, flags mismatches/conflicts to `MANUAL_REVIEW_REQUIRED` |
| **`FF27 SG Outbox Flush`** | `POST /api/internal/outbox/flush/` | `X-Cron-Secret: <INTERNAL_CRON_SECRET>` | `max_items=10`, `deadline_seconds=18.0` (advisory lock `2027012201`) | Frequent (e.g., every 1–5 min) | Claims pending/retry-due/expired-lease `EmailOutbox` rows (60s lease) and sends via Brevo/Resend/Console |
| **`FF27 SG Ops Alerts`** | `POST /api/internal/ops/alert-check/` | `X-Cron-Secret: <INTERNAL_CRON_SECRET>` | `cooldown=OPS_ALERT_COOLDOWN_MINUTES` (default `30m`, advisory lock `2027012203`) | Periodic (e.g., every 5–15 min) | Evaluates `build_payment_ops_telemetry()` and sends PII-free alerts directly to `OPS_ALERT_EMAILS` (bypassing `EMAIL_ALLOWED_RECIPIENTS` allowlist so participant preview safeguards cannot silence admin alerts) |

**External Uptime Monitor:** UptimeRobot polls `GET /api/health/` (every 5 min) to keep the Singapore Preview API awake and alert independently on database or host outages.
