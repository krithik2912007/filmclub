import test from 'node:test';
import assert from 'node:assert/strict';

import {
  buildSearchStringFromRoute,
  DEFAULT_ADMIN_ROUTE,
  formatLastCleanReconcile,
  getAlertDestination,
  getAlertRefDestination,
  getDefaultAdminTab,
  getOverviewEndpointPlan,
  getPrimaryNavItems,
  getProtectedRouteAccessMessage,
  isAdminTabAllowed,
  isProtectedView,
  mergeOverviewHealthData,
  parseAppRouteFromSearch,
  resolvePostLoginDestination,
} from '../src/features/admin/adminNavigation.ts';

function makeUser(overrides = {}) {
  return {
    id: 1,
    email: 'user@rec.edu',
    full_name: 'Test User',
    phone: '9999999999',
    role: 'PARTICIPANT',
    is_verified: true,
    is_staff: false,
    is_superuser: false,
    is_event_admin: false,
    is_finance_admin: false,
    is_super_or_tech_admin: false,
    is_operations_staff: false,
    is_checkin_staff: false,
    ...overrides,
  };
}

test('getAlertDestination maps every operational alert and advisory code to its exact filtered destination', () => {
  const manual = getAlertDestination(
    { code: 'MANUAL_REVIEW_REQUIRED', count: 2, affected_refs: ['FF27-AAA111', 'FF27-BBB222'] },
    'finance'
  );
  assert.equal(manual.label, 'Investigate 2 Bookings');
  assert.deepEqual(manual.patch, {
    adminTab: 'bookings',
    status: 'MANUAL_REVIEW_REQUIRED',
    eventSlug: '',
    q: '',
    page: 1,
    bookingId: '',
    returnTo: 'finance',
  });

  const webhook = getAlertDestination(
    { code: 'WEBHOOK_PROCESSING_FAILED', count: 1, affected_refs: ['evt_123'] },
    'overview'
  );
  assert.equal(webhook.patch.adminTab, 'finance');
  assert.equal(webhook.patch.opsTab, 'webhooks');
  assert.equal(webhook.patch.returnTo, 'overview');

  const outbox = getAlertDestination(
    { code: 'OUTBOX_EXHAUSTED_RETRIES', count: 3, affected_refs: ['FF27-CCC333'] },
    'overview'
  );
  assert.equal(outbox.patch.adminTab, 'outbox');
  assert.equal(outbox.patch.outboxStatus, 'FAILED');

  const attempts = getAlertDestination(
    { code: 'AMBIGUOUS_ORDER_ATTEMPTS', count: 1, affected_refs: ['FF27-DDD444'] },
    'overview'
  );
  assert.equal(attempts.patch.adminTab, 'finance');
  assert.equal(attempts.patch.opsTab, 'attempts');

  const finEvents = getAlertDestination(
    { code: 'UNRESOLVED_FINANCIAL_EVENTS', count: 2, affected_refs: ['FF27-EEE555'] },
    'finance'
  );
  assert.equal(finEvents.patch.adminTab, 'finance');
  assert.equal(finEvents.patch.opsTab, 'financial');
  assert.equal(finEvents.patch.finStatus, 'UNRESOLVED');

  const authOverdue = getAlertDestination(
    { code: 'AUTHORIZED_PAYMENT_OVERDUE', count: 1, affected_refs: ['FF27-FFF666'] },
    'overview'
  );
  assert.equal(authOverdue.patch.adminTab, 'finance');
  assert.equal(authOverdue.patch.opsTab, 'authorized');

  const eventCap = getAlertDestination(
    { code: 'EVENT_CAPACITY_REACHED', count: 1, affected_refs: ['marquee-screening'] },
    'overview'
  );
  assert.equal(eventCap.patch.adminTab, 'events');
  assert.equal(eventCap.patch.eventSlug, 'marquee-screening');

  const unassignedCoord = getAlertDestination(
    { code: 'COORDINATOR_UNASSIGNED_USER', count: 1, affected_refs: ['coord@rec.edu'] },
    'overview'
  );
  assert.equal(unassignedCoord.patch.adminTab, 'roles');
  assert.equal(unassignedCoord.patch.q, 'coord@rec.edu');
});

