import React, { useCallback, useEffect, useState } from 'react';
import { Download, Mail, RefreshCw, RotateCcw, Shield, Users } from 'lucide-react';
import type {
  AuditLogItem,
  AuthUser,
  BookingRecord,
  EmailOutboxItem,
  FestivalEvent,
  FinanceSummaryResponse,
} from '../../types/api';
import {
  fetchAdminBookings,
  fetchAdminUsers,
  fetchAuditLogs,
  fetchFinanceSummary,
  fetchOutboxItems,
  flushOutboxItems,
  getAdminBookingsCsvUrl,
  reconcileAdminPayments,
  refundAdminBooking,
  updateUserRole,
} from '../../lib/api-client';
import { ConfirmDialog } from '../../components/ConfirmDialog';

export type OperationsTab = 'bookings' | 'finance' | 'roles' | 'outbox';

interface AdminOperationsPanelProps {
  tab: OperationsTab;
  currentUser: AuthUser;
  events: FestivalEvent[];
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
  PARTICIPANT: 'Standard attendee access: browse events, create bookings, pay fees, and view own QR tickets.',
  VOLUNTEER: 'Gate operations access: opens Volunteer QR Check-In scanner to admit or inspect event passes.',
  EVENT_COORDINATOR: 'Scoped event organizer access: edits assigned events and views bookings/CSV for assigned events only.',
  FINANCE_ADMIN: 'Financial operations access: views ledger, reconciles Razorpay orders, and issues refunds.',
  TECH_ADMIN: 'Technical operations access: manages all events, coordinator assignments, email outbox, and user roles.',
  SUPER_ADMIN: 'Full platform access: unrestricted access to all events, bookings, refunds, outbox, audit logs, and RBAC.',
};

