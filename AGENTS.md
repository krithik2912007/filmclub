# AGENTS.md — FILM FEST 2027 Website Engineering Instructions

## 0. Mission and working rules

You are developing the official Film Club REC website for **FILM FEST 2027**, scheduled for **22–23 January 2027** at Rajalakshmi Engineering College, Thandalam.

The supplied repository is the visual/design foundation. Your job is to turn it into a complete, secure, production-ready event registration and entry platform while preserving its distinctive visual identity.

### Non-negotiable working rules

1. **Inspect before changing.** Read the existing source, dependencies, build configuration and all relevant components before implementing.
2. **Preserve the design.** Do not replace the editorial cinema-gallery concept, typography, palette, Blu-ray disc carousel, transitions, event dossier, schedule overlay, ticket-stub styling or responsive composition without a clear technical reason.
3. **Do not fake functionality.** Remove mock/local-only registration success, locally generated pass IDs presented as real tickets, and any client-side payment-success assumptions.
4. **Backend is authoritative.** Prices, capacity, registration eligibility, payment status, ticket validity and check-in state must be determined server-side.
5. **Dynamic organizer-managed catalogue.** Events are **not** static hardcoded records. Admins create, edit, upload Blu-ray disc images for, configure (individual/team mode, seat count, fee, rules, judging criteria, schedule), and publish events dynamically from the dashboard.
6. **Implement incrementally.** Keep the app buildable after each phase. Do not perform a wholesale rewrite.
7. **Do not invent unresolved event details.** If the proposal does not specify a value (such as a team's allowed size, capacity, eligibility, or event-specific submission rules), make it configurable and mark it pending organizer confirmation. Never silently assume.
8. **Security over convenience.** Never expose secrets, trust browser payment callbacks, or put privileged database credentials in frontend code.
9. **Tests are required.** Add tests for payment, capacity, booking, ticket and check-in edge cases before declaring those features complete.
10. Keep this file and `DECISIONS.md` updated when a material architecture decision changes.

---

## 1. Repository & Architecture Baseline

- **Frontend**: React 19, TypeScript 5.7, Vite 6, Tailwind CSS 4 (`@tailwindcss/vite`), Framer Motion 12, Lucide React.
- **Backend**: Django + Django REST Framework modular monolith (`backend/`), PostgreSQL as single source of truth, Gunicorn for production.
- **Confirmed Registration Model**:
  - **Team events**: Team leader creates one booking, enters member details, pays one event-specific team fee, and receives **one opaque QR ticket** admitting the whole team atomically.
  - **Individual events** (e.g. Maaruvedam): One participant creates one booking, pays the individual fee, and receives one QR ticket.
- **Local Development**: Always run and test against a local PostgreSQL instance (`DATABASE_URL` in `.env`) before Render deployment.

---

## 2. Dynamic Admin-Managed Event Catalogue

Admins can create and manage all events from the Admin Dashboard (plus Django Admin), configuring per event:
- Identity: `official_name`, `short_name`, `slug`, `code`, `category`, `edition`, `format_label`, `tagline`, `description`
- Blu-ray Disc Visuals: uploaded `disc_image` (`ImageField`) + optional fallback `disc_motif` / custom palette colors & title font
- Registration Rules: `registration_mode` (`INDIVIDUAL` | `TEAM`), `fee_paise` (integer paise), `capacity` (nullable seat count), `min_team_size` / `max_team_size` (nullable), `allow_cross_college`, `requires_submission_link`, `submission_link_label`
- Schedule & Publishing: `day`, `start_at`, `end_at`, `time_slot_label`, `venue`, `is_schedule_published`, `is_published`, `is_registration_open`, `registration_opens_at`, `registration_closes_at`, `display_order`
- Content: `coordinators`, `rules` (JSON array), `eligibility`, `judging_criteria` (JSON array), `pull_quotes` (JSON array)

Optional convenience seed command (`python manage.py seed_official_events`) may populate the 11 proposal events into PostgreSQL for dev/demo, without ever making the frontend or backend depend on static records.

---

## 3. Implementation Phases

- **Phase 0 — Audit and stabilization**: Verify `npm ci && npm run build`, audit components, establish `.env.example`, `DECISIONS.md`, and local PostgreSQL connection.
- **Phase 1 — Canonical dynamic event data, API & Admin Event Studio**: Django monolith (`accounts`, `events`, `audit`, `common`), PostgreSQL migrations, public events/schedule API, admin CRUD + disc image upload API, typed React API client, dynamic Blu-ray disc image rendering, and Admin Event Studio UI.
- **Phase 2 — Authentication & booking**: Email OTP auth, individual/team booking & member validation, user dashboard.
- **Phase 3 — Payment & concurrency**: Razorpay orders, signature/webhook verification, capacity row locks (`SELECT ... FOR UPDATE`), reconciliation, tests.
- **Phase 4 — Ticket & check-in**: One opaque QR per booking, real `TicketStub`, mobile volunteer scanner with atomic check-in.
- **Phase 5 — Notifications & full admin**: Transactional email outbox, roles (`Super Admin`, `Finance Admin`, `Event Coordinator`, `Volunteer`, `Technical Admin`), exports & refunds.
- **Phase 6 — Hardening & Render deployment**: Load tests, security checklist, Render web/static/PostgreSQL setup.