test('getAlertRefDestination navigates individual refs directly to matching booking search, event, or run', () => {
  const refPatch = getAlertRefDestination(
    { code: 'MANUAL_REVIEW_REQUIRED' },
    'FF27-777888',
    'finance'
  );
  assert.equal(refPatch.adminTab, 'bookings');
  assert.equal(refPatch.status, 'MANUAL_REVIEW_REQUIRED');
  assert.equal(refPatch.q, 'FF27-777888');
  assert.equal(refPatch.returnTo, 'finance');

  const runPatch = getAlertRefDestination(
    { code: 'RECONCILIATION_FAILED' },
    'run-uuid-999',
    'overview'
  );
  assert.equal(runPatch.adminTab, 'finance');
  assert.equal(runPatch.opsTab, 'runs');
  assert.equal(runPatch.runId, 'run-uuid-999');

  const outboxRef = getAlertRefDestination(
    { code: 'OUTBOX_EXHAUSTED_RETRIES' },
    'FF27-MAIL01',
    'overview'
  );
  assert.equal(outboxRef.adminTab, 'bookings');
  assert.equal(outboxRef.q, 'FF27-MAIL01');
});

test('parseAppRouteFromSearch and buildSearchStringFromRoute preserve filters, deep links, returnTo, and unrelated params across refresh', () => {
  const search = buildSearchStringFromRoute('?reset_token=tok123', {
    view: 'admin',
    eventSlug: '',
    admin: {
      ...DEFAULT_ADMIN_ROUTE,
      adminTab: 'bookings',
      status: 'MANUAL_REVIEW_REQUIRED',
      eventSlug: 'marquee',
      q: 'FF27-XYZ',
      page: 2,
      bookingId: '11111111-1111-1111-1111-111111111111',
      returnTo: 'finance',
    },
  });

  assert.match(search, /reset_token=tok123/);
  const parsed = parseAppRouteFromSearch(search);
  assert.equal(parsed.view, 'admin');
  assert.equal(parsed.admin.adminTab, 'bookings');
  assert.equal(parsed.admin.status, 'MANUAL_REVIEW_REQUIRED');
  assert.equal(parsed.admin.eventSlug, 'marquee');
  assert.equal(parsed.admin.q, 'FF27-XYZ');
  assert.equal(parsed.admin.page, 2);
  assert.equal(parsed.admin.bookingId, '11111111-1111-1111-1111-111111111111');
  assert.equal(parsed.admin.returnTo, 'finance');

  // Clearing bookingId for "Back to Filtered Bookings" preserves filter & page
  const backSearch = buildSearchStringFromRoute(search, {
    view: 'admin',
    eventSlug: '',
    admin: {
      ...parsed.admin,
      bookingId: '',
    },
  });
  const backParsed = parseAppRouteFromSearch(backSearch);
  assert.equal(backParsed.admin.bookingId, '');
  assert.equal(backParsed.admin.status, 'MANUAL_REVIEW_REQUIRED');
  assert.equal(backParsed.admin.eventSlug, 'marquee');
  assert.equal(backParsed.admin.page, 2);
});

test('isAdminTabAllowed enforces strict RBAC permissions on deep links', () => {
  const participant = makeUser({ role: 'PARTICIPANT' });
  assert.equal(isAdminTabAllowed('overview', participant), false);
  assert.equal(isAdminTabAllowed('bookings', participant), false);

  const coordinator = makeUser({
    role: 'EVENT_COORDINATOR',
    is_event_admin: true,
    is_operations_staff: true,
  });
  assert.equal(getDefaultAdminTab(coordinator), 'overview');
  assert.equal(isAdminTabAllowed('overview', coordinator), true);
  assert.equal(isAdminTabAllowed('events', coordinator), true);
  assert.equal(isAdminTabAllowed('bookings', coordinator), true);
  assert.equal(isAdminTabAllowed('finance', coordinator), true);
  assert.equal(isAdminTabAllowed('outbox', coordinator), false);
  assert.equal(isAdminTabAllowed('roles', coordinator), false);

  const finance = makeUser({
    role: 'FINANCE_ADMIN',
    is_finance_admin: true,
    is_operations_staff: true,
  });
  assert.equal(isAdminTabAllowed('outbox', finance), true);
  assert.equal(isAdminTabAllowed('events', finance), false);
  assert.equal(isAdminTabAllowed('roles', finance), false);

  const superAdmin = makeUser({
    role: 'SUPER_ADMIN',
    is_superuser: true,
    is_staff: true,
    is_event_admin: true,
    is_finance_admin: true,
    is_super_or_tech_admin: true,
    is_operations_staff: true,
  });
  assert.equal(isAdminTabAllowed('roles', superAdmin), true);
  assert.equal(isAdminTabAllowed('outbox', superAdmin), true);
  assert.equal(isAdminTabAllowed('events', superAdmin), true);
});

