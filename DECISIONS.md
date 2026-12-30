# DECISIONS.md — FILM FEST 2027 Organizer & Architecture Decisions

## Confirmed Product & Architecture Decisions

- **Dynamic Admin-Managed Event Catalogue (2026-12-15)**: Events are **not** hardcoded statically. Admins create, edit, order, publish/unpublish, and manage every event dynamically from the Admin Dashboard—including **disc artwork/image upload**, **registration mode** (`INDIVIDUAL` vs `TEAM`), **fee (`₹`)**, **number of seats (`capacity`, nullable)**, **team min/max sizes**, **rules**, **judging criteria**, and **schedule details**.
- **Optional Seed Fixtures**: `seed_official_events` exists strictly as an optional developer/organizer convenience command to populate the 11 proposal events into PostgreSQL; the frontend renders solely from the backend database.
- **Confirmed Registration Model**:
  - Team events: team leader creates one booking, enters member details, pays one team fee, and receives **one opaque QR ticket** admitting the whole team.
  - Individual events (e.g., Maaruvedam): individual booking, individual fee, one QR ticket.
- **Backend Authority & Local PostgreSQL**: Prices, seat availability, payment status, ticket tokens, and check-in state are strictly backend-authoritative using PostgreSQL (local PostgreSQL for all dev/tests before Render).
- **Render Split-Origin Auth & Media Support (2026-12-15)**: Production settings enforce HTTPS/HSTS/WhiteNoise, support `SameSite=None; Secure` cross-origin session/CSRF cookies paired with `/api/auth/csrf/` token delivery for static-frontend + Django-API Render deployments, and support persistent-disk `MEDIA_ROOT` serving when `SERVE_MEDIA=true`.
- **External Webhook Connectivity Temporarily Deferred (2026-12-15)**: The local Django webhook endpoint (`/api/webhooks/razorpay/`) and its unit/concurrency test coverage are complete, while external tunnel/Razorpay Dashboard webhook connectivity (`ngrok` & `RAZORPAY_WEBHOOK_SECRET` provisioning) is temporarily paused pending a local Windows Defender investigation.
- **Consolidated Platform Governance, Content Builder & Auth Hardening (2026-12-16)**:
  - **Common Auth & Role Routing**: Public header exposes a single `Sign In` trigger; post-login UI views redirect from authoritative backend role claims (`PARTICIPANT`, `VOLUNTEER`, `EVENT_COORDINATOR`, `FINANCE_ADMIN`, `TECH_ADMIN`, `SUPER_ADMIN`).
  - **Structured Dossier Content (`content_sections`)**: Events store validated JSON content sections (`overview`, `format`, `rounds`, `rules`, `criteria`, `submission`, `eligibility`, `prizes`, `additional`) alongside backward-compatible legacy fields.
  - **Coordinator Assignment Scoping**: `Event.assigned_coordinators` links events to active `EVENT_COORDINATOR` users; coordinators view/edit only their assigned events and bookings while Super/Tech Admins manage global CRUD and coordinator assignments.
  - **Password Policy & Single-Use Recovery**: Both registration and password reset enforce backend+frontend password complexity rules; `PasswordResetToken` stores SHA-256 hashed 15-minute single-use recovery tokens dispatched via Brevo and invalidates prior active sessions upon completion.
  - **Structured Booking Validation**: `BookingMember.year_of_study` validates `I Year`–`IV Year` choices server-side, Screening/submission events validate YouTube/Google Drive URLs, and all destructive or consequential UI actions use custom `ConfirmDialog` modals without native browser popups.
