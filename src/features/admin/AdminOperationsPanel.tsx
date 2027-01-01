import React, { useCallback, useEffect, useState } from 'react';
import {
  ArrowLeft,
  ArrowRight,
  Download,
  Mail,
  RefreshCw,
  Shield,
  Users,
} from 'lucide-react';
import type {
  AuditLogItem,
  AuthUser,
  AuthorizedPaymentRecord,
  BookingRecord,
  EmailOutboxItem,
  FailedWebhookRecord,
  FestivalEvent,
  FinanceSummaryResponse,
  FinancialEventRecord,
  PaymentHealthResponse,
  PaymentOrderAttemptRecord,
  ReconciliationRunRecord,
} from '../../types/api';
import {
  acknowledgeFailedWebhook,
  acknowledgeFinancialEvent,
  fetchAdminBookings,
  fetchAdminUsersPage,
  fetchAuditLogs,
  fetchAuthorizedPayments,
  fetchFailedWebhooks,
  fetchFinanceSummary,
  fetchFinancialEvents,
  fetchOutboxItems,
  fetchPaymentHealth,
  fetchPaymentOrderAttempts,
  fetchReconciliationRuns,
  flushOutboxItems,
  getAdminBookingsCsvUrl,
  reconcileAdminPayments,
  updateUserRole,
} from '../../lib/api-client';
import { ConfirmDialog } from '../../components/ConfirmDialog';
import {
  type AdminOpsSubTab,
  type AdminRouteState,
  type AdminTab,
  formatLastCleanReconcile,
} from './adminNavigation';
import { EscalationAlertCard, HealthyAlertBanner } from './EscalationAlertCard';
import { BookingInvestigationPanel } from './BookingInvestigationPanel';
import { AdminOverviewPanel } from './AdminOverviewPanel';

export type OperationsTab = Exclude<AdminTab, 'events'>;

interface AdminOperationsPanelProps {
  tab: OperationsTab;
  currentUser: AuthUser;
  events: FestivalEvent[];
  routeState: AdminRouteState;
  onNavigate: (patch: Partial<AdminRouteState>, pushHistory?: boolean) => void;
  onOpenScanner?: (eventSlug?: string) => void;
}

const ROLE_OPTIONS = [
  'PARTICIPANT',
  'VOLUNTEER',
  'EVENT_COORDINATOR',
  'FINANCE_ADMIN',
  'TECH_ADMIN',
  'SUPER_ADMIN',
];

const ROLE_IMPLICATIONS: Record<string, string> = {
  PARTICIPANT:
    'Standard attendee access: browse events, create bookings, pay fees, and view own QR tickets.',
  VOLUNTEER:
    'Gate operations access: opens Volunteer QR Check-In scanner to admit or inspect event passes.',
  EVENT_COORDINATOR:
    'Scoped event organizer access: edits assigned events and views bookings/CSV for assigned events only.',
  FINANCE_ADMIN:
    'Financial operations access: views ledger, reconciles Razorpay orders, and investigates uncertain or manual-review payments.',
  TECH_ADMIN:
    'Technical operations access: manages all events, coordinator assignments, email outbox, and user roles.',
  SUPER_ADMIN:
    'Full platform access: unrestricted access to all events, bookings, reconciliation, outbox, audit logs, and RBAC.',
};

const TAB_LABELS: Record<AdminTab, string> = {
  overview: 'Overview',
  events: 'Event Studio',
  bookings: 'Bookings & CSV',
  finance: 'Finance & Reconcile',
  outbox: 'Outbox & Audit',
  roles: 'Roles & Access',
};