test('getOverviewEndpointPlan selects authorized endpoints per role so FINANCE_ADMIN never calls ops/health (403)', () => {
  const financeAdmin = makeUser({
    role: 'FINANCE_ADMIN',
    is_finance_admin: true,
    is_operations_staff: true,
  });
  assert.deepEqual(getOverviewEndpointPlan(financeAdmin), {
    fetchFinanceSummary: true,
    fetchPaymentHealth: true,
    fetchOpsHealth: false,
  });

  const superAdmin = makeUser({
    role: 'SUPER_ADMIN',
    is_superuser: true,
    is_staff: true,
    is_event_admin: true,
    is_finance_admin: true,
    is_super_or_tech_admin: true,
    is_operations_staff: true,
  });
  assert.deepEqual(getOverviewEndpointPlan(superAdmin), {
    fetchFinanceSummary: true,
    fetchPaymentHealth: true,
    fetchOpsHealth: true,
  });

  const techAdmin = makeUser({
    role: 'TECH_ADMIN',
    is_staff: true,
    is_event_admin: true,
    is_finance_admin: true,
    is_super_or_tech_admin: true,
    is_operations_staff: true,
  });
  assert.deepEqual(getOverviewEndpointPlan(techAdmin), {
    fetchFinanceSummary: true,
    fetchPaymentHealth: true,
    fetchOpsHealth: true,
  });

  const coordinator = makeUser({
    role: 'EVENT_COORDINATOR',
    is_event_admin: true,
    is_operations_staff: true,
  });
  assert.deepEqual(getOverviewEndpointPlan(coordinator), {
    fetchFinanceSummary: true,
    fetchPaymentHealth: false,
    fetchOpsHealth: false,
  });
});