- **Phase 3 Operational Reliability, Throttling & Observability (2026-12-16)**:
  - **Shared Rate Limiting Without Redis**: Uses PostgreSQL `DatabaseCache` (`createcachetable` via repeatable migration `events.0004_create_cache_table`) across Gunicorn workers, keeping booking capacity, payment, cancellation, `CheckInStatsView`, and public catalogue responses uncached on server (`Cache-Control: private, max-age=15, stale-while-revalidate=30` for public catalogue/schedule; `no-store` for sensitive routes).
  - **Endpoint-Specific Throttle Cache Failure Policy**: Unauthenticated brute-force and outbound email-spend scopes (`login`, `otp_send` including `SignupView` & `OTPSendView`, `otp_verify`, `password_reset`, `password_reset_confirm`) fail closed (`HTTP 503`) if `DatabaseCache` fails; authenticated lock-protected scopes (`booking_create`, `payment_action`, `checkin_scan`, `admin_write`) fall back to conservative per-worker `LocMemCache` (not globally shared across workers).
  - **Trusted Proxy Verification (`DRF_NUM_PROXIES`)**: `DRF_NUM_PROXIES` is env-configured rather than guessed; verify exact Cloudflare + Render Load Balancer hop count via `X-Forwarded-For` vs `True-Client-IP`/`CF-Connecting-IP` before locking in production.
  - **Outbox Concurrency & Deadlines**: `flush_email_outbox` enforces a `5s` provider HTTP timeout, PostgreSQL session advisory lock (`pg_try_advisory_lock`) released unconditionally in `finally` on the same DB connection, and pre-claim `deadline_seconds` cutoff.
  - **Urgent Hosting Risk (`rec-film-fest-2027-db`)**: Verified on Render Dashboard (`2026-12-16`) that the free database was created `2026-12-16T11:12:52Z` and **expires `2027-01-15T11:12:52Z`**, 7 days before the festival (`22–23 Jan 2027`), and runs in Singapore while the preview API runs in Oregon. Requires explicit owner decision before launch.
- **Render Free Deployment & Startup Separation (2026-12-29)**:
  - **Build-Time Migration vs Pre-Deploy**: Render `preDeployCommand` is unavailable on Free web services. To avoid repeated Python cold-boot delays and cross-region DB round-trips on idle wake-ups, `render.preview.yaml` executes `python manage.py migrate --noinput` once per deploy inside `buildCommand` (strictly *after* `collectstatic`) using `DATABASE_URL` injected into the Render build environment, while `startCommand` runs `gunicorn` exclusively.
  - **Cross-Region Connection Requirement**: While `rec-film-fest-2027-api` (Oregon) and `rec-film-fest-2027-db` (Singapore) remain in separate regions, `DATABASE_URL` must use the External Database URL with TLS enabled (`DB_SSL_REQUIRE=true`); never print credentials or URLs in logs.
  - **Additive Migration Discipline**: Because `buildCommand` updates the database before the previous container swaps out (with no automatic destructive DB rollback), schema changes must remain backward-compatible/additive across active traffic.
  - **Manual Seeding**: `python manage.py seed_official_events` is removed from automatic container startup/builds so wake-ups stay fast and organizer deletions/slug changes are never silently recreated; run manually only for initial empty-database setup or intentional fixture additions.

---

## Organizer Decisions Still Required (Section 13)

Until confirmed by organizers, the system keeps these fields configurable per event via Admin and marks unresolved schedule rows unpublished:

