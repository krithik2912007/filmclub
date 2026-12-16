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
- [ ] **9. Cancellation & refund policy**: Confirm published refund rules and organizer refund authority.
- [ ] **10. Team check-in policy**: Confirm whether team members must enter together on the single team QR (recommended) or staggered entry is needed.
- [ ] **11. Communications**: Confirm official sender email/domain (SPF/DKIM/DMARC) and festival support contact.
- [ ] **12. Razorpay settlement & owner**: Confirm Razorpay merchant account and refund operator.
- [ ] **13. Multi-event / multi-team participation**: Confirm whether one participant may join multiple events or teams.
- [ ] **14. Post-payment roster edits**: Confirm whether team members can be edited after payment and under what cutoff.