test('mergeOverviewHealthData preserves advisory_warnings and deduplicates alerts across payment/ops health responses', () => {
  const paymentHealth = {
    timestamp: '2026-12-31T00:00:00Z',
    outbox: {
      pending: 1,
      processing: 0,
      sent: 2,
      failed: 0,
      expired: 0,
      expired_leases: 0,
      due_retries: 0,
      exhausted_max_attempts: 0,
    },
    stale_pending_bookings: 0,
    uncertain_bookings: 0,
    stale_uncertain_bookings: 0,
    manual_review_bookings: 2,
    ambiguous_order_attempts: 0,
    unresolved_financial_events: 0,
    acknowledged_financial_events: 1,
    authorized_payments: {
      count: 0,
      over_12h_count: 0,
      approaching_72h_count: 0,
      oldest_created_at: null,
      oldest_age_hours: null,
    },
    failed_webhooks: { total_error_or_unprocessed: 0, unprocessed_count: 0 },
    reconciliation: {
      active_registration: true,
      stale_over_15m: false,
      minutes_since_last_success: 1,
      last_successful_run: null,
      latest_run: null,
      latest_error_run: null,
    },
    alerts: [
      {
        code: 'MANUAL_REVIEW_REQUIRED',
        severity: 'CRITICAL',
        title: 'Manual Review',
        detail: '2 bookings flagged',
        count: 2,
        affected_refs: ['FF27-1', 'FF27-2'],
      },
      {
        code: 'MANUAL_REVIEW_REQUIRED',
        severity: 'CRITICAL',
        title: 'Manual Review',
        detail: '2 bookings flagged',
        count: 2,
        affected_refs: ['FF27-1', 'FF27-2'],
      },
    ],
    advisory_warnings: [
      {
        code: 'EVENT_CAPACITY_REACHED',
        severity: 'WARNING',
        title: 'Capacity Reached',
        detail: '1 event full',
        count: 1,
        affected_refs: ['marquee-screening'],
        investigation_state: 'ACTIVE',
        target_tab: 'events',
      },
    ],
  };

  // FINANCE_ADMIN (opsHealth = null) receives alerts & advisory_warnings without opsHealth
  const finMerged = mergeOverviewHealthData(paymentHealth, null);
  assert.equal(finMerged.infraHealth, null);
  assert.equal(finMerged.alerts.length, 1);
  assert.equal(finMerged.advisoryWarnings.length, 1);
  assert.equal(finMerged.advisoryWarnings[0].code, 'EVENT_CAPACITY_REACHED');

  // SUPER_ADMIN / TECH_ADMIN with both responses keeps infraHealth + single alert + advisory_warnings
  const opsHealth = {
    ...paymentHealth,
    status: 'ok',
    database: { status: 'ok', latency_ms: 4.2 },
    cache: { status: 'ok', latency_ms: 2.1 },
    advisory_warnings: undefined,
  };
  const superMerged = mergeOverviewHealthData(paymentHealth, opsHealth);
  assert.equal(superMerged.infraHealth?.database.status, 'ok');
  assert.equal(superMerged.alerts.length, 1);
  assert.equal(superMerged.advisoryWarnings.length, 1);

  // Independent partial failure: if opsHealth fails (null), paymentHealth alerts/advisories still display;
  // if paymentHealth fails (null), opsHealth alerts + infra still display.
  const opsOnly = mergeOverviewHealthData(null, opsHealth);
  assert.equal(opsOnly.infraHealth?.status, 'ok');
  assert.equal(opsOnly.alerts.length, 1);
  assert.deepEqual(opsOnly.advisoryWarnings, []);
});

test('isProtectedView distinguishes protected and public routes accurately', () => {
  assert.equal(isProtectedView('admin'), true);
  assert.equal(isProtectedView('bookings'), true);
  assert.equal(isProtectedView('checkin'), true);
  assert.equal(isProtectedView('profile'), true);
  assert.equal(isProtectedView('events'), false);
  assert.equal(isProtectedView('schedule'), false);
  assert.equal(isProtectedView('dossier'), false);
});

test('profile route round-trips cleanly via query parameters', () => {
  const parsed = parseAppRouteFromSearch('?view=profile');
  assert.equal(parsed.isUnknownView, false);
  assert.equal(parsed.view, 'profile');
  assert.equal(buildSearchStringFromRoute('', parsed), '?view=profile');
});

test('getProtectedRouteAccessMessage returns friendly sign-in copy for every protected view', () => {
  for (const view of ['profile', 'bookings', 'checkin', 'admin']) {
    const msg = getProtectedRouteAccessMessage(view);
    assert.ok(msg.title.length > 0);
    assert.ok(msg.description.length > 0);
  }
});

