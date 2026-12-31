import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Clock,
  CreditCard,
  FileText,
  Mail,
  QrCode,
  RefreshCw,
  ShieldAlert,
  Users,
} from 'lucide-react';
import type { AuthUser, BookingInvestigationResponse, FinancialEventRecord } from '../../types/api';
import {
  acknowledgeFinancialEvent,
  fetchAdminBookingInvestigation,
  postAdminBookingInvestigationNote,
  revokeAdminTicket,
} from '../../lib/api-client';
import { ConfirmDialog } from '../../components/ConfirmDialog';
import type { AdminRouteState } from './adminNavigation';

interface BookingInvestigationPanelProps {
  bookingId: string;
  currentUser: AuthUser;
  backLabel: string;
  onBack: () => void;
  onNavigate: (patch: Partial<AdminRouteState>, pushHistory?: boolean) => void;
}

function formatTs(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString();
}

export const BookingInvestigationPanel: React.FC<BookingInvestigationPanelProps> = ({
  bookingId,
  currentUser,
  backLabel,
  onBack,
  onNavigate,
}) => {
  const [data, setData] = useState<BookingInvestigationResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [noteInput, setNoteInput] = useState('');
  const [noteBusy, setNoteBusy] = useState(false);
  const [noteFeedback, setNoteFeedback] = useState<{ type: 'ok' | 'err'; msg: string } | null>(null);

  const [ackTarget, setAckTarget] = useState<FinancialEventRecord | null>(null);
  const [ackReason, setAckReason] = useState('');
  const [ackBusy, setAckBusy] = useState(false);
  const [ackError, setAckError] = useState('');

  const [revokeConfirmOpen, setRevokeConfirmOpen] = useState(false);
  const [revokeReason, setRevokeReason] = useState('');
  const [revokeBusy, setRevokeBusy] = useState(false);
  const [revokeError, setRevokeError] = useState('');

  const canWriteOps =
    currentUser.is_finance_admin || currentUser.is_super_or_tech_admin;

  const loadInvestigation = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res = await fetchAdminBookingInvestigation(bookingId);
      setData(res);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to load booking investigation dossier.'
      );
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [bookingId]);

  useEffect(() => {
    void loadInvestigation();
  }, [loadInvestigation]);

  const handleSaveNote = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = noteInput.trim();
    if (cleaned.length < 3) {
      setNoteFeedback({
        type: 'err',
        msg: 'Enter at least 3 characters for the investigation audit note.',
      });
      return;
    }
    setNoteBusy(true);
    setNoteFeedback(null);
    try {
      await postAdminBookingInvestigationNote(bookingId, cleaned);
      setNoteInput('');
      setNoteFeedback({
        type: 'ok',
        msg: 'Investigation note recorded in AuditLog. Booking & ticket status unchanged.',
      });
      await loadInvestigation();
    } catch (err) {
      setNoteFeedback({
        type: 'err',
        msg: err instanceof Error ? err.message : 'Failed to save investigation note.',
      });
    } finally {
      setNoteBusy(false);
    }
  };

  const handleAcknowledgeConfirm = async () => {
    if (!ackTarget) return;
    setAckBusy(true);
    setAckError('');
    try {
      await acknowledgeFinancialEvent(ackTarget.id, ackReason.trim());
      setAckTarget(null);
      setAckReason('');
      await loadInvestigation();
    } catch (err) {
      setAckError(
        err instanceof Error ? err.message : 'Failed to acknowledge financial event.'
      );
    } finally {
      setAckBusy(false);
    }
  };

  const handleRevokeTicket = async () => {
    if (!data?.booking.ticket) return;
    setRevokeBusy(true);
    setRevokeError('');
    try {
      await revokeAdminTicket(data.booking.ticket.id, revokeReason.trim());
      setRevokeConfirmOpen(false);
      setRevokeReason('');
      await loadInvestigation();
    } catch (err) {
      setRevokeError(
        err instanceof Error ? err.message : 'Failed to revoke ticket.'
      );
    } finally {
      setRevokeBusy(false);
    }
  };

  if (loading) {
    return (
      <div className="space-y-4 border border-[#111111] bg-white p-6">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 border border-[#111111]/40 px-3 py-1.5 font-mono text-[10px] uppercase tracking-wider hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
        >
          <ArrowLeft className="h-3 w-3" />
          <span>{backLabel}</span>
        </button>
        <div className="py-12 text-center font-mono text-xs uppercase tracking-widest text-[#111111]/60">
          Loading booking investigation dossier...
        </div>
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="space-y-4 border border-[#891A20] bg-white p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1.5 border border-[#111111] px-3 py-1.5 font-mono text-[10px] uppercase tracking-wider hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
          >
            <ArrowLeft className="h-3 w-3" />
            <span>{backLabel}</span>
          </button>
          <button
            type="button"
            onClick={() => void loadInvestigation()}
            className="inline-flex items-center gap-1.5 border border-[#111111] px-3 py-1.5 font-mono text-[10px] uppercase tracking-wider hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
          >
            <RefreshCw className="h-3 w-3" />
            <span>Retry</span>
          </button>
        </div>
        <div className="border border-[#891A20]/50 bg-[#891A20]/10 p-4 font-mono text-xs text-[#891A20]">
          {error || 'Booking investigation dossier could not be loaded.'}
        </div>
      </div>
    );
  }

  const { booking, statuses } = data;
  const isManualReview = booking.status === 'MANUAL_REVIEW_REQUIRED';

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 border border-[#111111] bg-white p-4">
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1.5 border border-[#111111] bg-[#F3F2EE] px-3 py-1.5 font-mono text-[10px] uppercase tracking-wider text-[#111111] hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
          >
            <ArrowLeft className="h-3 w-3" />
            <span>{backLabel}</span>
          </button>
          <div className="font-mono text-[10px] uppercase tracking-wider text-[#111111]/60">
            Admin &gt; Bookings &gt; {booking.booking_ref}
          </div>
        </div>
        <button
          type="button"
          onClick={() => void loadInvestigation()}
          className="inline-flex items-center gap-1.5 border border-[#111111]/40 px-3 py-1.5 font-mono text-[10px] uppercase tracking-wider hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
        >
          <RefreshCw className="h-3 w-3" />
          <span>Refresh Evidence</span>
        </button>
      </div>

      {/* Header + 4 separated statuses */}
      <div className="border border-[#111111] bg-white p-6 space-y-5">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-[#111111]/15 pb-4">
          <div>
            <div className="font-mono text-[10px] uppercase tracking-widest text-[#111111]/55">
              Booking Investigation Dossier
            </div>
            <h2 className="font-serif text-3xl text-[#111111] mt-0.5">
              {booking.booking_ref}
            </h2>
            <div className="mt-1 flex flex-wrap items-center gap-2 font-mono text-xs text-[#111111]/75">
              <span>{booking.event.official_name}</span>
              <span>·</span>
              <span>{booking.booking_type}</span>
              {booking.team_name && (
                <>
                  <span>·</span>
                  <span>Team: {booking.team_name}</span>
                </>
              )}
              <span>·</span>
              <span>₹{booking.amount_rupees}</span>
              <span>·</span>
              <span>Gen #{booking.reservation_generation}</span>
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            {currentUser.is_event_admin && (
              <button
                type="button"
                onClick={() =>
                  onNavigate({
                    adminTab: 'events',
                    eventSlug: booking.event.slug,
                    bookingId: '',
                    returnTo: 'bookings',
                  })
                }
                className="inline-flex items-center gap-1.5 border border-[#111111]/40 bg-[#F3F2EE] px-3 py-1.5 font-mono text-[10px] uppercase tracking-wider hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
              >
                <span>Open Event in Studio</span>
                <ArrowRight className="h-3 w-3" />
              </button>
            )}
            <button
              type="button"
              onClick={() =>
                onNavigate({
                  adminTab: 'bookings',
                  eventSlug: booking.event.slug,
                  status: '',
                  q: '',
                  page: 1,
                  bookingId: '',
                })
              }
              className="inline-flex items-center gap-1.5 border border-[#111111]/40 bg-[#F3F2EE] px-3 py-1.5 font-mono text-[10px] uppercase tracking-wider hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
            >
              <span>All Event Bookings</span>
              <ArrowRight className="h-3 w-3" />
            </button>
          </div>
        </div>

        {/* Separated Status Matrix */}
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="border border-[#111111]/25 bg-[#F3F2EE]/60 p-3">
            <div className="font-mono text-[10px] uppercase tracking-wider text-[#111111]/55">
              Gateway Status
            </div>
            <div className="mt-1 font-mono text-xs font-semibold text-[#111111]">
              {statuses.gateway_status}
            </div>
          </div>
          <div className="border border-[#111111]/25 bg-[#F3F2EE]/60 p-3">
            <div className="font-mono text-[10px] uppercase tracking-wider text-[#111111]/55">
              App Payment Status
            </div>
            <div className="mt-1 font-mono text-xs font-semibold text-[#111111]">
              {statuses.application_payment_status}
            </div>
          </div>
          <div
            className={`border p-3 ${
              isManualReview
                ? 'border-[#891A20] bg-[#891A20]/10'
                : 'border-[#111111]/25 bg-[#F3F2EE]/60'
            }`}
          >
            <div className="font-mono text-[10px] uppercase tracking-wider text-[#111111]/55">
              Booking Status
            </div>
            <div
              className={`mt-1 font-mono text-xs font-semibold ${
                isManualReview ? 'text-[#891A20]' : 'text-[#111111]'
              }`}
            >
              {statuses.booking_status}
            </div>
          </div>
          <div className="border border-[#111111]/25 bg-[#F3F2EE]/60 p-3">
            <div className="font-mono text-[10px] uppercase tracking-wider text-[#111111]/55">
              Ticket Status
            </div>
            <div className="mt-1 font-mono text-xs font-semibold text-[#111111]">
              {statuses.ticket_status}
              {booking.ticket ? ` · ${booking.ticket.ticket_code}` : ''}
            </div>
          </div>
        </div>

        {/* Manual Review / Policy Callout */}
        {(data.manual_review_reason || isManualReview) && (
          <div className="border border-[#891A20] bg-[#891A20]/10 p-4 space-y-2">
            <div className="flex items-center gap-2 font-mono text-xs font-semibold uppercase tracking-wider text-[#891A20]">
              <ShieldAlert className="h-4 w-4 shrink-0" />
              <span>Why this booking is flagged</span>
            </div>
            <p className="font-mono text-xs text-[#111111]">
              {data.manual_review_reason ||
                'Flagged in MANUAL_REVIEW_REQUIRED without a recorded reason string.'}
            </p>
            <div className="border-t border-[#891A20]/20 pt-2 font-mono text-[11px] text-[#111111]/75">
              Policy: {data.resolution_support.note}
            </div>
          </div>
        )}

        {data.gateway_telemetry_restricted && (
          <div className="border border-[#111111]/30 bg-[#F3F2EE] p-3 font-mono text-[11px] text-[#111111]/75">
            Coordinator scope: Raw Razorpay gateway payment IDs, order attempts, financial events, and email outbox telemetry are visible to Finance, Tech, and Super Admin roles only.
          </div>
        )}
      </div>

      {/* Participant Roster & Ticket */}
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="border border-[#111111] bg-white p-5 space-y-3">
          <div className="flex items-center justify-between border-b border-[#111111]/15 pb-2">
            <h3 className="inline-flex items-center gap-2 font-serif text-lg">
              <Users className="h-4 w-4" />
              <span>Leader &amp; Roster ({booking.members.length})</span>
            </h3>
            <span className="font-mono text-[10px] uppercase tracking-wider text-[#111111]/55">
              Leader: {booking.leader_email}
            </span>
          </div>
          {booking.members.length === 0 ? (
            <div className="font-mono text-xs text-[#111111]/60">
              No member rows recorded (counts as 1 participant fallback).
            </div>
          ) : (
            <div className="space-y-2">
              {booking.members.map((m) => (
                <div
                  key={m.id}
                  className="border border-[#111111]/20 bg-[#F3F2EE]/40 p-2.5 font-mono text-[11px]"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-[#111111]">
                      {m.full_name} {m.is_leader ? '(Leader)' : ''}
                    </span>
                    <span className="text-[#111111]/60">{m.year_of_study || '—'}</span>
                  </div>
                  <div className="text-[#111111]/70">
                    {m.email} · {m.phone} · {m.college}
                    {m.department ? ` (${m.department})` : ''}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="border border-[#111111] bg-white p-5 space-y-3">
          <div className="flex items-center justify-between border-b border-[#111111]/15 pb-2">
            <h3 className="inline-flex items-center gap-2 font-serif text-lg">
              <QrCode className="h-4 w-4" />
              <span>Ticket &amp; Check-In Logs ({data.checkin_logs.length})</span>
            </h3>
            {booking.ticket && currentUser.is_super_or_tech_admin && booking.ticket.status !== 'REVOKED' && (
              <button
                type="button"
                onClick={() => {
                  setRevokeError('');
                  setRevokeReason('');
                  setRevokeConfirmOpen(true);
                }}
                className="border border-[#891A20] px-2.5 py-1 font-mono text-[10px] uppercase tracking-wider text-[#891A20] hover:bg-[#891A20] hover:text-[#F3F2EE] cursor-pointer"
              >
                Revoke Ticket
              </button>
            )}
          </div>
          {booking.ticket ? (
            <div className="border border-[#111111]/20 bg-[#F3F2EE]/40 p-3 font-mono text-xs space-y-1">
              <div>Code: <strong>{booking.ticket.ticket_code}</strong></div>
              <div>Status: <strong>{booking.ticket.status}</strong></div>
              <div>Issued: {formatTs(booking.ticket.issued_at)}</div>
              <div>Checked in: {formatTs(booking.ticket.checked_in_at)}</div>
            </div>
          ) : (
            <div className="font-mono text-xs text-[#111111]/60">
              No ticket has been issued for this booking.
            </div>
          )}

          {data.checkin_logs.length > 0 && (
            <div className="space-y-1.5 pt-2">
              {data.checkin_logs.map((log) => (
                <div
                  key={log.id}
                  className="border border-[#111111]/15 p-2 font-mono text-[10px]"
                >
                  <div className="flex justify-between">
                    <span className="font-semibold">{log.outcome}</span>
                    <span className="text-[#111111]/55">{formatTs(log.created_at)}</span>
                  </div>
                  <div className="text-[#111111]/70">
                    Scanner: {log.scanner_email || '—'} · {log.details || '—'}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Chronological Timeline from DB timestamps */}
      <div className="border border-[#111111] bg-white p-5 space-y-3">
        <h3 className="inline-flex items-center gap-2 font-serif text-lg border-b border-[#111111]/15 pb-2 w-full">
          <Clock className="h-4 w-4" />
          <span>Evidence Timeline ({data.timeline.length} recorded events)</span>
        </h3>
        {data.timeline.length === 0 ? (
          <div className="font-mono text-xs text-[#111111]/60">
            No timeline timestamps recorded.
          </div>
        ) : (
          <div className="space-y-2">
            {data.timeline.map((item, idx) => (
              <div
                key={`${item.timestamp}-${item.title}-${idx}`}
                className={`border-l-2 pl-3 py-1.5 ${
                  item.severity === 'CRITICAL'
                    ? 'border-[#891A20]'
                    : item.severity === 'HIGH'
                    ? 'border-[#111111]'
                    : 'border-[#111111]/30'
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10px]">
                  <span className="uppercase tracking-wider font-semibold text-[#111111]">
                    [{item.category}] {item.title}
                  </span>
                  <span className="text-[#111111]/55">{formatTs(item.timestamp)}</span>
                </div>
                {item.detail && (
                  <p className="font-mono text-[11px] text-[#111111]/75 mt-0.5">
                    {item.detail}
                  </p>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Gateway & Operations Evidence (Finance / Tech / Super Admin) */}
      {!data.gateway_telemetry_restricted && (
        <div className="space-y-6">
          {/* Payments & Order Attempts */}
          <div className="border border-[#111111] bg-white p-5 space-y-4">
            <h3 className="inline-flex items-center gap-2 font-serif text-lg border-b border-[#111111]/15 pb-2 w-full">
              <CreditCard className="h-4 w-4" />
              <span>
                Gateway Payments ({data.payments.length}) &amp; Order Attempts (
                {data.order_attempts.length})
              </span>
            </h3>

            {data.payments.length > 0 && (
              <div className="overflow-x-auto border border-[#111111]/25">
                <table className="w-full text-left font-mono text-[11px]">
                  <thead className="bg-[#111111] text-[#F3F2EE] text-[10px] uppercase">
                    <tr>
                      <th className="p-2">Order ID</th>
                      <th className="p-2">Payment ID</th>
                      <th className="p-2">Status</th>
                      <th className="p-2">Gen</th>
                      <th className="p-2">Amount</th>
                      <th className="p-2">Created</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#111111]/15">
                    {data.payments.map((p) => (
                      <tr key={p.id}>
                        <td className="p-2">{p.razorpay_order_id}</td>
                        <td className="p-2">{p.razorpay_payment_id || '—'}</td>
                        <td className="p-2 font-semibold">{p.status}</td>
                        <td className="p-2">#{p.reservation_generation}</td>
                        <td className="p-2">₹{p.amount_rupees}</td>
                        <td className="p-2">{formatTs(p.created_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {data.order_attempts.length > 0 && (
              <div className="overflow-x-auto border border-[#111111]/25">
                <table className="w-full text-left font-mono text-[11px]">
                  <thead className="bg-[#F3F2EE] text-[#111111] text-[10px] uppercase border-b border-[#111111]/25">
                    <tr>
                      <th className="p-2">Attempt Status</th>
                      <th className="p-2">Order ID</th>
                      <th className="p-2">Gen</th>
                      <th className="p-2">Classification / Error</th>
                      <th className="p-2">Updated</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#111111]/15">
                    {data.order_attempts.map((att) => (
                      <tr key={att.id}>
                        <td className="p-2 font-semibold">{att.status}</td>
                        <td className="p-2">{att.razorpay_order_id || '—'}</td>
                        <td className="p-2">#{att.reservation_generation}</td>
                        <td className="p-2">
                          {att.last_error_classification || att.error_message || '—'}
                        </td>
                        <td className="p-2">{formatTs(att.updated_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {data.payments.length === 0 && data.order_attempts.length === 0 && (
              <div className="font-mono text-xs text-[#111111]/60">
                No payment or order attempt records found for this booking.
              </div>
            )}
          </div>

          {/* Financial Events + Webhooks */}
          <div className="border border-[#111111] bg-white p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#111111]/15 pb-2">
              <h3 className="inline-flex items-center gap-2 font-serif text-lg">
                <AlertTriangle className="h-4 w-4" />
                <span>
                  Financial Events ({data.financial_events.length}) &amp; Webhooks (
                  {data.webhook_events.length})
                </span>
              </h3>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() =>
                    onNavigate({
                      adminTab: 'finance',
                      opsTab: 'financial',
                      finStatus: '',
                      q: booking.booking_ref,
                      bookingId: '',
                      returnTo: 'bookings',
                    })
                  }
                  className="inline-flex items-center gap-1 border border-[#111111]/35 px-2.5 py-1 font-mono text-[10px] uppercase hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                >
                  <span>Open Financial Events Tab</span>
                  <ArrowRight className="h-3 w-3" />
                </button>
              </div>
            </div>

            {data.financial_events.length === 0 ? (
              <div className="font-mono text-xs text-[#111111]/60">
                No FinancialEvent anomalies linked to this booking.
              </div>
            ) : (
              <div className="space-y-2">
                {data.financial_events.map((fe) => (
                  <div
                    key={fe.id}
                    className="border border-[#111111]/25 bg-[#F3F2EE]/40 p-3 font-mono text-[11px] flex flex-wrap items-center justify-between gap-3"
                  >
                    <div className="space-y-0.5 min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-semibold text-[#111111]">{fe.event_type}</span>
                        <span
                          className={`px-1.5 py-0.5 text-[10px] uppercase ${
                            fe.resolution_status === 'UNRESOLVED'
                              ? 'bg-[#891A20] text-[#F3F2EE]'
                              : 'border border-[#111111]/40 text-[#111111]'
                          }`}
                        >
                          {fe.resolution_status}
                        </span>
                        <span className="text-[#111111]/55">{formatTs(fe.created_at)}</span>
                      </div>
                      <div className="text-[#111111]/80">{fe.summary || '—'}</div>
                      <div className="text-[#111111]/60 text-[10px]">
                        Order: {fe.razorpay_order_id || '—'} · Payment: {fe.razorpay_payment_id || '—'}
                      </div>
                    </div>
                    {canWriteOps && fe.resolution_status === 'UNRESOLVED' && (
                      <button
                        type="button"
                        onClick={() => {
                          setAckTarget(fe);
                          setAckReason('');
                          setAckError('');
                        }}
                        className="border border-[#111111] bg-[#111111] px-3 py-1.5 text-[10px] uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] hover:border-[#891A20] cursor-pointer"
                      >
                        Acknowledge Review
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}

            {data.webhook_events.length > 0 && (
              <div className="space-y-1.5 pt-2 border-t border-[#111111]/10">
                <div className="font-mono text-[10px] uppercase tracking-wider text-[#111111]/60">
                  Related Webhook Deliveries
                </div>
                {data.webhook_events.map((wh) => (
                  <div
                    key={wh.id}
                    className="border border-[#111111]/15 p-2 font-mono text-[10px] flex flex-wrap justify-between gap-2"
                  >
                    <span>
                      <strong>{wh.event_type}</strong> · {wh.event_id} ·{' '}
                      {wh.processed ? 'Processed' : 'Unprocessed'}
                      {wh.processing_error ? ` · Error: ${wh.processing_error}` : ''}
                    </span>
                    <span className="text-[#111111]/55">{formatTs(wh.received_at)}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Outbox + Recent Reconciliation Runs */}
          <div className="grid gap-6 lg:grid-cols-2">
            <div className="border border-[#111111] bg-white p-5 space-y-3">
              <div className="flex items-center justify-between border-b border-[#111111]/15 pb-2">
                <h3 className="inline-flex items-center gap-2 font-serif text-lg">
                  <Mail className="h-4 w-4" />
                  <span>Outbox Emails ({data.email_outbox.length})</span>
                </h3>
                <button
                  type="button"
                  onClick={() =>
                    onNavigate({
                      adminTab: 'outbox',
                      outboxStatus: '',
                      outboxPage: 1,
                      bookingId: '',
                      returnTo: 'bookings',
                    })
                  }
                  className="inline-flex items-center gap-1 border border-[#111111]/35 px-2.5 py-1 font-mono text-[10px] uppercase hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                >
                  <span>Open Outbox</span>
                  <ArrowRight className="h-3 w-3" />
                </button>
              </div>
              {data.email_outbox.length === 0 ? (
                <div className="font-mono text-xs text-[#111111]/60">
                  No confirmation or notification emails queued for this booking.
                </div>
              ) : (
                <div className="space-y-2">
                  {data.email_outbox.map((em) => (
                    <div
                      key={em.id}
                      className="border border-[#111111]/15 p-2.5 font-mono text-[10px] space-y-0.5"
                    >
                      <div className="flex justify-between">
                        <span className="font-semibold">{em.template_key} · {em.status}</span>
                        <span className="text-[#111111]/55">{formatTs(em.created_at)}</span>
                      </div>
                      <div className="text-[#111111]/70">
                        To: {em.recipient_email} · Attempts: {em.attempts}
                      </div>
                      {em.last_error && (
                        <div className="text-[#891A20]">{em.last_error}</div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="border border-[#111111] bg-white p-5 space-y-3">
              <div className="flex items-center justify-between border-b border-[#111111]/15 pb-2">
                <h3 className="inline-flex items-center gap-2 font-serif text-lg">
                  <RefreshCw className="h-4 w-4" />
                  <span>Recent Reconciliation Runs</span>
                </h3>
                <button
                  type="button"
                  onClick={() =>
                    onNavigate({
                      adminTab: 'finance',
                      opsTab: 'runs',
                      bookingId: '',
                      returnTo: 'bookings',
                    })
                  }
                  className="inline-flex items-center gap-1 border border-[#111111]/35 px-2.5 py-1 font-mono text-[10px] uppercase hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                >
                  <span>All Runs</span>
                  <ArrowRight className="h-3 w-3" />
                </button>
              </div>
              {data.reconciliation_runs.length === 0 ? (
                <div className="font-mono text-xs text-[#111111]/60">
                  No reconciliation runs recorded yet.
                </div>
              ) : (
                <div className="space-y-2">
                  {data.reconciliation_runs.map((run) => (
                    <div
                      key={run.id}
                      className="border border-[#111111]/15 p-2 font-mono text-[10px] flex justify-between gap-2"
                    >
                      <span>
                        <strong>{run.trigger}</strong> ({run.status}) · checked {run.checked_count},
                        confirmed {run.confirmed_count}, manual {run.manual_review_count}
                      </span>
                      <span className="text-[#111111]/55">{formatTs(run.started_at)}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Investigation Note Form + Audit Logs */}
      <div className="border border-[#111111] bg-white p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#111111]/15 pb-2">
          <h3 className="inline-flex items-center gap-2 font-serif text-lg">
            <FileText className="h-4 w-4" />
            <span>Audit History ({data.audit_logs.length})</span>
          </h3>
          {currentUser.is_finance_admin || currentUser.is_super_or_tech_admin ? (
            <button
              type="button"
              onClick={() =>
                onNavigate({
                  adminTab: 'outbox',
                  auditQ: booking.booking_ref,
                  bookingId: '',
                  returnTo: 'bookings',
                })
              }
              className="inline-flex items-center gap-1 border border-[#111111]/35 px-2.5 py-1 font-mono text-[10px] uppercase hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
            >
              <span>Filter Global Audit Log</span>
              <ArrowRight className="h-3 w-3" />
            </button>
          ) : null}
        </div>

        {canWriteOps && (
          <form onSubmit={handleSaveNote} className="border border-[#111111]/25 bg-[#F3F2EE]/50 p-4 space-y-3">
            <div className="font-mono text-[10px] uppercase tracking-wider font-semibold text-[#111111]">
              Record Audited Investigation Note (Non-Mutating)
            </div>
            <p className="font-mono text-[10px] text-[#111111]/70">
              Recording a note creates an immutable AuditLog entry. It never confirms, issues a ticket, refunds, cancels, or clears MANUAL_REVIEW_REQUIRED automatically.
            </p>
            <textarea
              value={noteInput}
              onChange={(e) => setNoteInput(e.target.value)}
              rows={2}
              placeholder="Document findings from Razorpay Dashboard, participant inquiry, or reconciliation evidence..."
              className="w-full border border-[#111111] bg-white px-3 py-2 font-mono text-xs"
            />
            {noteFeedback && (
              <div
                className={`flex items-center gap-2 border p-2 font-mono text-[11px] ${
                  noteFeedback.type === 'ok'
                    ? 'border-emerald-700 bg-emerald-50 text-emerald-900'
                    : 'border-[#891A20] bg-[#891A20]/10 text-[#891A20]'
                }`}
              >
                {noteFeedback.type === 'ok' && <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />}
                <span>{noteFeedback.msg}</span>
              </div>
            )}
            <button
              type="submit"
              disabled={noteBusy}
              className="border border-[#111111] bg-[#111111] px-4 py-2 font-mono text-[10px] uppercase tracking-widest text-[#F3F2EE] hover:bg-[#891A20] hover:border-[#891A20] cursor-pointer disabled:opacity-50"
            >
              {noteBusy ? 'Recording Note...' : 'Record Investigation Note'}
            </button>
          </form>
        )}

        {data.audit_logs.length === 0 ? (
          <div className="font-mono text-xs text-[#111111]/60">
            No audit log entries match this booking yet.
          </div>
        ) : (
          <div className="space-y-2">
            {data.audit_logs.map((log) => (
              <div
                key={log.id}
                className="border border-[#111111]/15 p-2.5 font-mono text-[11px] space-y-0.5"
              >
                <div className="flex flex-wrap justify-between gap-2">
                  <span className="font-semibold text-[#111111]">
                    {log.action} · {log.actor_email || 'System'}
                  </span>
                  <span className="text-[#111111]/55">{formatTs(log.created_at)}</span>
                </div>
                {log.reason && <div className="text-[#111111]/80">{log.reason}</div>}
              </div>
            ))}
          </div>
        )}
      </div>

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
        onConfirm={() => void handleAcknowledgeConfirm()}
        onCancel={() => {
          if (!ackBusy) {
            setAckTarget(null);
            setAckReason('');
            setAckError('');
          }
        }}
      />

      <ConfirmDialog
        isOpen={revokeConfirmOpen}
        title="Revoke Issued Ticket"
        description={
          booking.ticket
            ? `Revoke QR ticket ${booking.ticket.ticket_code} for ${booking.booking_ref}? Volunteers will no longer be able to check in this ticket.`
            : ''
        }
        confirmLabel="Revoke Ticket"
        variant="danger"
        loading={revokeBusy}
        error={revokeError}
        reasonLabel="Revocation reason (required)"
        reasonPlaceholder="e.g. Confirmed duplicate entry / chargeback dispute..."
        reasonValue={revokeReason}
        reasonRequired
        onReasonChange={setRevokeReason}
        onConfirm={() => void handleRevokeTicket()}
        onCancel={() => {
          if (!revokeBusy) {
            setRevokeConfirmOpen(false);
            setRevokeReason('');
            setRevokeError('');
          }
        }}
      />
    </div>
  );
};