- [ ] **1. Event naming discrepancy**: Confirm final official event titles and whether `Cine Quiz` in the proposal schedule is a typo for `Cine Quest`.
- [ ] **2. Unscheduled events**: Confirm Day, start/end time, and venue for **Cine Props** and **Cine Quest**.
- [ ] **3. Cine Auction start time**: Confirm whether Day 1 start is `12:00 PM` (noon) rather than `12:00 AM` shown in proposal text.
- [ ] **4. Team sizes**: Confirm `min_team_size` and `max_team_size` for each team event (configurable per event by admin).
- [ ] **5. Cross-college eligibility**: Confirm whether cross-college teams are permitted for all events or only specified events.
- [ ] **6. Participant fields & ID proof**: Confirm required member fields and whether college ID verification is mandatory at check-in.
- [ ] **7. Hard capacity limits**: Confirm whether proposal registration targets (e.g., Screening 30, 60 Second Cinema 50, etc.) are hard seat caps or planning estimates.
- [ ] **8. Registration windows**: Confirm `registration_opens_at` and `registration_closes_at` timestamps.
- [x] **9. Cancellation & refund policy**: College management prohibits all event/booking cancellations and refunds. All cancellation and refund endpoints, UI controls, and gateway refund calls have been removed.
- [ ] **10. Team check-in policy**: Confirm whether team members must enter together on the single team QR (recommended) or staggered entry is needed.
- [ ] **11. Communications**: Confirm official sender email/domain (SPF/DKIM/DMARC) and festival support contact.
- [ ] **12. Razorpay settlement & owner**: Confirm Razorpay merchant account settlement details.
- [x] **13. Multi-event / multi-team participation**: Duplicate participant email within multiple active/confirmed bookings of the same event is blocked server-side; participating across different events remains allowed.
- [x] **14. Post-payment roster edits**: Roster/team/submission edits (`PATCH /api/bookings/<id>/`) are allowed only while the booking is in active `PENDING_PAYMENT` and locked once payment is captured or uncertain.

## Payment Safety & Migration Rollback Notes (2026-12-29)

- **Razorpay Orders Permanently Payable Trade-Off (Standard `/v1/orders`)**: Razorpay Standard Orders API does not expose an order cancellation or server-side `expire_by` termination endpoint once an `order_id` is created (`window.Razorpay` `timeout` controls only the browser modal UI). Accordingly:
  - **Pre-order holds** (no `Payment` and no `IN_PROGRESS`/`AMBIGUOUS` `PaymentOrderAttempt`) expire automatically to `EXPIRED` at 450s (`7m 30s`) and release capacity cleanly.
  - **Order-bearing or ambiguous holds** never release capacity to a second team at 450s while an existing Razorpay `order_id` could still be paid upstream; past-deadline order-bearing bookings transition to `PAYMENT_UNCERTAIN` and remain capacity-occupied unless `fetch_orders_by_receipt` confirms zero orders exist upstream.
- **Migration Rollback Strategy (`bookings.0004` & `payments.0003`)**:
  - Data migrations `migrate_legacy_booking_statuses` (`bookings.0004`) and `migrate_legacy_payment_statuses` (`payments.0003`) intentionally preserve all historical rows and `AuditLog` entries without deletion, using `reverse_code=migrations.RunPython.noop`.
  - **Schema rollback (`migrate bookings 0003`, `migrate payments 0002`) is NOT data-reversible**: `RunPython.noop` leaves rewritten values (`EXPIRED`, `MANUAL_REVIEW_REQUIRED`, `MANUAL_REVIEW`, `PAYMENT_UNCERTAIN`) in PostgreSQL, which are incompatible with pre-0004/pre-0003 Django `Status.choices` and code. Supported rollback strategy is restoring a pre-migration PostgreSQL backup/snapshot taken immediately before applying `bookings.0004` / `payments.0003` (additive columns in `bookings.0005` / `payments.0004` can be rolled back cleanly while staying on 0004/0003+).
- **Phase D2.2 Backup, Restore & Single-Writer Singapore Cutover Runbook (2026-12-30)**:
  - Authoritative operator procedures live in [`docs/OPERATIONS_RUNBOOK.md`](docs/OPERATIONS_RUNBOOK.md) with standalone Windows PowerShell helpers [`scripts/ops/backup_postgres.ps1`](scripts/ops/backup_postgres.ps1) and [`scripts/ops/verify_restore_local.ps1`](scripts/ops/verify_restore_local.ps1).
  - Preview (`rec-film-fest-2027*`) and Production (`frames-27-film-club-rec*`) infrastructure upgrades and Oregon-to-Singapore API cutovers are strictly isolated and require single-writer write-freeze + verified `pg_dump -Fc` backup before switching frontend/webhook traffic.