test('resolvePostLoginDestination returns to permitted pending route and blocks unauthorized roles', () => {
  const participant = makeUser({ role: 'PARTICIPANT' });
  const volunteer = makeUser({ role: 'VOLUNTEER', is_checkin_staff: true });
  const coord = makeUser({
    role: 'EVENT_COORDINATOR',
    is_event_admin: true,
    is_operations_staff: true,
    is_checkin_staff: true,
  });

  // Participant -> pending profile / bookings permitted
  const toProfile = resolvePostLoginDestination(
    participant,
    { view: 'profile', eventSlug: '', admin: DEFAULT_ADMIN_ROUTE },
    'profile',
    DEFAULT_ADMIN_ROUTE
  );
  assert.equal(toProfile.view, 'profile');
  assert.equal(toProfile.unauthorizedMessage, null);

  const toBookings = resolvePostLoginDestination(
    participant,
    { view: 'bookings', eventSlug: '', admin: DEFAULT_ADMIN_ROUTE },
    'bookings',
    DEFAULT_ADMIN_ROUTE
  );
  assert.equal(toBookings.view, 'bookings');
  assert.equal(toBookings.unauthorizedMessage, null);

  // Participant -> pending admin / checkin denied
  const deniedAdmin = resolvePostLoginDestination(
    participant,
    { view: 'admin', eventSlug: '', admin: { ...DEFAULT_ADMIN_ROUTE, adminTab: 'roles' } },
    'admin',
    DEFAULT_ADMIN_ROUTE
  );
  assert.equal(deniedAdmin.view, 'events');
  assert.match(deniedAdmin.unauthorizedMessage || '', /permission/i);

  const deniedCheckin = resolvePostLoginDestination(
    participant,
    { view: 'checkin', eventSlug: 'marquee', admin: DEFAULT_ADMIN_ROUTE },
    'checkin',
    DEFAULT_ADMIN_ROUTE
  );
  assert.equal(deniedCheckin.view, 'events');
  assert.match(deniedCheckin.unauthorizedMessage || '', /permission/i);

  // Volunteer -> pending checkin permitted with eventSlug preserved
  const toCheckin = resolvePostLoginDestination(
    volunteer,
    { view: 'checkin', eventSlug: 'marquee', admin: DEFAULT_ADMIN_ROUTE },
    'checkin',
    DEFAULT_ADMIN_ROUTE
  );
  assert.equal(toCheckin.view, 'checkin');
  assert.equal(toCheckin.eventSlug, 'marquee');
  assert.equal(toCheckin.unauthorizedMessage, null);

  // Coordinator -> pending admin disallowed tab normalizes to default allowed tab
  const toAdmin = resolvePostLoginDestination(
    coord,
    { view: 'admin', eventSlug: '', admin: { ...DEFAULT_ADMIN_ROUTE, adminTab: 'roles' } },
    'admin',
    DEFAULT_ADMIN_ROUTE
  );
  assert.equal(toAdmin.view, 'admin');
  assert.equal(toAdmin.admin.adminTab, 'overview');
  assert.equal(toAdmin.unauthorizedMessage, null);
});

test('formatLastCleanReconcile prefers completed_at, falls back to started_at, and handles missing values', () => {
  assert.equal(formatLastCleanReconcile(null), 'Never');
  assert.equal(formatLastCleanReconcile({}), 'Never');
  assert.equal(formatLastCleanReconcile({ completed_at: 'not-a-date', started_at: null }), 'Never');

  const completedIso = '2027-01-22T06:30:00.000Z';
  const startedIso = '2027-01-22T06:29:00.000Z';
  assert.equal(
    formatLastCleanReconcile({ completed_at: completedIso, started_at: startedIso }),
    new Date(completedIso).toLocaleTimeString()
  );
  assert.equal(
    formatLastCleanReconcile({ completed_at: null, started_at: startedIso }),
    new Date(startedIso).toLocaleTimeString()
  );
});

test('unknown view parameters flag isUnknownView and normalize cleanly without losing unrelated params', () => {
  const unknown = parseAppRouteFromSearch('?view=does-not-exist&prologue=skip&reset_token=abc');
  assert.equal(unknown.isUnknownView, true);
  assert.equal(unknown.view, 'events');

  const cleaned = buildSearchStringFromRoute('?view=does-not-exist&prologue=skip&reset_token=abc', {
    view: 'events',
    eventSlug: '',
    admin: DEFAULT_ADMIN_ROUTE,
  });
  assert.equal(cleaned, '?prologue=skip&reset_token=abc');

  const validDossier = parseAppRouteFromSearch('?view=dossier&event=living-canvas');
  assert.equal(validDossier.isUnknownView, false);
  assert.equal(validDossier.view, 'dossier');
  assert.equal(validDossier.eventSlug, 'living-canvas');
  assert.equal(buildSearchStringFromRoute('', validDossier), '?view=dossier&event=living-canvas');

  const validSchedule = parseAppRouteFromSearch('?view=schedule');
  assert.equal(validSchedule.isUnknownView, false);
  assert.equal(validSchedule.view, 'schedule');
  assert.equal(buildSearchStringFromRoute('', validSchedule), '?view=schedule');

  const validBookings = parseAppRouteFromSearch('?view=bookings');
  assert.equal(validBookings.isUnknownView, false);
  assert.equal(validBookings.view, 'bookings');
  assert.equal(buildSearchStringFromRoute('', validBookings), '?view=bookings');
});

