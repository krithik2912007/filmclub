import test from 'node:test';
import assert from 'node:assert/strict';

import {
  buildSearchStringFromRoute,
  DEFAULT_ADMIN_ROUTE,
  getAlertDestination,
  getAlertRefDestination,
  getDefaultAdminTab,
  getOverviewEndpointPlan,
  isAdminTabAllowed,
  mergeOverviewHealthData,
  parseAppRouteFromSearch,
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