export const AdminOperationsPanel: React.FC<AdminOperationsPanelProps> = ({
  tab,
  currentUser,
  events,
}) => {
  const [bookings, setBookings] = useState<BookingRecord[]>([]);
  const [eventFilter, setEventFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [searchQ, setSearchQ] = useState('');

  const [finance, setFinance] = useState<FinanceSummaryResponse | null>(null);
  const [users, setUsers] = useState<AuthUser[]>([]);
  const [userSearch, setUserSearch] = useState('');
  const [outbox, setOutbox] = useState<EmailOutboxItem[]>([]);
  const [audits, setAudits] = useState<AuditLogItem[]>([]);

  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ type: 'ok' | 'err'; msg: string } | null>(null);
  const [refundTarget, setRefundTarget] = useState<BookingRecord | null>(null);
  const [refundReason, setRefundReason] = useState('');
  const [refundBusy, setRefundBusy] = useState(false);
  const [refundError, setRefundError] = useState('');
  const [pendingRoleChange, setPendingRoleChange] = useState<{
    user: AuthUser;
    currentRole: string;
    nextRole: string;
  } | null>(null);
  const [roleBusy, setRoleBusy] = useState(false);
  const [roleError, setRoleError] = useState('');

  const loadBookings = useCallback(async () => {
    setBusy(true);
    try {
      const list = await fetchAdminBookings({
        event_slug: eventFilter || undefined,
        status: statusFilter || undefined,
        q: searchQ || undefined,
      });
      setBookings(list);
    } catch (err) {
      setFeedback({ type: 'err', msg: err instanceof Error ? err.message : 'Failed to load bookings.' });
    } finally {
      setBusy(false);
    }
  }, [eventFilter, statusFilter, searchQ]);

  const loadFinance = useCallback(async () => {
    setBusy(true);
    try {
      setFinance(await fetchFinanceSummary());
    } catch (err) {
      setFeedback({ type: 'err', msg: err instanceof Error ? err.message : 'Failed to load finance summary.' });
    } finally {
      setBusy(false);
    }
  }, []);

  const loadUsers = useCallback(async () => {
    if (!currentUser.is_super_or_tech_admin) return;
    setBusy(true);
    try {
      setUsers(await fetchAdminUsers(userSearch));
    } catch (err) {
      setFeedback({ type: 'err', msg: err instanceof Error ? err.message : 'Failed to load users.' });
    } finally {
      setBusy(false);
    }
  }, [currentUser.is_super_or_tech_admin, userSearch]);

  const loadOutboxAndAudit = useCallback(async () => {
    setBusy(true);
    try {
      const [ob, au] = await Promise.all([fetchOutboxItems(), fetchAuditLogs()]);
      setOutbox(ob);
      setAudits(au);
    } catch (err) {
      setFeedback({ type: 'err', msg: err instanceof Error ? err.message : 'Failed to load logs.' });
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    setFeedback(null);
    if (tab === 'bookings') loadBookings();
    else if (tab === 'finance') loadFinance();
    else if (tab === 'roles') loadUsers();
    else if (tab === 'outbox') loadOutboxAndAudit();
  }, [tab, loadBookings, loadFinance, loadUsers, loadOutboxAndAudit]);

  const handleRefundRequest = (booking: BookingRecord) => {
    setRefundReason('');
    setRefundError('');
    setRefundTarget(booking);
  };

  const handleConfirmRefund = async () => {
    if (!refundTarget) return;
    const cleanReason = refundReason.trim();
    if (cleanReason.length < 3) {
      setRefundError('Enter a refund reason of at least 3 characters.');
      return;
    }
    setRefundBusy(true);
    setRefundError('');
    setFeedback(null);
    try {
      await refundAdminBooking(refundTarget.id, cleanReason);
      const ref = refundTarget.booking_ref;
      setRefundTarget(null);
      setRefundReason('');
      setFeedback({ type: 'ok', msg: `Refund processed & ticket revoked for ${ref}.` });
      await loadBookings();
    } catch (err) {
      setRefundError(err instanceof Error ? err.message : 'Refund failed.');
    } finally {
      setRefundBusy(false);
    }
  };

  const handleReconcile = async () => {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await reconcileAdminPayments(5);
      setFeedback({
        type: 'ok',
        msg: `Reconciled ${res.checked} order(s): ${res.confirmed} confirmed, ${res.expired} expired, ${res.refund_pending} conflict(s).`,
      });
      await loadFinance();
    } catch (err) {
      setFeedback({ type: 'err', msg: err instanceof Error ? err.message : 'Reconciliation failed.' });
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

  const handleFlushOutbox = async () => {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await flushOutboxItems();
      setFeedback({ type: 'ok', msg: `Flushed ${res.checked} queued email(s): ${res.sent} sent, ${res.failed} failed.` });
      await loadOutboxAndAudit();
    } catch (err) {
      setFeedback({ type: 'err', msg: err instanceof Error ? err.message : 'Outbox flush failed.' });
    } finally {
      setBusy(false);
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
          <div className="flex flex-wrap items-end justify-between gap-3 border border-[#111111]/40 bg-white/70 p-4">
            <div className="flex flex-wrap items-end gap-3">
              <div>
                <label className="block font-eyebrow text-[#111111]/65 mb-1">EVENT</label>
                <select
                  value={eventFilter}
                  onChange={(e) => setEventFilter(e.target.value)}
                  className="border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[12px]"
                >
                  <option value="">All Events</option>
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
                  onChange={(e) => setStatusFilter(e.target.value)}
                  className="border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[12px]"
                >
                  <option value="">All Statuses</option>
                  <option value="CONFIRMED">CONFIRMED</option>
                  <option value="PENDING_PAYMENT">PENDING_PAYMENT</option>
                  <option value="REFUND_PENDING">REFUND_PENDING</option>
                  <option value="REFUNDED">REFUNDED</option>
                  <option value="PAYMENT_FAILED">PAYMENT_FAILED</option>
                  <option value="CANCELLED">CANCELLED</option>
                  <option value="EXPIRED">EXPIRED</option>
                </select>
              </div>
              <div>
                <label className="block font-eyebrow text-[#111111]/65 mb-1">SEARCH</label>
                <input
                  type="text"
                  value={searchQ}
                  onChange={(e) => setSearchQ(e.target.value)}
                  placeholder="Ref, team, email..."
                  className="border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[12px]"
                />
              </div>
              <button
                type="button"
                onClick={loadBookings}
                className="bg-[#111111] px-3 py-1.5 text-[12px] text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
              >
                Filter
              </button>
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
                  <th className="p-3 text-right">ACTIONS</th>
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
                  bookings.map((b) => (
                    <tr key={b.id}>
                      <td className="p-3 font-mono font-medium">{b.booking_ref}</td>
                      <td className="p-3">{b.event.official_name}</td>
                      <td className="p-3 font-mono text-[11px]">{b.status}</td>
                      <td className="p-3">
                        <p className="font-medium">
                          {b.team_name || b.members[0]?.full_name}
                        </p>
                        <p className="text-[11px] text-[#111111]/65">
                          <span className="font-mono text-[9.5px] text-[#891A20] uppercase mr-1">
                            TEAM LEADER:
                          </span>
                          {b.members.find((m) => m.is_leader)?.full_name || b.members[0]?.full_name} (
                          {b.members.find((m) => m.is_leader)?.year_of_study || 'Year N/A'})
                        </p>
                        <p className="text-[11px] text-[#111111]/55">
                          {b.members.find((m) => m.is_leader)?.email || b.members[0]?.email}
                        </p>
                      </td>
                      <td className="p-3 font-mono">
                        <span>{b.members.length}</span>
                        <div className="font-sans text-[10px] text-[#111111]/60 max-w-[160px] truncate">
                          {b.members
                            .map((m) => `${m.full_name}${m.year_of_study ? ` (${m.year_of_study})` : ''}`)
                            .join(', ')}
                        </div>
                      </td>
                      <td className="p-3 font-mono">₹{b.amount_rupees}</td>
                      <td className="p-3 font-mono text-[11px]">
                        {b.ticket ? `${b.ticket.ticket_code} (${b.ticket.status})` : '—'}
                      </td>
                      <td className="p-3 text-right">
                        {currentUser.is_finance_admin &&
                          (b.status === 'CONFIRMED' || b.status === 'REFUND_PENDING') && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => handleRefundRequest(b)}
                              className="inline-flex items-center gap-1 border border-[#891A20] px-2.5 py-1 text-[11px] font-medium text-[#891A20] hover:bg-[#891A20] hover:text-[#F3F2EE] cursor-pointer"
                            >
                              <RotateCcw className="h-3 w-3" />
                              <span>Refund</span>
                            </button>
                          )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'finance' && (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="font-eyebrow text-[#111111]/70">POSTGRESQL AUTHORITATIVE LEDGER</p>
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
                className="border border-[#111111]/40 p-1.5 hover:border-[#111111] cursor-pointer"
              >
                <RefreshCw className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          {finance && (
            <>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
                <div className="border border-[#111111] bg-white/75 p-4">
                  <span className="font-eyebrow text-[#111111]/60">CONFIRMED REVENUE</span>
                  <p className="mt-1 font-mono text-[22px] font-semibold">
                    ₹{finance.total_revenue_rupees}
                  </p>
                </div>
                <div className="border border-[#111111] bg-white/75 p-4">
                  <span className="font-eyebrow text-[#111111]/60">CONFIRMED SLOTS</span>
                  <p className="mt-1 font-mono text-[22px] font-semibold">{finance.confirmed_count}</p>
                </div>
                <div className="border border-[#111111] bg-white/75 p-4">
                  <span className="font-eyebrow text-[#891A20]">REFUND PENDING</span>
                  <p className="mt-1 font-mono text-[22px] font-semibold text-[#891A20]">
                    {finance.refund_pending_count}
                  </p>
                </div>
                <div className="border border-[#111111] bg-white/75 p-4">
                  <span className="font-eyebrow text-[#111111]/60">REFUNDED</span>
                  <p className="mt-1 font-mono text-[22px] font-semibold">{finance.refunded_count}</p>
                </div>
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
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#111111]/15">
                    {finance.events.map((ev) => (
                      <tr key={ev.slug}>
                        <td className="p-3 font-medium">{ev.official_name}</td>
                        <td className="p-3 font-mono text-[11px]">{ev.registration_mode}</td>
                        <td className="p-3 font-mono">₹{ev.fee_rupees}</td>
                        <td className="p-3 font-mono">{ev.confirmed_count}</td>
                        <td className="p-3 font-mono">{ev.capacity ?? 'Uncapped'}</td>
                        <td className="p-3 font-mono font-semibold">₹{ev.revenue_rupees}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      )}

      {tab === 'roles' && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <Users className="h-4 w-4 text-[#891A20]" />
              <span className="font-eyebrow text-[#111111]">
                ROLE-BASED ACCESS CONTROL (SUPER / TECH ADMIN)
              </span>
            </div>
            <div className="flex items-center gap-2">
              <input
                type="text"
                value={userSearch}
                onChange={(e) => setUserSearch(e.target.value)}
                placeholder="Search email or name..."
                className="border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[12px]"
              />
              <button
                type="button"
                onClick={loadUsers}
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
                </tr>
              </thead>
              <tbody className="divide-y divide-[#111111]/15">
                {users.map((u) => (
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
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'outbox' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="border border-[#111111]/40 bg-white/75 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Mail className="h-4 w-4 text-[#891A20]" />
                <span className="font-eyebrow">TRANSACTIONAL EMAIL OUTBOX</span>
              </div>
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
            <div className="divide-y divide-[#111111]/15 max-h-[420px] overflow-y-auto">
              {outbox.map((item) => (
                <div key={item.id} className="py-2 text-[11.5px]">
                  <div className="flex items-center justify-between font-mono">
                    <span className="font-semibold">{item.template_key}</span>
                    <span className={item.status === 'SENT' ? 'text-[#111111]' : 'text-[#891A20]'}>
                      {item.status} ({item.attempts})
                    </span>
                  </div>
                  <p className="text-[#111111]/75">{item.recipient_email}</p>
                  {item.last_error && <p className="text-[#891A20] truncate">{item.last_error}</p>}
                </div>
              ))}
            </div>
          </div>

          <div className="border border-[#111111]/40 bg-white/75 p-4 space-y-3">
            <div className="flex items-center gap-2">
              <Shield className="h-4 w-4 text-[#891A20]" />
              <span className="font-eyebrow">RECENT IMMUTABLE AUDIT LOGS</span>
            </div>
            <div className="divide-y divide-[#111111]/15 max-h-[420px] overflow-y-auto">
              {audits.map((log) => (
                <div key={log.id} className="py-2 text-[11.5px]">
                  <div className="flex items-center justify-between font-mono">
                    <span className="font-semibold">{log.action}</span>
                    <span className="text-[#111111]/55">
                      {log.target_type}:{log.target_id.slice(0, 8)}
                    </span>
                  </div>
                  <p className="text-[#111111]/75">
                    {log.actor_email || 'System'} {log.reason ? `· ${log.reason}` : ''}
                  </p>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      <ConfirmDialog
        isOpen={Boolean(refundTarget)}
        title="Process Booking Refund?"
        description={
          refundTarget
            ? `This initiates a gateway refund of ₹${refundTarget.amount_rupees} for ${refundTarget.booking_ref} (${refundTarget.event.official_name}), revokes its QR ticket, and emails the participant.`
            : ''
        }
        confirmLabel="Issue Refund"
        variant="danger"
        loading={refundBusy}
        error={refundError}
        reasonLabel="MANDATORY REFUND REASON"
        reasonPlaceholder="e.g., Duplicate payment or organizer cancellation"
        reasonValue={refundReason}
        reasonRequired
        onReasonChange={setRefundReason}
        onConfirm={handleConfirmRefund}
        onCancel={() => {
          if (!refundBusy) {
            setRefundTarget(null);
            setRefundError('');
          }
        }}
      />

      <ConfirmDialog
        isOpen={Boolean(pendingRoleChange)}
        title="CHANGE USER ROLE?"
        description={
          pendingRoleChange
            ? `User: ${pendingRoleChange.user.email}${pendingRoleChange.user.full_name ? ` (${pendingRoleChange.user.full_name})` : ''}\nCurrent role: ${pendingRoleChange.currentRole}\nNew role: ${pendingRoleChange.nextRole}\n\nPermission implication: ${ROLE_IMPLICATIONS[pendingRoleChange.nextRole] || 'Updates administrative access.'}\n\nAre you sure you want to apply this change?`
            : ''
        }
        confirmLabel="Confirm Role Change"
        variant={pendingRoleChange?.nextRole === 'SUPER_ADMIN' || pendingRoleChange?.nextRole === 'TECH_ADMIN' ? 'danger' : 'primary'}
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
    </div>
  );
};