test('getPrimaryNavItems returns exact role-gated destinations and active state', () => {
  // Anonymous visitor
  const anon = getPrimaryNavItems(null, 'events', false);
  assert.deepEqual(
    anon.map((i) => i.key),
    ['events', 'schedule', 'index', 'signin']
  );
  assert.equal(anon.find((i) => i.key === 'events')?.active, true);

  // Dossier keeps Events active and Index accessible
  const dossier = getPrimaryNavItems(null, 'dossier', true);
  assert.equal(dossier.find((i) => i.key === 'events')?.active, true);
  assert.equal(dossier.find((i) => i.key === 'index')?.active, true);

  // Participant
  const participant = makeUser({ role: 'PARTICIPANT', full_name: 'Arun Kumar' });
  const participantItems = getPrimaryNavItems(participant, 'bookings');
  assert.deepEqual(
    participantItems.map((i) => i.key),
    ['events', 'schedule', 'index', 'bookings', 'profile']
  );
  assert.equal(participantItems.find((i) => i.key === 'profile')?.label, 'Arun');
  assert.equal(participantItems.find((i) => i.key === 'profile')?.initials, 'AK');
  assert.equal(participantItems.find((i) => i.key === 'profile')?.active, false);

  // Profile active state & fallback label when full_name is empty
  const noNameUser = makeUser({ role: 'PARTICIPANT', full_name: '', email: 'maya@rajalakshmi.edu.in' });
  const profileItems = getPrimaryNavItems(noNameUser, 'profile');
  assert.equal(profileItems.find((i) => i.key === 'profile')?.label, 'Profile');
  assert.equal(profileItems.find((i) => i.key === 'profile')?.initials, 'MA');
  assert.equal(profileItems.find((i) => i.key === 'profile')?.active, true);

  // Volunteer
  const volunteer = makeUser({ role: 'VOLUNTEER', is_checkin_staff: true });
  assert.deepEqual(
    getPrimaryNavItems(volunteer, 'checkin').map((i) => i.key),
    ['events', 'schedule', 'index', 'bookings', 'checkin', 'profile']
  );

  // Finance Admin
  const finance = makeUser({
    role: 'FINANCE_ADMIN',
    is_finance_admin: true,
    is_operations_staff: true,
  });
  const finItems = getPrimaryNavItems(finance, 'admin');
  assert.deepEqual(
    finItems.map((i) => i.key),
    ['events', 'schedule', 'index', 'bookings', 'admin', 'profile']
  );
  assert.equal(finItems.find((i) => i.key === 'admin')?.label, 'Finance');
  assert.equal(finItems.find((i) => i.key === 'admin')?.active, true);

  // Event Coordinator
  const coord = makeUser({
    role: 'EVENT_COORDINATOR',
    is_event_admin: true,
    is_operations_staff: true,
    is_checkin_staff: true,
  });
  const coordItems = getPrimaryNavItems(coord, 'admin');
  assert.deepEqual(
    coordItems.map((i) => i.key),
    ['events', 'schedule', 'index', 'bookings', 'checkin', 'admin', 'profile']
  );
  assert.equal(coordItems.find((i) => i.key === 'admin')?.label, 'Coordinator');

  // Super Admin
  const superAdmin = makeUser({
    role: 'SUPER_ADMIN',
    is_staff: true,
    is_superuser: true,
    is_event_admin: true,
    is_finance_admin: true,
    is_super_or_tech_admin: true,
    is_operations_staff: true,
    is_checkin_staff: true,
  });
  const superItems = getPrimaryNavItems(superAdmin, 'admin');
  assert.deepEqual(
    superItems.map((i) => i.key),
    ['events', 'schedule', 'index', 'bookings', 'checkin', 'admin', 'profile']
  );
  assert.equal(superItems.find((i) => i.key === 'admin')?.label, 'Admin');
  assert.equal(superItems.find((i) => i.key === 'admin')?.active, true);
});