export const AdminOperationsPanel: React.FC<AdminOperationsPanelProps> = ({
  tab,
  currentUser,
  events,
  routeState,
  onNavigate,
  onOpenScanner,
}) => {
  const [bookings, setBookings] = useState<BookingRecord[]>([]);
  const [bookingsTotal, setBookingsTotal] = useState(0);
  const [bookingsPageSize] = useState(50);
  const [bookingsHasNext, setBookingsHasNext] = useState(false);
  const [bookingsHasPrev, setBookingsHasPrev] = useState(false);
  const [searchDraft, setSearchDraft] = useState(routeState.q);

  const [finance, setFinance] = useState<FinanceSummaryResponse | null>(null);
  const [users, setUsers] = useState<AuthUser[]>([]);
  const [usersTotal, setUsersTotal] = useState(0);
  const [usersPage, setUsersPage] = useState(1);
  const [userSearch, setUserSearch] = useState(routeState.adminTab === 'roles' ? routeState.q : '');
  const [outbox, setOutbox] = useState<EmailOutboxItem[]>([]);
  const [outboxTotal, setOutboxTotal] = useState(0);
  const [outboxHasNext, setOutboxHasNext] = useState(false);
  const [outboxHasPrev, setOutboxHasPrev] = useState(false);
  const [outboxCounts, setOutboxCounts] = useState<{
    pending: number;
    processing: number;
    sent: number;
    failed: number;
    expired: number;
  } | null>(null);
  const [audits, setAudits] = useState<AuditLogItem[]>([]);
  const [auditSearchDraft, setAuditSearchDraft] = useState(routeState.auditQ);

  const [paymentHealth, setPaymentHealth] = useState<PaymentHealthResponse | null>(null);
  const [authorizedPayments, setAuthorizedPayments] = useState<AuthorizedPaymentRecord[]>([]);
  const [ambiguousAttempts, setAmbiguousAttempts] = useState<PaymentOrderAttemptRecord[]>([]);
  const [attemptsTotal, setAttemptsTotal] = useState(0);
  const [attemptsPage, setAttemptsPage] = useState(1);
  const [financialEvents, setFinancialEvents] = useState<FinancialEventRecord[]>([]);
  const [finEventsTotal, setFinEventsTotal] = useState(0);
  const [finEventsPage, setFinEventsPage] = useState(1);
  const [failedWebhooks, setFailedWebhooks] = useState<FailedWebhookRecord[]>([]);
  const [webhooksTotal, setWebhooksTotal] = useState(0);
  const [webhooksPage, setWebhooksPage] = useState(1);
  const [webhooksStateFilter, setWebhooksStateFilter] = useState<'all' | 'active' | 'reviewed'>('all');
  const [reconcileRuns, setReconcileRuns] = useState<ReconciliationRunRecord[]>([]);
  const [runsTotal, setRunsTotal] = useState(0);
  const [runsPage, setRunsPage] = useState(1);

  const [ackTarget, setAckTarget] = useState<FinancialEventRecord | null>(null);
  const [ackReason, setAckReason] = useState('');
  const [ackBusy, setAckBusy] = useState(false);
  const [ackError, setAckError] = useState('');

  const [whAckTarget, setWhAckTarget] = useState<FailedWebhookRecord | null>(null);
  const [whAckReason, setWhAckReason] = useState('');
  const [whAckBusy, setWhAckBusy] = useState(false);
  const [whAckError, setWhAckError] = useState('');

  const eventFilter = routeState.eventSlug;
  const statusFilter = routeState.status;
  const searchQ = routeState.q;
  const bookingsPage = routeState.page;
  const outboxStatusFilter = routeState.outboxStatus;
  const outboxPage = routeState.outboxPage;
  const opsInspectorTab: AdminOpsSubTab = routeState.opsTab || 'authorized';
  const finStatusFilter = routeState.finStatus;

  useEffect(() => {
    setSearchDraft(routeState.q);
    if (routeState.adminTab === 'roles') {
      setUserSearch(routeState.q);
    }
  }, [routeState.q, routeState.adminTab]);

  useEffect(() => {
    setAuditSearchDraft(routeState.auditQ);
  }, [routeState.auditQ]);

  const isCoordinatorOnly =
    currentUser.role === 'EVENT_COORDINATOR' &&
    !currentUser.is_superuser &&
    !currentUser.is_staff;
  const canAccessOutboxAndAudit =
    currentUser.is_super_or_tech_admin || currentUser.is_finance_admin;

  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ type: 'ok' | 'err'; msg: string } | null>(null);
  const [pendingRoleChange, setPendingRoleChange] = useState<{
    user: AuthUser;
    currentRole: string;
    nextRole: string;
  } | null>(null);
  const [roleBusy, setRoleBusy] = useState(false);
  const [roleError, setRoleError] = useState('');

  const loadBookings = useCallback(
    async (pageOverride?: number) => {
      setBusy(true);
      try {
        const res = await fetchAdminBookings({
          event_slug: eventFilter || undefined,
          status: statusFilter || undefined,
          q: searchQ || undefined,
          page: pageOverride ?? bookingsPage,
          page_size: bookingsPageSize,
        });
        setBookings(res.results);
        setBookingsTotal(res.count);
        setBookingsHasNext(Boolean(res.next));
        setBookingsHasPrev(Boolean(res.previous));
      } catch (err) {
        setFeedback({
          type: 'err',
          msg: err instanceof Error ? err.message : 'Failed to load bookings.',
        });
      } finally {
        setBusy(false);
      }
    },
    [eventFilter, statusFilter, searchQ, bookingsPage, bookingsPageSize]
  );

  const loadFinance = useCallback(async () => {
    setBusy(true);
    try {
      const summary = await fetchFinanceSummary();
      setFinance(summary);
      if (!isCoordinatorOnly && canAccessOutboxAndAudit) {
        const [health, authRes, attRes, finRes, whRes, runsRes] = await Promise.all([
          fetchPaymentHealth(),
          fetchAuthorizedPayments(),
          fetchPaymentOrderAttempts({ status: 'AMBIGUOUS', page: attemptsPage, page_size: 25 }),
          fetchFinancialEvents({
            resolution_status: finStatusFilter || undefined,
            page: finEventsPage,
            page_size: 25,
          }),
          fetchFailedWebhooks({ state: webhooksStateFilter, page: webhooksPage, page_size: 25 }),
          fetchReconciliationRuns({ page: runsPage, page_size: 25 }),
        ]);
        setPaymentHealth(health);
        setAuthorizedPayments(authRes.results);
        setAmbiguousAttempts(attRes.results);
        setAttemptsTotal(attRes.count);
        setFinancialEvents(finRes.results);
        setFinEventsTotal(finRes.count);
        setFailedWebhooks(whRes.results);
        setWebhooksTotal(whRes.count);
        setReconcileRuns(runsRes.results);
        setRunsTotal(runsRes.count);
      } else {
        setPaymentHealth(null);
      }
    } catch (err) {
      setFeedback({
        type: 'err',
        msg: err instanceof Error ? err.message : 'Failed to load finance summary.',
      });
    } finally {
      setBusy(false);
    }
  }, [
    isCoordinatorOnly,
    canAccessOutboxAndAudit,
    finStatusFilter,
    attemptsPage,
    finEventsPage,
    webhooksStateFilter,
    webhooksPage,
    runsPage,
  ]);

  const loadUsers = useCallback(
    async (qOverride?: string, pageOverride?: number) => {
      if (!currentUser.is_super_or_tech_admin) return;
      setBusy(true);
      try {
        const res = await fetchAdminUsersPage({
          q: qOverride ?? userSearch,
          page: pageOverride ?? usersPage,
          page_size: 25,
        });
        setUsers(res.results);
        setUsersTotal(res.count);
      } catch (err) {
        setFeedback({
          type: 'err',
          msg: err instanceof Error ? err.message : 'Failed to load users.',
        });
      } finally {
        setBusy(false);
      }
    },
    [currentUser.is_super_or_tech_admin, userSearch, usersPage]
  );

  const loadOutboxAndAudit = useCallback(
    async (pageOverride?: number) => {
      if (!canAccessOutboxAndAudit) return;
      setBusy(true);
      try {
        const [ob, au, health] = await Promise.all([
          fetchOutboxItems({
            page: pageOverride ?? outboxPage,
            page_size: 50,
            status: outboxStatusFilter || undefined,
          }),
          fetchAuditLogs({ q: routeState.auditQ || undefined }),
          fetchPaymentHealth(),
        ]);
        setOutbox(ob.results);
        setOutboxTotal(ob.count);
        setOutboxHasNext(Boolean(ob.next));
        setOutboxHasPrev(Boolean(ob.previous));
        setOutboxCounts(ob.counts ?? null);
        setAudits(au);
        setPaymentHealth(health);
      } catch (err) {
        setFeedback({
          type: 'err',
          msg: err instanceof Error ? err.message : 'Failed to load logs.',
        });
      } finally {
        setBusy(false);
      }
    },
    [canAccessOutboxAndAudit, outboxPage, outboxStatusFilter, routeState.auditQ]
  );

  useEffect(() => {
    setFeedback(null);
    if (tab === 'bookings' && !routeState.bookingId) loadBookings();
    else if (tab === 'finance') loadFinance();
    else if (tab === 'roles') loadUsers();
    else if (tab === 'outbox') loadOutboxAndAudit();
  }, [tab, routeState.bookingId, loadBookings, loadFinance, loadUsers, loadOutboxAndAudit]);

  if (tab === 'overview') {
    return (
      <AdminOverviewPanel
        currentUser={currentUser}
        events={events}
        onNavigate={onNavigate}
        onOpenScanner={onOpenScanner}
      />
    );
  }

  if (tab === 'bookings' && routeState.bookingId) {
    const hasFilter = Boolean(eventFilter || statusFilter || searchQ);
    const backLabel = hasFilter ? 'Back to Filtered Bookings' : 'Back to Bookings';
    return (
      <BookingInvestigationPanel
        bookingId={routeState.bookingId}
        currentUser={currentUser}
        backLabel={backLabel}
        onBack={() => onNavigate({ bookingId: '' }, true)}
        onNavigate={onNavigate}
      />
    );
  }

  const handleReconcile = async () => {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await reconcileAdminPayments(5);
      setFeedback({
        type: 'ok',
        msg: `Reconciled ${res.checked} order(s): ${res.confirmed} confirmed, ${res.recovered_orders} recovered, ${res.expired} expired, ${res.uncertain} uncertain, ${res.manual_review} manual review.`,
      });
      await loadFinance();
    } catch (err) {
      setFeedback({
        type: 'err',
        msg: err instanceof Error ? err.message : 'Reconciliation failed.',
      });
    } finally {
      setBusy(false);
    }
  };

  const handleRoleChangeRequest = (user: AuthUser, nextRole: string) => {
    if (nextRole === user.role) return;
    setRoleError('');
    setFeedback(null);
    setPendingRoleChange({
      user,
      currentRole: user.role,
      nextRole,
    });
  };

  const handleConfirmWebhookAck = async () => {
    if (!whAckTarget) return;
    const trimmed = whAckReason.trim();
    if (!trimmed) {
      setWhAckError('Provide a brief review note before marking this handled webhook reviewed.');
      return;
    }
    setWhAckBusy(true);
    setWhAckError('');
    try {
      await acknowledgeFailedWebhook(whAckTarget.id, trimmed);
      setFeedback({
        type: 'ok',
        msg: `Marked webhook ${whAckTarget.event_id} as reviewed. Original error and audit record preserved.`,
      });
      setWhAckTarget(null);
      setWhAckReason('');
      await loadFinance();
    } catch (err) {
      setWhAckError(err instanceof Error ? err.message : 'Failed to mark webhook reviewed.');
    } finally {
      setWhAckBusy(false);
    }
  };

  const handleConfirmRoleChange = async () => {
    if (!pendingRoleChange) return;
    setRoleBusy(true);
    setRoleError('');
    setFeedback(null);
    try {
      await updateUserRole(
        pendingRoleChange.user.id,
        pendingRoleChange.nextRole,
        `Role updated ${pendingRoleChange.currentRole} -> ${pendingRoleChange.nextRole} via Admin Roles Console`
      );
      setFeedback({
        type: 'ok',
        msg: `Updated ${pendingRoleChange.user.email} role from ${pendingRoleChange.currentRole} to ${pendingRoleChange.nextRole}.`,
      });
      setPendingRoleChange(null);
      await loadUsers();
    } catch (err) {
      setRoleError(err instanceof Error ? err.message : 'Role update failed.');
    } finally {
      setRoleBusy(false);
    }
  };

  const handleConfirmAck = async () => {
    if (!ackTarget) return;
    setAckBusy(true);
    setAckError('');
    try {
      await acknowledgeFinancialEvent(ackTarget.id, ackReason.trim());
      setFeedback({
        type: 'ok',
        msg: `Marked financial event ${ackTarget.event_type} as ACKNOWLEDGED.`,
      });
      setAckTarget(null);
      setAckReason('');
      await loadFinance();
    } catch (err) {
      setAckError(err instanceof Error ? err.message : 'Failed to acknowledge event.');
    } finally {
      setAckBusy(false);
    }
  };

  const handleFlushOutbox = async () => {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await flushOutboxItems();
      setFeedback({
        type: 'ok',
        msg: `Flushed ${res.checked} queued email(s): ${res.sent} sent, ${res.failed} failed.`,
      });
      await loadOutboxAndAudit();
    } catch (err) {
      setFeedback({
        type: 'err',
        msg: err instanceof Error ? err.message : 'Outbox flush failed.',
      });
    } finally {
      setBusy(false);
    }
  };

  const openBookingRefDestination = (
    bookingId: string | null | undefined,
    bookingRef: string | null | undefined,
    fromTab: AdminTab
  ) => {
    if (bookingId) {
      onNavigate({ adminTab: 'bookings', bookingId, returnTo: fromTab }, true);
      return;
    }
    if (bookingRef) {
      onNavigate(
        { adminTab: 'bookings', q: bookingRef, status: '', page: 1, bookingId: '', returnTo: fromTab },
        true
      );
    }
  };

  return (
    <div className="mt-6 space-y-5">
      {feedback && (
        <div
          className={`border px-3 py-2 text-[12px] ${
            feedback.type === 'ok'
              ? 'border-[#111111] bg-white text-[#111111]'
              : 'border-[#891A20] bg-[#891A20]/10 text-[#891A20]'
          }`}
        >
          {feedback.msg}
        </div>
      )}

      {tab === 'bookings' && (
        <div className="space-y-4">
          {routeState.returnTo && routeState.returnTo !== 'bookings' && (
            <div className="flex flex-wrap items-center justify-between gap-2 border border-[#111111]/30 bg-white px-4 py-2">
              <button
                type="button"
                onClick={() =>
                  onNavigate(
                    {
                      adminTab: routeState.returnTo || 'overview',
                      bookingId: '',
                      returnTo: '',
                    },
                    true
                  )
                }
                className="inline-flex items-center gap-1.5 font-mono text-[10.5px] uppercase tracking-wider text-[#111111] hover:text-[#891A20] cursor-pointer"
              >
                <ArrowLeft className="h-3 w-3" />
                <span>Return to {TAB_LABELS[routeState.returnTo]}</span>
              </button>
              {statusFilter && (
                <span className="font-mono text-[10px] uppercase tracking-wider text-[#891A20]">
                  Active Filter: Status = {statusFilter}
                </span>
              )}
            </div>
          )}

          <div className="flex flex-wrap items-end justify-between gap-3 border border-[#111111]/40 bg-white/70 p-4">
            <div className="flex flex-wrap items-end gap-3">
              <div>
                <label className="block font-eyebrow text-[#111111]/65 mb-1">EVENT</label>
                <select
                  value={eventFilter}
                  onChange={(e) => {
                    onNavigate({ eventSlug: e.target.value, page: 1 }, false);
                  }}
                  className="border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[12px]"
                >
                  <option value="">
                    {isCoordinatorOnly ? 'All Assigned Events' : 'All Events'}
                  </option>
                  {events.map((ev) => (
                    <option key={ev.slug} value={ev.slug}>
                      {ev.official_name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block font-eyebrow text-[#111111]/65 mb-1">STATUS</label>
                <select
                  value={statusFilter}
                  onChange={(e) => {
                    onNavigate({ status: e.target.value, page: 1 }, false);
                  }}
                  className="border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[12px]"
                >
                  <option value="">All Statuses</option>
                  <option value="CONFIRMED">CONFIRMED</option>
                  <option value="PENDING_PAYMENT">PENDING_PAYMENT</option>
                  <option value="PAYMENT_UNCERTAIN">PAYMENT_UNCERTAIN</option>
                  <option value="MANUAL_REVIEW_REQUIRED">MANUAL_REVIEW_REQUIRED</option>
                  <option value="PAYMENT_FAILED">PAYMENT_FAILED</option>
                  <option value="EXPIRED">EXPIRED</option>
                </select>
              </div>
              <div>
                <label className="block font-eyebrow text-[#111111]/65 mb-1">SEARCH</label>
                <input
                  type="text"
                  value={searchDraft}
                  onChange={(e) => setSearchDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault();
                      onNavigate({ q: searchDraft.trim(), page: 1 }, false);
                    }
                  }}
                  placeholder="Ref, team, email..."
                  className="border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[12px]"
                />
              </div>
              <button
                type="button"
                onClick={() => {
                  onNavigate({ q: searchDraft.trim(), page: 1 }, false);
                }}
                className="bg-[#111111] px-3 py-1.5 text-[12px] text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
              >
                Filter
              </button>
              {(eventFilter || statusFilter || searchQ) && (
                <button
                  type="button"
                  onClick={() => {
                    setSearchDraft('');
                    onNavigate({ eventSlug: '', status: '', q: '', page: 1 }, false);
                  }}
                  className="border border-[#111111]/35 px-2.5 py-1.5 text-[11px] font-mono uppercase hover:border-[#111111] cursor-pointer"
                >
                  Clear
                </button>
              )}
            </div>

            <a
              href={getAdminBookingsCsvUrl({
                event_slug: eventFilter || undefined,
                status: statusFilter || undefined,
                q: searchQ || undefined,
              })}
              className="inline-flex items-center gap-1.5 border border-[#111111] px-3.5 py-1.5 text-[12px] font-medium hover:bg-[#111111] hover:text-[#F3F2EE]"
            >
              <Download className="h-3.5 w-3.5" />
              <span>Export CSV</span>
            </a>
          </div>

          <div className="border border-[#111111]/40 bg-white/75 overflow-x-auto">
            <table className="w-full text-left text-[12px]">
              <thead className="border-b border-[#111111]/30 bg-[#EAE8E1]">
                <tr className="font-eyebrow text-[#111111]/75">
                  <th className="p-3">REF</th>
                  <th className="p-3">EVENT</th>
                  <th className="p-3">STATUS</th>
                  <th className="p-3">TEAM / LEADER</th>
                  <th className="p-3">MEMBERS</th>
                  <th className="p-3">FEE</th>
                  <th className="p-3">TICKET</th>
                  <th className="p-3 text-right">ACTION</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#111111]/15">
                {bookings.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="p-4 text-center text-[#111111]/60">
                      {busy ? 'Loading bookings...' : 'No bookings match your filters.'}
                    </td>
                  </tr>
                ) : (
                  bookings.map((b) => {
                    const isCritical =
                      b.status === 'MANUAL_REVIEW_REQUIRED' ||
                      b.status === 'PAYMENT_UNCERTAIN';
                    return (
                      <tr
                        key={b.id}
                        className={
                          b.status === 'MANUAL_REVIEW_REQUIRED' ? 'bg-[#891A20]/5' : ''
                        }
                      >
                        <td className="p-3 font-mono font-medium">
                          <button
                            type="button"
                            onClick={() =>
                              onNavigate({ adminTab: 'bookings', bookingId: b.id }, true)
                            }
                            className="underline decoration-[#111111]/40 hover:text-[#891A20] hover:decoration-[#891A20] cursor-pointer"
                          >
                            {b.booking_ref}
                          </button>
                        </td>
                        <td className="p-3">
                          {currentUser.is_event_admin ? (
                            <button
                              type="button"
                              onClick={() =>
                                onNavigate(
                                  {
                                    adminTab: 'events',
                                    eventSlug: b.event.slug,
                                    bookingId: '',
                                    returnTo: 'bookings',
                                  },
                                  true
                                )
                              }
                              className="text-left hover:underline hover:text-[#891A20] cursor-pointer"
                            >
                              {b.event.official_name}
                            </button>
                          ) : (
                            b.event.official_name
                          )}
                        </td>
                        <td className="p-3 font-mono text-[11px]">
                          <span
                            className={
                              isCritical
                                ? 'bg-[#891A20] text-[#F3F2EE] px-1.5 py-0.5 font-semibold'
                                : ''
                            }
                          >
                            {b.status}
                          </span>
                        </td>
                        <td className="p-3">
                          <p className="font-medium">
                            {b.team_name || b.members[0]?.full_name}
                          </p>
                          <p className="text-[11px] text-[#111111]/65">
                            <span className="font-mono text-[9.5px] text-[#891A20] uppercase mr-1">
                              {b.booking_type === 'INDIVIDUAL' ? 'PARTICIPANT:' : 'TEAM LEADER:'}
                            </span>
                            {b.members.find((m) => m.is_leader)?.full_name ||
                              b.members[0]?.full_name}{' '}
                            ({b.members.find((m) => m.is_leader)?.year_of_study || 'Year N/A'})
                          </p>
                          <p className="text-[11px] text-[#111111]/55">
                            {b.members.find((m) => m.is_leader)?.email || b.members[0]?.email}
                          </p>
                        </td>
                        <td className="p-3 font-mono">
                          <span>{b.members.length}</span>
                          <div className="font-sans text-[10px] text-[#111111]/60 max-w-[160px] truncate">
                            {b.members
                              .map(
                                (m) =>
                                  `${m.full_name}${m.year_of_study ? ` (${m.year_of_study})` : ''}`
                              )
                              .join(', ')}
                          </div>
                        </td>
                        <td className="p-3 font-mono">₹{b.amount_rupees}</td>
                        <td className="p-3 font-mono text-[11px]">
                          {b.ticket ? `${b.ticket.ticket_code} (${b.ticket.status})` : '—'}
                        </td>
                        <td className="p-3 text-right">
                          <button
                            type="button"
                            onClick={() =>
                              onNavigate({ adminTab: 'bookings', bookingId: b.id }, true)
                            }
                            className="inline-flex items-center gap-1 border border-[#111111] px-2.5 py-1 font-mono text-[10px] uppercase hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                          >
                            <span>Investigate</span>
                            <ArrowRight className="h-3 w-3" />
                          </button>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px] font-mono">
            <span>
              Showing {bookings.length} of {bookingsTotal} booking(s) · Page {bookingsPage}
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={busy || !bookingsHasPrev}
                onClick={() => onNavigate({ page: Math.max(1, bookingsPage - 1) }, false)}
                className="border border-[#111111]/40 px-3 py-1 disabled:opacity-40 cursor-pointer"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={busy || !bookingsHasNext}
                onClick={() => onNavigate({ page: bookingsPage + 1 }, false)}
                className="border border-[#111111]/40 px-3 py-1 disabled:opacity-40 cursor-pointer"
              >
                Next
              </button>
            </div>
          </div>
        </div>
      )}

      {tab === 'finance' && (
        <div className="space-y-5">
          {routeState.returnTo && routeState.returnTo !== 'finance' && (
            <div className="border border-[#111111]/30 bg-white px-4 py-2">
              <button
                type="button"
                onClick={() =>
                  onNavigate(
                    {
                      adminTab: routeState.returnTo || 'overview',
                      bookingId: '',
                      returnTo: '',
                    },
                    true
                  )
                }
                className="inline-flex items-center gap-1.5 font-mono text-[10.5px] uppercase tracking-wider text-[#111111] hover:text-[#891A20] cursor-pointer"
              >
                <ArrowLeft className="h-3 w-3" />
                <span>Return to {TAB_LABELS[routeState.returnTo]}</span>
              </button>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="font-eyebrow text-[#111111]/70">
              {isCoordinatorOnly
                ? 'ASSIGNED EVENTS LEDGER (READ-ONLY)'
                : 'POSTGRESQL AUTHORITATIVE LEDGER'}
            </p>
            <div className="flex items-center gap-2">
              {currentUser.is_finance_admin && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={handleReconcile}
                  className="bg-[#891A20] px-3.5 py-1.5 text-[11.5px] font-medium text-[#F3F2EE] hover:bg-[#111111] cursor-pointer"
                >
                  Reconcile Razorpay Orders
                </button>
              )}
              <button
                type="button"
                onClick={loadFinance}
                aria-label="Refresh finance summary"
                className="border border-[#111111]/40 p-1.5 hover:border-[#111111] cursor-pointer"
              >
                <RefreshCw className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          {finance && (
            <>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
                <div className="border border-[#111111]/60 bg-white/75 p-4">
                  <span className="font-eyebrow text-[#111111]/60">CONFIRMED REVENUE</span>
                  <p className="mt-1 font-mono text-[22px] font-semibold">
                    ₹{finance.total_revenue_rupees}
                  </p>
                  <p className="font-mono text-[10px] text-[#111111]/55">
                    Ledger total (read-only)
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() =>
                    onNavigate(
                      {
                        adminTab: 'bookings',
                        status: 'CONFIRMED',
                        eventSlug: '',
                        q: '',
                        page: 1,
                        bookingId: '',
                        returnTo: 'finance',
                      },
                      true
                    )
                  }
                  className="border border-[#111111] bg-white/75 p-4 text-left hover:bg-white cursor-pointer"
                >
                  <span className="font-eyebrow text-[#111111]/60">CONFIRMED SLOTS</span>
                  <p className="mt-1 font-mono text-[22px] font-semibold">
                    {finance.confirmed_count}
                  </p>
                  <p className="font-mono text-[10px] text-[#111111]/65 inline-flex items-center gap-1">
                    <span>View confirmed</span>
                    <ArrowRight className="h-2.5 w-2.5" />
                  </p>
                </button>
                <button
                  type="button"
                  onClick={() =>
                    onNavigate(
                      {
                        adminTab: 'bookings',
                        status: 'PAYMENT_UNCERTAIN',
                        eventSlug: '',
                        q: '',
                        page: 1,
                        bookingId: '',
                        returnTo: 'finance',
                      },
                      true
                    )
                  }
                  className="border border-[#111111] bg-white/75 p-4 text-left hover:bg-white cursor-pointer"
                >
                  <span className="font-eyebrow text-[#891A20]">PAYMENT UNCERTAIN</span>
                  <p className="mt-1 font-mono text-[22px] font-semibold text-[#891A20]">
                    {finance.uncertain_count}
                  </p>
                  <p className="font-mono text-[10px] text-[#891A20] inline-flex items-center gap-1">
                    <span>Investigate uncertain</span>
                    <ArrowRight className="h-2.5 w-2.5" />
                  </p>
                </button>
                <button
                  type="button"
                  onClick={() =>
                    onNavigate(
                      {
                        adminTab: 'bookings',
                        status: 'MANUAL_REVIEW_REQUIRED',
                        eventSlug: '',
                        q: '',
                        page: 1,
                        bookingId: '',
                        returnTo: 'finance',
                      },
                      true
                    )
                  }
                  className="border border-[#111111] bg-white/75 p-4 text-left hover:bg-[#891A20]/10 cursor-pointer"
                >
                  <span className="font-eyebrow text-[#891A20]">MANUAL REVIEW</span>
                  <p className="mt-1 font-mono text-[22px] font-semibold text-[#891A20]">
                    {finance.manual_review_count}
                  </p>
                  <p className="font-mono text-[10px] text-[#891A20] inline-flex items-center gap-1">
                    <span>Investigate queue</span>
                    <ArrowRight className="h-2.5 w-2.5" />
                  </p>
                </button>
              </div>

              <div className="border border-[#111111]/40 bg-white/75 overflow-x-auto">
                <table className="w-full text-left text-[12px]">
                  <thead className="border-b border-[#111111]/30 bg-[#EAE8E1] font-eyebrow">
                    <tr>
                      <th className="p-3">EVENT</th>
                      <th className="p-3">MODE</th>
                      <th className="p-3">FEE</th>
                      <th className="p-3">CONFIRMED</th>
                      <th className="p-3">CAPACITY</th>
                      <th className="p-3">REVENUE</th>
                      <th className="p-3 text-right">LINKS</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#111111]/15">
                    {finance.events.map((ev) => (
                      <tr key={ev.slug}>
                        <td className="p-3 font-medium">
                          {currentUser.is_event_admin ? (
                            <button
                              type="button"
                              onClick={() =>
                                onNavigate(
                                  {
                                    adminTab: 'events',
                                    eventSlug: ev.slug,
                                    bookingId: '',
                                    returnTo: 'finance',
                                  },
                                  true
                                )
                              }
                              className="hover:underline hover:text-[#891A20] cursor-pointer text-left"
                            >
                              {ev.official_name}
                            </button>
                          ) : (
                            ev.official_name
                          )}
                        </td>
                        <td className="p-3 font-mono text-[11px]">{ev.registration_mode}</td>
                        <td className="p-3 font-mono">₹{ev.fee_rupees}</td>
                        <td className="p-3 font-mono">{ev.confirmed_count}</td>
                        <td className="p-3 font-mono">{ev.capacity ?? 'Uncapped'}</td>
                        <td className="p-3 font-mono font-semibold">₹{ev.revenue_rupees}</td>
                        <td className="p-3 text-right">
                          <button
                            type="button"
                            onClick={() =>
                              onNavigate(
                                {
                                  adminTab: 'bookings',
                                  eventSlug: ev.slug,
                                  status: '',
                                  q: '',
                                  page: 1,
                                  bookingId: '',
                                  returnTo: 'finance',
                                },
                                true
                              )
                            }
                            className="border border-[#111111]/35 px-2 py-0.5 font-mono text-[10px] uppercase hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                          >
                            Bookings →
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}

          {!isCoordinatorOnly && canAccessOutboxAndAudit && paymentHealth && (
            <div className="space-y-4 border border-[#111111] bg-[#F3F2EE] p-4 sm:p-5">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#111111]/25 pb-2.5">
                <div>
                  <p className="font-eyebrow text-[#891A20]">
                    OPS &amp; PAYMENT HEALTH MONITORING (ADMIN / FINANCE / TECH)
                  </p>
                  <p className="text-[11.5px] text-[#111111]/70">
                    Read-only financial telemetry · Click any alert, reference chip, or counter to inspect the underlying records.
                  </p>
                </div>
                <span className="font-mono text-[10.5px] text-[#111111]/60">
                  Checked {new Date(paymentHealth.timestamp).toLocaleTimeString()}
                </span>
              </div>

              {paymentHealth.alerts.length > 0 ? (
                <div className="space-y-3">
                  {paymentHealth.alerts.map((alert) => (
                    <EscalationAlertCard
                      key={alert.code}
                      alert={alert}
                      currentTab="finance"
                      onNavigate={(patch) => onNavigate(patch, true)}
                      compact
                    />
                  ))}
                </div>
              ) : (
                <HealthyAlertBanner
                  title="No Active Threshold Alerts"
                  detail="No critical payment, reconciliation, webhook, or outbox threshold alerts active."
                />
              )}

              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 text-[12px]">
                <button
                  type="button"
                  onClick={() => onNavigate({ opsTab: 'attempts' }, false)}
                  className="border border-[#111111]/45 bg-white p-3 text-left hover:border-[#111111] cursor-pointer"
                >
                  <span className="font-eyebrow text-[#111111]/60">AMBIGUOUS ORDERS</span>
                  <p className="mt-1 font-mono text-[18px] font-semibold text-[#891A20]">
                    {paymentHealth.ambiguous_order_attempts}
                  </p>
                </button>
                <button
                  type="button"
                  onClick={() => onNavigate({ opsTab: 'authorized' }, false)}
                  className="border border-[#111111]/45 bg-white p-3 text-left hover:border-[#111111] cursor-pointer"
                >
                  <span className="font-eyebrow text-[#111111]/60">AUTHORIZED UNCAPTURED</span>
                  <p className="mt-1 font-mono text-[18px] font-semibold">
                    {paymentHealth.authorized_payments.count}
                  </p>
                  <p className="font-mono text-[10px] text-[#111111]/65">
                    {paymentHealth.authorized_payments.oldest_age_hours !== null
                      ? `Oldest: ${paymentHealth.authorized_payments.oldest_age_hours}h`
                      : 'None active'}
                  </p>
                </button>
                <button
                  type="button"
                  onClick={() =>
                    onNavigate(
                      {
                        adminTab: 'bookings',
                        status: 'PAYMENT_UNCERTAIN',
                        eventSlug: '',
                        q: '',
                        page: 1,
                        bookingId: '',
                        returnTo: 'finance',
                      },
                      true
                    )
                  }
                  className="border border-[#111111]/45 bg-white p-3 text-left hover:border-[#111111] cursor-pointer"
                >
                  <span className="font-eyebrow text-[#111111]/60">UNCERTAIN &gt;10M</span>
                  <p className="mt-1 font-mono text-[18px] font-semibold">
                    {paymentHealth.stale_uncertain_bookings}
                  </p>
                  <p className="font-mono text-[10px] text-[#111111]/65">
                    Total: {paymentHealth.uncertain_bookings}
                  </p>
                </button>
                <button
                  type="button"
                  onClick={() =>
                    onNavigate({ opsTab: 'financial', finStatus: 'UNRESOLVED' }, false)
                  }
                  className="border border-[#111111]/45 bg-white p-3 text-left hover:border-[#111111] cursor-pointer"
                >
                  <span className="font-eyebrow text-[#111111]/60">UNRESOLVED FIN EVENTS</span>
                  <p className="mt-1 font-mono text-[18px] font-semibold text-[#891A20]">
                    {paymentHealth.unresolved_financial_events}
                  </p>
                </button>
                <button
                  type="button"
                  onClick={() => onNavigate({ opsTab: 'webhooks' }, false)}
                  className="border border-[#111111]/45 bg-white p-3 text-left hover:border-[#111111] cursor-pointer"
                >
                  <span className="font-eyebrow text-[#111111]/60">FAILED WEBHOOKS</span>
                  <p className="mt-1 font-mono text-[18px] font-semibold text-[#891A20]">
                    {paymentHealth.failed_webhooks.total_error_or_unprocessed}
                  </p>
                </button>
                <button
                  type="button"
                  onClick={() => onNavigate({ opsTab: 'runs' }, false)}
                  className="border border-[#111111]/45 bg-white p-3 text-left hover:border-[#111111] cursor-pointer"
                >
                  <span className="font-eyebrow text-[#111111]/60">LAST CLEAN RECONCILE</span>
                  <p className="mt-1 font-mono text-[13px] font-semibold">
                    {formatLastCleanReconcile(paymentHealth.reconciliation.last_successful_run)}
                  </p>
                  <p className="font-mono text-[10px] text-[#111111]/65">
                    {paymentHealth.reconciliation.latest_error_run
                      ? `Errs: ${paymentHealth.reconciliation.latest_error_run.error_count}`
                      : 'No error runs'}
                  </p>
                </button>
              </div>

              <div className="flex flex-wrap gap-2 font-mono text-[10.5px] text-[#111111]/80">
                <button
                  type="button"
                  onClick={() =>
                    onNavigate(
                      { adminTab: 'outbox', outboxStatus: 'PENDING', outboxPage: 1, returnTo: 'finance' },
                      true
                    )
                  }
                  className="underline decoration-[#111111]/30 hover:text-[#891A20] cursor-pointer"
                >
                  OUTBOX PENDING: {paymentHealth.outbox.pending}
                </button>
                <span>·</span>
                <button
                  type="button"
                  onClick={() =>
                    onNavigate(
                      { adminTab: 'outbox', outboxStatus: 'FAILED', outboxPage: 1, returnTo: 'finance' },
                      true
                    )
                  }
                  className="underline decoration-[#111111]/30 hover:text-[#891A20] cursor-pointer"
                >
                  FAILED: {paymentHealth.outbox.failed}
                </button>
                <span>·</span>
                <button
                  type="button"
                  onClick={() =>
                    onNavigate(
                      { adminTab: 'outbox', outboxStatus: 'PROCESSING', outboxPage: 1, returnTo: 'finance' },
                      true
                    )
                  }
                  className="underline decoration-[#111111]/30 hover:text-[#891A20] cursor-pointer"
                >
                  EXPIRED LEASES: {paymentHealth.outbox.expired_leases}
                </button>
                <span>·</span>
                <button
                  type="button"
                  onClick={() =>
                    onNavigate(
                      { adminTab: 'outbox', outboxStatus: 'FAILED', outboxPage: 1, returnTo: 'finance' },
                      true
                    )
                  }
                  className="underline decoration-[#111111]/30 hover:text-[#891A20] cursor-pointer"
                >
                  EXHAUSTED RETRIES: {paymentHealth.outbox.exhausted_max_attempts}
                </button>
              </div>

              <div className="border-t border-[#111111]/20 pt-3 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono">
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={() => onNavigate({ opsTab: 'authorized' }, false)}
                      className={`border px-2.5 py-1 cursor-pointer ${
                        opsInspectorTab === 'authorized'
                          ? 'border-[#111111] bg-[#111111] text-[#F3F2EE]'
                          : 'border-[#111111]/35 bg-white'
                      }`}
                    >
                      Authorized Payments ({authorizedPayments.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => onNavigate({ opsTab: 'attempts' }, false)}
                      className={`border px-2.5 py-1 cursor-pointer ${
                        opsInspectorTab === 'attempts'
                          ? 'border-[#111111] bg-[#111111] text-[#F3F2EE]'
                          : 'border-[#111111]/35 bg-white'
                      }`}
                    >
                      Ambiguous Attempts ({ambiguousAttempts.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => onNavigate({ opsTab: 'financial' }, false)}
                      className={`border px-2.5 py-1 cursor-pointer ${
                        opsInspectorTab === 'financial'
                          ? 'border-[#111111] bg-[#111111] text-[#F3F2EE]'
                          : 'border-[#111111]/35 bg-white'
                      }`}
                    >
                      Financial Events ({financialEvents.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => onNavigate({ opsTab: 'webhooks' }, false)}
                      className={`border px-2.5 py-1 cursor-pointer ${
                        opsInspectorTab === 'webhooks'
                          ? 'border-[#111111] bg-[#111111] text-[#F3F2EE]'
                          : 'border-[#111111]/35 bg-white'
                      }`}
                    >
                      Failed Webhooks ({failedWebhooks.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => onNavigate({ opsTab: 'runs' }, false)}
                      className={`border px-2.5 py-1 cursor-pointer ${
                        opsInspectorTab === 'runs'
                          ? 'border-[#111111] bg-[#111111] text-[#F3F2EE]'
                          : 'border-[#111111]/35 bg-white'
                      }`}
                    >
                      Reconciliation Runs ({reconcileRuns.length})
                    </button>
                  </div>

                  {opsInspectorTab === 'financial' && (
                    <select
                      value={finStatusFilter}
                      onChange={(e) => {
                        setFinEventsPage(1);
                        onNavigate({ finStatus: e.target.value }, false);
                      }}
                      className="border border-[#111111]/35 bg-white px-2 py-1 text-[11px]"
                    >
                      <option value="">All Resolution Statuses</option>
                      <option value="LINKED">LINKED</option>
                      <option value="UNRESOLVED">UNRESOLVED</option>
                      <option value="ACKNOWLEDGED">ACKNOWLEDGED</option>
                    </select>
                  )}

                  {opsInspectorTab === 'webhooks' && (
                    <select
                      value={webhooksStateFilter}
                      onChange={(e) => {
                        setWebhooksPage(1);
                        setWebhooksStateFilter(e.target.value as 'all' | 'active' | 'reviewed');
                      }}
                      className="border border-[#111111]/35 bg-white px-2 py-1 text-[11px]"
                    >
                      <option value="all">All Recorded Errors</option>
                      <option value="active">Active / Unreviewed</option>
                      <option value="reviewed">Reviewed History</option>
                    </select>
                  )}
                </div>

                <div className="border border-[#111111]/30 bg-white overflow-x-auto max-h-[300px] overflow-y-auto text-[11.5px]">
                  {opsInspectorTab === 'authorized' && (
                    <table className="w-full text-left">
                      <thead className="border-b border-[#111111]/20 bg-[#EAE8E1] font-eyebrow">
                        <tr>
                          <th className="p-2.5">REF</th>
                          <th className="p-2.5">PAYMENT / ORDER</th>
                          <th className="p-2.5">AMOUNT</th>
                          <th className="p-2.5">GEN</th>
                          <th className="p-2.5">AGE</th>
                          <th className="p-2.5">CAPTURE WINDOW</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#111111]/10 font-mono">
                        {authorizedPayments.length === 0 ? (
                          <tr>
                            <td colSpan={6} className="p-3 text-[#111111]/60 font-sans">
                              No uncaptured AUTHORIZED payments currently recorded.
                            </td>
                          </tr>
                        ) : (
                          authorizedPayments.map((p) => (
                            <tr key={p.id}>
                              <td className="p-2.5 font-semibold">
                                <button
                                  type="button"
                                  onClick={() =>
                                    openBookingRefDestination(p.booking_id, p.booking_ref, 'finance')
                                  }
                                  className="underline decoration-[#111111]/40 hover:text-[#891A20] cursor-pointer"
                                >
                                  {p.booking_ref}
                                </button>
                              </td>
                              <td className="p-2.5">
                                {p.razorpay_payment_id || '—'} / {p.razorpay_order_id}
                              </td>
                              <td className="p-2.5">₹{p.amount_rupees}</td>
                              <td className="p-2.5">
                                {p.reservation_generation}/{p.booking_generation}
                              </td>
                              <td className="p-2.5">
                                <span className={p.over_12h ? 'text-[#891A20] font-semibold' : ''}>
                                  {p.age_hours}h
                                </span>
                              </td>
                              <td className="p-2.5 font-sans">
                                <span
                                  className={
                                    p.extended_age_48h || p.over_12h
                                      ? 'text-[#891A20] font-semibold'
                                      : 'text-[#111111]/70'
                                  }
                                >
                                  {p.extended_age_48h
                                    ? '48h+ — check Razorpay now'
                                    : p.over_12h
                                      ? '12h+ — verify in Razorpay'
                                      : 'Verify method window in Razorpay'}
                                </span>
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  )}

                  {opsInspectorTab === 'attempts' && (
                    <table className="w-full text-left">
                      <thead className="border-b border-[#111111]/20 bg-[#EAE8E1] font-eyebrow">
                        <tr>
                          <th className="p-2.5">REF</th>
                          <th className="p-2.5">RECEIPT</th>
                          <th className="p-2.5">GEN</th>
                          <th className="p-2.5">RETRIES</th>
                          <th className="p-2.5">CLASSIFICATION</th>
                          <th className="p-2.5">UPDATED</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#111111]/10 font-mono">
                        {ambiguousAttempts.length === 0 ? (
                          <tr>
                            <td colSpan={6} className="p-3 text-[#111111]/60 font-sans">
                              No AMBIGUOUS order creation attempts pending.
                            </td>
                          </tr>
                        ) : (
                          ambiguousAttempts.map((a) => (
                            <tr key={a.id}>
                              <td className="p-2.5 font-semibold">
                                <button
                                  type="button"
                                  onClick={() =>
                                    openBookingRefDestination(a.booking_id, a.booking_ref, 'finance')
                                  }
                                  className="underline decoration-[#111111]/40 hover:text-[#891A20] cursor-pointer"
                                >
                                  {a.booking_ref}
                                </button>
                              </td>
                              <td className="p-2.5">{a.idempotency_key}</td>
                              <td className="p-2.5">{a.reservation_generation}</td>
                              <td className="p-2.5">{a.recovery_attempts}</td>
                              <td className="p-2.5 text-[#891A20]">
                                {a.last_error_classification || a.status}
                              </td>
                              <td className="p-2.5">
                                {new Date(a.updated_at).toLocaleString()}
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  )}

                  {opsInspectorTab === 'financial' && (
                    <table className="w-full text-left">
                      <thead className="border-b border-[#111111]/20 bg-[#EAE8E1] font-eyebrow">
                        <tr>
                          <th className="p-2.5">EVENT</th>
                          <th className="p-2.5">RESOLUTION</th>
                          <th className="p-2.5">REF</th>
                          <th className="p-2.5">ENTITY / PAY ID</th>
                          <th className="p-2.5">SUMMARY</th>
                          <th className="p-2.5 text-right">REVIEW</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#111111]/10 font-mono">
                        {financialEvents.length === 0 ? (
                          <tr>
                            <td colSpan={6} className="p-3 text-[#111111]/60 font-sans">
                              No gateway refund, dispute, or unresolved financial events recorded.
                            </td>
                          </tr>
                        ) : (
                          financialEvents.map((fe) => (
                            <tr key={fe.id}>
                              <td className="p-2.5 font-semibold">{fe.event_type}</td>
                              <td
                                className={`p-2.5 ${
                                  fe.resolution_status === 'UNRESOLVED'
                                    ? 'text-[#891A20] font-semibold'
                                    : ''
                                }`}
                              >
                                {fe.resolution_status}
                              </td>
                              <td className="p-2.5">
                                {fe.booking_ref ? (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      openBookingRefDestination(
                                        fe.booking_id,
                                        fe.booking_ref,
                                        'finance'
                                      )
                                    }
                                    className="underline decoration-[#111111]/40 hover:text-[#891A20] cursor-pointer"
                                  >
                                    {fe.booking_ref}
                                  </button>
                                ) : (
                                  '—'
                                )}
                              </td>
                              <td className="p-2.5">
                                {fe.gateway_entity_id || fe.razorpay_payment_id || '—'}
                              </td>
                              <td className="p-2.5 font-sans">{fe.summary}</td>
                              <td className="p-2.5 text-right">
                                {fe.resolution_status === 'UNRESOLVED' && (
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setAckTarget(fe);
                                      setAckReason('');
                                      setAckError('');
                                    }}
                                    className="border border-[#111111] px-2 py-0.5 text-[10px] uppercase hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                                  >
                                    Acknowledge
                                  </button>
                                )}
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  )}

                  {opsInspectorTab === 'webhooks' && (
                    <table className="w-full text-left">
                      <thead className="border-b border-[#111111]/20 bg-[#EAE8E1] font-eyebrow">
                        <tr>
                          <th className="p-2.5">EVENT TYPE</th>
                          <th className="p-2.5">EVENT ID</th>
                          <th className="p-2.5">PROCESSED</th>
                          <th className="p-2.5">ERROR</th>
                          <th className="p-2.5">RECEIVED</th>
                          <th className="p-2.5 text-right">REVIEW</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#111111]/10 font-mono">
                        {failedWebhooks.length === 0 ? (
                          <tr>
                            <td colSpan={6} className="p-3 text-[#111111]/60 font-sans">
                              No failed or errored webhook deliveries recorded.
                            </td>
                          </tr>
                        ) : (
                          failedWebhooks.map((w) => (
                            <tr key={w.id}>
                              <td className="p-2.5 font-semibold">{w.event_type}</td>
                              <td className="p-2.5">{w.event_id}</td>
                              <td className="p-2.5">{w.processed ? 'YES' : 'NO'}</td>
                              <td className="p-2.5 text-[#891A20] font-sans">
                                <div>{w.processing_error || 'Unprocessed'}</div>
                                {w.reviewed_at && (
                                  <div className="mt-0.5 text-[10.5px] text-emerald-800">
                                    Reviewed {new Date(w.reviewed_at).toLocaleString()}
                                    {w.review_note ? ` — ${w.review_note}` : ''}
                                  </div>
                                )}
                              </td>
                              <td className="p-2.5">
                                {w.received_at ? new Date(w.received_at).toLocaleString() : '—'}
                              </td>
                              <td className="p-2.5 text-right">
                                {w.processed && w.processing_error && !w.reviewed_at ? (
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setWhAckTarget(w);
                                      setWhAckReason('');
                                      setWhAckError('');
                                    }}
                                    className="border border-[#111111] px-2 py-0.5 text-[10px] uppercase hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer whitespace-nowrap"
                                  >
                                    Mark Reviewed
                                  </button>
                                ) : w.reviewed_at ? (
                                  <span className="text-[10px] uppercase text-emerald-800">
                                    Reviewed
                                  </span>
                                ) : (
                                  <span className="text-[10px] uppercase text-[#891A20]">
                                    Unprocessed
                                  </span>
                                )}
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  )}

                  {opsInspectorTab === 'runs' && (
                    <table className="w-full text-left">
                      <thead className="border-b border-[#111111]/20 bg-[#EAE8E1] font-eyebrow">
                        <tr>
                          <th className="p-2.5">STARTED</th>
                          <th className="p-2.5">TRIGGER</th>
                          <th className="p-2.5">STATUS</th>
                          <th className="p-2.5">CHECKED / CONFIRMED</th>
                          <th className="p-2.5">ERRORS</th>
                          <th className="p-2.5">DETAIL</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#111111]/10 font-mono">
                        {reconcileRuns.length === 0 ? (
                          <tr>
                            <td colSpan={6} className="p-3 text-[#111111]/60 font-sans">
                              No reconciliation runs recorded yet.
                            </td>
                          </tr>
                        ) : (
                          reconcileRuns.map((r) => (
                            <tr
                              key={r.id}
                              className={
                                routeState.runId && r.id === routeState.runId
                                  ? 'bg-[#891A20]/10'
                                  : ''
                              }
                            >
                              <td className="p-2.5">
                                {r.started_at ? new Date(r.started_at).toLocaleString() : '—'}
                              </td>
                              <td className="p-2.5">{r.trigger}</td>
                              <td
                                className={`p-2.5 ${
                                  r.status === 'FAILED' ? 'text-[#891A20] font-semibold' : ''
                                }`}
                              >
                                {r.status}
                              </td>
                              <td className="p-2.5">
                                {r.checked_count} / {r.confirmed_count}
                              </td>
                              <td className="p-2.5">{r.error_count}</td>
                              <td className="p-2.5 font-sans">
                                {r.last_error || r.error_classifications.join(', ') || 'OK'}
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  )}
                </div>

                {opsInspectorTab !== 'authorized' && (() => {
                  const pager =
                    opsInspectorTab === 'attempts'
                      ? { page: attemptsPage, total: attemptsTotal, setPage: setAttemptsPage }
                      : opsInspectorTab === 'financial'
                        ? { page: finEventsPage, total: finEventsTotal, setPage: setFinEventsPage }
                        : opsInspectorTab === 'webhooks'
                          ? { page: webhooksPage, total: webhooksTotal, setPage: setWebhooksPage }
                          : { page: runsPage, total: runsTotal, setPage: setRunsPage };
                  const pageCount = Math.max(1, Math.ceil(pager.total / 25));
                  if (pager.total <= 25 && pager.page === 1) return null;
                  return (
                    <div className="flex items-center justify-between pt-1 text-[11px] font-mono">
                      <span className="text-[#111111]/65">
                        Page {pager.page} of {pageCount} · {pager.total} total
                      </span>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          disabled={busy || pager.page <= 1}
                          onClick={() => pager.setPage((p) => Math.max(1, p - 1))}
                          className="border border-[#111111]/35 px-2.5 py-1 disabled:opacity-40 cursor-pointer"
                        >
                          Prev
                        </button>
                        <button
                          type="button"
                          disabled={busy || pager.page >= pageCount}
                          onClick={() => pager.setPage((p) => p + 1)}
                          className="border border-[#111111]/35 px-2.5 py-1 disabled:opacity-40 cursor-pointer"
                        >
                          Next
                        </button>
                      </div>
                    </div>
                  );
                })()}
              </div>
            </div>
          )}
        </div>
      )}

      {tab === 'roles' && (
        <div className="space-y-4">
          {routeState.returnTo && routeState.returnTo !== 'roles' && (
            <div className="border border-[#111111]/30 bg-white px-4 py-2">
              <button
                type="button"
                onClick={() =>
                  onNavigate(
                    {
                      adminTab: routeState.returnTo || 'overview',
                      bookingId: '',
                      returnTo: '',
                    },
                    true
                  )
                }
                className="inline-flex items-center gap-1.5 font-mono text-[10.5px] uppercase tracking-wider text-[#111111] hover:text-[#891A20] cursor-pointer"
              >
                <ArrowLeft className="h-3 w-3" />
                <span>Return to {TAB_LABELS[routeState.returnTo]}</span>
              </button>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <Users className="h-4 w-4 text-[#891A20]" />
              <span className="font-eyebrow text-[#111111]">
                ROLE-BASED ACCESS CONTROL (SUPER / TECH ADMIN) · {usersTotal} USER(S)
              </span>
            </div>
            <div className="flex items-center gap-2">
              <input
                type="text"
                value={userSearch}
                onChange={(e) => setUserSearch(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    setUsersPage(1);
                    onNavigate({ q: userSearch.trim() }, false);
                    void loadUsers(userSearch.trim(), 1);
                  }
                }}
                placeholder="Search email or name..."
                className="border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[12px]"
              />
              <button
                type="button"
                onClick={() => {
                  setUsersPage(1);
                  onNavigate({ q: userSearch.trim() }, false);
                  void loadUsers(userSearch.trim(), 1);
                }}
                className="bg-[#111111] px-3 py-1.5 text-[12px] text-[#F3F2EE] cursor-pointer"
              >
                Search
              </button>
            </div>
          </div>

          <div className="border border-[#111111]/40 bg-white/75 overflow-x-auto">
            <table className="w-full text-left text-[12px]">
              <thead className="border-b border-[#111111]/30 bg-[#EAE8E1] font-eyebrow">
                <tr>
                  <th className="p-3">EMAIL</th>
                  <th className="p-3">NAME</th>
                  <th className="p-3">VERIFIED</th>
                  <th className="p-3">ASSIGNED ROLE</th>
                  <th className="p-3">COORDINATED EVENTS</th>
                  <th className="p-3 text-right">ACTIVITY</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#111111]/15">
                {users.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="p-4 text-center text-[#111111]/60">
                      {busy ? 'Loading users...' : 'No users match your search.'}
                    </td>
                  </tr>
                ) : (
                  users.map((u) => (
                    <tr key={u.id}>
                      <td className="p-3 font-mono">{u.email}</td>
                      <td className="p-3">{u.full_name || '—'}</td>
                      <td className="p-3 font-mono">{u.is_verified ? 'YES' : 'NO'}</td>
                      <td className="p-3">
                        <select
                          value={u.role}
                          disabled={busy || roleBusy}
                          onChange={(e) => handleRoleChangeRequest(u, e.target.value)}
                          className="border border-[#111111]/35 bg-white px-2.5 py-1 font-mono text-[11.5px]"
                        >
                          {ROLE_OPTIONS.map((r) => (
                            <option key={r} value={r}>
                              {r}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td className="p-3">
                        {u.coordinated_events && u.coordinated_events.length > 0 ? (
                          <div className="flex flex-wrap gap-1">
                            {u.coordinated_events.map((cev) => (
                              <button
                                key={cev.slug}
                                type="button"
                                onClick={() =>
                                  onNavigate(
                                    {
                                      adminTab: 'events',
                                      eventSlug: cev.slug,
                                      bookingId: '',
                                      returnTo: 'roles',
                                    },
                                    true
                                  )
                                }
                                className="border border-[#111111]/35 bg-[#F3F2EE] px-2 py-0.5 font-mono text-[10px] hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                              >
                                {cev.official_name}
                              </button>
                            ))}
                          </div>
                        ) : (
                          <span className="font-mono text-[10px] text-[#111111]/55">—</span>
                        )}
                      </td>
                      <td className="p-3 text-right">
                        {canAccessOutboxAndAudit && (
                          <button
                            type="button"
                            onClick={() =>
                              onNavigate(
                                {
                                  adminTab: 'outbox',
                                  auditQ: u.email,
                                  bookingId: '',
                                  returnTo: 'roles',
                                },
                                true
                              )
                            }
                            className="border border-[#111111]/35 px-2 py-0.5 font-mono text-[10px] uppercase hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                          >
                            Audit Log →
                          </button>
                        )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
          {usersTotal > 25 && (
            <div className="flex items-center justify-between text-[11px] font-mono">
              <span className="text-[#111111]/65">
                Page {usersPage} of {Math.max(1, Math.ceil(usersTotal / 25))} · {usersTotal} total
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={busy || usersPage <= 1}
                  onClick={() => setUsersPage((p) => Math.max(1, p - 1))}
                  className="border border-[#111111]/35 px-2.5 py-1 disabled:opacity-40 cursor-pointer"
                >
                  Prev
                </button>
                <button
                  type="button"
                  disabled={busy || usersPage >= Math.ceil(usersTotal / 25)}
                  onClick={() => setUsersPage((p) => p + 1)}
                  className="border border-[#111111]/35 px-2.5 py-1 disabled:opacity-40 cursor-pointer"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {tab === 'outbox' && (
        <div className="space-y-4">
          {routeState.returnTo && routeState.returnTo !== 'outbox' && (
            <div className="border border-[#111111]/30 bg-white px-4 py-2">
              <button
                type="button"
                onClick={() =>
                  onNavigate(
                    {
                      adminTab: routeState.returnTo || 'overview',
                      bookingId: '',
                      returnTo: '',
                    },
                    true
                  )
                }
                className="inline-flex items-center gap-1.5 font-mono text-[10.5px] uppercase tracking-wider text-[#111111] hover:text-[#891A20] cursor-pointer"
              >
                <ArrowLeft className="h-3 w-3" />
                <span>Return to {TAB_LABELS[routeState.returnTo]}</span>
              </button>
            </div>
          )}

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <div className="border border-[#111111]/40 bg-white/75 p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Mail className="h-4 w-4 text-[#891A20]" />
                  <span className="font-eyebrow">
                    TRANSACTIONAL EMAIL OUTBOX ({outboxTotal})
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <select
                    value={outboxStatusFilter}
                    onChange={(e) => {
                      onNavigate({ outboxStatus: e.target.value, outboxPage: 1 }, false);
                    }}
                    className="border border-[#111111]/35 bg-white px-2 py-1 text-[11px]"
                  >
                    <option value="">All Statuses</option>
                    <option value="PENDING">PENDING</option>
                    <option value="PROCESSING">PROCESSING</option>
                    <option value="SENT">SENT</option>
                    <option value="FAILED">FAILED</option>
                    <option value="EXPIRED">EXPIRED</option>
                  </select>
                  {currentUser.is_super_or_tech_admin && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={handleFlushOutbox}
                      className="bg-[#111111] px-3 py-1 text-[11px] font-medium text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
                    >
                      Flush Pending
                    </button>
                  )}
                </div>
              </div>
              {outboxCounts && (
                <div className="flex flex-wrap gap-1.5 font-mono text-[10px] text-[#111111]/75 border-b border-[#111111]/15 pb-2">
                  {(
                    [
                      ['PENDING', outboxCounts.pending],
                      ['PROCESSING', outboxCounts.processing],
                      ['SENT', outboxCounts.sent],
                      ['FAILED', outboxCounts.failed],
                      ['EXPIRED', outboxCounts.expired],
                    ] as const
                  ).map(([st, cnt]) => (
                    <button
                      key={st}
                      type="button"
                      onClick={() =>
                        onNavigate(
                          {
                            outboxStatus: outboxStatusFilter === st ? '' : st,
                            outboxPage: 1,
                          },
                          false
                        )
                      }
                      className={`border px-1.5 py-0.5 cursor-pointer ${
                        outboxStatusFilter === st
                          ? 'border-[#111111] bg-[#111111] text-[#F3F2EE]'
                          : 'border-[#111111]/25 bg-[#F3F2EE] hover:border-[#111111]'
                      }`}
                    >
                      {st}: {cnt}
                    </button>
                  ))}
                  {paymentHealth && (
                    <>
                      <span
                        className={
                          paymentHealth.outbox.expired_leases > 0
                            ? 'text-amber-800 font-semibold self-center ml-1'
                            : 'self-center ml-1'
                        }
                      >
                        · EXPIRED LEASES: {paymentHealth.outbox.expired_leases}
                      </span>
                      <span
                        className={
                          paymentHealth.outbox.exhausted_max_attempts > 0
                            ? 'text-[#891A20] font-semibold self-center'
                            : 'self-center'
                        }
                      >
                        · EXHAUSTED: {paymentHealth.outbox.exhausted_max_attempts}
                      </span>
                    </>
                  )}
                </div>
              )}
              <div className="divide-y divide-[#111111]/15 max-h-[420px] overflow-y-auto">
                {outbox.length === 0 ? (
                  <p className="py-4 text-center text-[11.5px] text-[#111111]/60">
                    No outbox emails match this status.
                  </p>
                ) : (
                  outbox.map((item) => (
                    <div key={item.id} className="py-2 text-[11.5px]">
                      <div className="flex items-center justify-between font-mono">
                        <span className="font-semibold">{item.template_key}</span>
                        <span
                          className={item.status === 'SENT' ? 'text-[#111111]' : 'text-[#891A20]'}
                        >
                          {item.status} ({item.attempts})
                        </span>
                      </div>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="text-[#111111]/75">{item.recipient_email}</p>
                        {item.booking_ref && (
                          <button
                            type="button"
                            onClick={() =>
                              openBookingRefDestination(null, item.booking_ref, 'outbox')
                            }
                            className="font-mono text-[10px] underline decoration-[#111111]/40 hover:text-[#891A20] cursor-pointer"
                          >
                            {item.booking_ref} →
                          </button>
                        )}
                      </div>
                      {item.last_error && (
                        <p className="text-[#891A20] truncate">{item.last_error}</p>
                      )}
                    </div>
                  ))
                )}
              </div>
              <div className="flex items-center justify-between pt-2 border-t border-[#111111]/15 font-mono text-[11px]">
                <span>
                  Page {outboxPage} · {outboxTotal} total
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={busy || !outboxHasPrev}
                    onClick={() =>
                      onNavigate({ outboxPage: Math.max(1, outboxPage - 1) }, false)
                    }
                    className="border border-[#111111]/40 px-2.5 py-0.5 disabled:opacity-40 cursor-pointer"
                  >
                    Prev
                  </button>
                  <button
                    type="button"
                    disabled={busy || !outboxHasNext}
                    onClick={() => onNavigate({ outboxPage: outboxPage + 1 }, false)}
                    className="border border-[#111111]/40 px-2.5 py-0.5 disabled:opacity-40 cursor-pointer"
                  >
                    Next
                  </button>
                </div>
              </div>
            </div>

            <div className="border border-[#111111]/40 bg-white/75 p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Shield className="h-4 w-4 text-[#891A20]" />
                  <span className="font-eyebrow">
                    RECENT IMMUTABLE AUDIT LOGS ({audits.length})
                  </span>
                </div>
                <div className="flex items-center gap-1.5">
                  <input
                    type="text"
                    value={auditSearchDraft}
                    onChange={(e) => setAuditSearchDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        e.preventDefault();
                        onNavigate({ auditQ: auditSearchDraft.trim() }, false);
                      }
                    }}
                    placeholder="Filter action, actor, id..."
                    className="border border-[#111111]/35 bg-white px-2 py-1 text-[11px]"
                  />
                  <button
                    type="button"
                    onClick={() => onNavigate({ auditQ: auditSearchDraft.trim() }, false)}
                    className="bg-[#111111] px-2.5 py-1 text-[11px] text-[#F3F2EE] cursor-pointer"
                  >
                    Filter
                  </button>
                  {routeState.auditQ && (
                    <button
                      type="button"
                      onClick={() => {
                        setAuditSearchDraft('');
                        onNavigate({ auditQ: '' }, false);
                      }}
                      className="border border-[#111111]/35 px-2 py-1 text-[10px] font-mono cursor-pointer"
                    >
                      Clear
                    </button>
                  )}
                </div>
              </div>
              <div className="divide-y divide-[#111111]/15 max-h-[420px] overflow-y-auto">
                {audits.length === 0 ? (
                  <p className="py-4 text-center text-[11.5px] text-[#111111]/60">
                    No audit log entries match this filter.
                  </p>
                ) : (
                  audits.map((log) => (
                    <div key={log.id} className="py-2 text-[11.5px]">
                      <div className="flex items-center justify-between font-mono">
                        <span className="font-semibold">{log.action}</span>
                        {log.target_type === 'Booking' && log.target_id ? (
                          <button
                            type="button"
                            onClick={() =>
                              openBookingRefDestination(log.target_id, '', 'outbox')
                            }
                            className="text-[#891A20] underline cursor-pointer"
                          >
                            {log.target_type}:{log.target_id.slice(0, 8)} →
                          </button>
                        ) : (
                          <span className="text-[#111111]/55">
                            {log.target_type}:{log.target_id.slice(0, 8)}
                          </span>
                        )}
                      </div>
                      <p className="text-[#111111]/75">
                        {log.actor_email || 'System'} {log.reason ? `· ${log.reason}` : ''}
                      </p>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      <ConfirmDialog
        isOpen={Boolean(pendingRoleChange)}
        title="CHANGE USER ROLE?"
        description={
          pendingRoleChange
            ? `User: ${pendingRoleChange.user.email}${
                pendingRoleChange.user.full_name
                  ? ` (${pendingRoleChange.user.full_name})`
                  : ''
              }\nCurrent role: ${pendingRoleChange.currentRole}\nNew role: ${
                pendingRoleChange.nextRole
              }\n\nPermission implication: ${
                ROLE_IMPLICATIONS[pendingRoleChange.nextRole] ||
                'Updates administrative access.'
              }\n\nAre you sure you want to apply this change?`
            : ''
        }
        confirmLabel="Confirm Role Change"
        variant={
          pendingRoleChange?.nextRole === 'SUPER_ADMIN' ||
          pendingRoleChange?.nextRole === 'TECH_ADMIN'
            ? 'danger'
            : 'primary'
        }
        loading={roleBusy}
        error={roleError}
        onConfirm={handleConfirmRoleChange}
        onCancel={() => {
          if (!roleBusy) {
            setPendingRoleChange(null);
            setRoleError('');
          }
        }}
      />

      <ConfirmDialog
        isOpen={Boolean(ackTarget)}
        title="Acknowledge Financial Event Review"
        description={
          ackTarget
            ? `Mark ${ackTarget.event_type} (${ackTarget.external_event_id}) as ACKNOWLEDGED in the audit ledger? This does not refund, cancel, or confirm any booking.`
            : ''
        }
        confirmLabel="Mark Acknowledged"
        variant="primary"
        loading={ackBusy}
        error={ackError}
        reasonLabel="Investigation / review note (required)"
        reasonPlaceholder="e.g. Verified settlement mismatch with Razorpay support ref #..."
        reasonValue={ackReason}
        reasonRequired
        onReasonChange={setAckReason}
        onConfirm={() => void handleConfirmAck()}
        onCancel={() => {
          if (!ackBusy) {
            setAckTarget(null);
            setAckReason('');
            setAckError('');
          }
        }}
      />

      <ConfirmDialog
        isOpen={Boolean(whAckTarget)}
        title="Mark Handled Webhook Error Reviewed"
        description={
          whAckTarget
            ? `Mark handled webhook ${whAckTarget.event_type} (${whAckTarget.event_id}) as reviewed? This preserves the original webhook record and error permanently and never retries or reprocesses the webhook. Any unresolved FinancialEvent or MANUAL_REVIEW_REQUIRED booking stays active.`
            : ''
        }
        confirmLabel="Mark Reviewed"
        variant="primary"
        loading={whAckBusy}
        error={whAckError}
        reasonLabel="Review note (required)"
        reasonPlaceholder="e.g. Confirmed rejected mismatch is linked to unresolved FinancialEvent and escalated to finance..."
        reasonValue={whAckReason}
        reasonRequired
        onReasonChange={setWhAckReason}
        onConfirm={() => void handleConfirmWebhookAck()}
        onCancel={() => {
          if (!whAckBusy) {
            setWhAckTarget(null);
            setWhAckReason('');
            setWhAckError('');
          }
        }}
      />
    </div>
  );
};
