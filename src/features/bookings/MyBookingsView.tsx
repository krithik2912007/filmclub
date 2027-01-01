import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  CreditCard,
  Edit3,
  LogOut,
  Plus,
  QrCode,
  RefreshCw,
  RotateCw,
  Trash2,
  X,
} from 'lucide-react';
import type { AuthUser, BookingMemberInput, BookingRecord } from '../../types/api';
import {
  fetchMyBookings,
  logoutUser,
  resumeBooking,
  syncBookingPayment,
  updateBooking,
} from '../../lib/api-client';
import { payForBooking } from '../../lib/razorpay';
import { bookingToTicketPayload, TicketStub } from '../../components/TicketStub';
import {
  deriveBookingRecoveryState,
  formatMmSs,
  getLiveRemainingSeconds,
} from './bookingRecovery';

const YEAR_OPTIONS = ['I Year', 'II Year', 'III Year', 'IV Year'] as const;

interface MyBookingsViewProps {
  currentUser: AuthUser;
  onOpenProfile?: () => void;
  onLogout: () => void;
  onGoToEvents: () => void;
  onClose: () => void;
}

export const MyBookingsView: React.FC<MyBookingsViewProps> = ({
  currentUser,
  onOpenProfile,
  onLogout,
  onGoToEvents,
  onClose,
}) => {
  const [bookings, setBookings] = useState<BookingRecord[]>([]);
  const [fetchedAtMs, setFetchedAtMs] = useState<number>(() => Date.now());
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [loading, setLoading] = useState(true);
  const [payingId, setPayingId] = useState<string | null>(null);
  const [resumingId, setResumingId] = useState<string | null>(null);
  const [syncingId, setSyncingId] = useState<string | null>(null);
  const [syncNotice, setSyncNotice] = useState<{ id: string; text: string } | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTeamName, setEditTeamName] = useState('');
  const [editSubmissionLink, setEditSubmissionLink] = useState('');
  const [editMembers, setEditMembers] = useState<BookingMemberInput[]>([]);
  const [editError, setEditError] = useState('');
  const [savingEdit, setSavingEdit] = useState(false);
  const [expandedTicketId, setExpandedTicketId] = useState<string | null>(null);
  const [error, setError] = useState('');

  const loadBookings = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const list = await fetchMyBookings();
      setBookings(list);
      const ts = Date.now();
      setFetchedAtMs(ts);
      setNowMs(ts);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load bookings.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadBookings();
  }, [loadBookings]);

  const hasActivePending = bookings.some((b) => b.status === 'PENDING_PAYMENT');
  useEffect(() => {
    if (!hasActivePending) return;
    const id = window.setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    return () => window.clearInterval(id);
  }, [hasActivePending]);

  const openEditor = (b: BookingRecord) => {
    setEditError('');
    setEditingId(b.id);
    setEditTeamName(b.team_name || '');
    setEditSubmissionLink(b.submission_link || '');
    setEditMembers(
      b.members.map((m) => ({
        full_name: m.full_name,
        email: m.email,
        phone: m.phone || '',
        college: m.college || '',
        department: m.department || '',
        year_of_study: m.year_of_study || '',
        role_in_team: m.role_in_team || (m.is_leader ? 'Team Leader' : 'Member'),
        is_leader: m.is_leader,
      }))
    );
  };

  const handleSaveEdit = async (b: BookingRecord, alsoResume: boolean) => {
    setEditError('');
    setSavingEdit(true);
    try {
      const payload = {
        team_name: b.booking_type === 'TEAM' ? editTeamName.trim() : '',
        submission_link: editSubmissionLink.trim(),
        members: editMembers.map((m, idx) => ({
          ...m,
          full_name: m.full_name.trim(),
          email: m.email.trim().toLowerCase(),
          phone: (m.phone || '').trim(),
          college: (m.college || '').trim(),
          department: (m.department || '').trim(),
          year_of_study: (m.year_of_study || '').trim(),
          is_leader: idx === 0 || Boolean(m.is_leader),
        })),
      };
      if (alsoResume) {
        await resumeBooking(b.id, payload);
      } else {
        await updateBooking(b.id, payload);
      }
      setEditingId(null);
      await loadBookings();
    } catch (err) {
      setEditError(err instanceof Error ? err.message : 'Could not update booking details.');
    } finally {
      setSavingEdit(false);
    }
  };

  const handleResume = async (b: BookingRecord) => {
    setError('');
    setResumingId(b.id);
    try {
      await resumeBooking(b.id);
      setEditingId(null);
      await loadBookings();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not reserve seat again.');
      await loadBookings();
    } finally {
      setResumingId(null);
    }
  };

  const handlePay = async (b: BookingRecord) => {
    if (payingId || syncingId) return;
    setError('');
    setSyncNotice(null);
    setPayingId(b.id);
    try {
      await payForBooking(b);
      await loadBookings();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : 'Could not confirm payment status right now. Do not pay again — click Check Payment Status to verify.'
      );
      await loadBookings();
    } finally {
      setPayingId(null);
    }
  };

  const handleSyncPayment = async (b: BookingRecord) => {
    if (syncingId || payingId || resumingId) return;
    setError('');
    setSyncNotice(null);
    setSyncingId(b.id);
    try {
      const res = await syncBookingPayment(b.id);
      setBookings((prev) => prev.map((row) => (row.id === b.id ? res.booking : row)));
      const ts = Date.now();
      setFetchedAtMs(ts);
      setNowMs(ts);
      setSyncNotice({ id: b.id, text: res.message });
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : 'Could not check payment status right now. Do not attempt payment again until status refreshes.'
      );
      await loadBookings();
    } finally {
      setSyncingId(null);
    }
  };

  const handleSignOut = async () => {
    await logoutUser();
    onLogout();
    onClose();
  };

  return (
    <div className="fixed inset-0 z-40 overflow-y-auto bg-[#F3F2EE] text-[#111111] swiss-scroll pt-10 md:pt-16 pb-24 px-4 sm:px-8">
      <div className="mx-auto max-w-4xl">
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[#111111] pb-4">
          <div>
            <p className="font-eyebrow text-[#891A20]">
              PARTICIPANT DASHBOARD ·{' '}
              {onOpenProfile ? (
                <button
                  type="button"
                  onClick={onOpenProfile}
                  className="underline decoration-[#891A20]/40 hover:decoration-[#891A20] cursor-pointer"
                  title="Open Profile"
                >
                  {currentUser.full_name || currentUser.email}
                </button>
              ) : (
                currentUser.email
              )}
            </p>
            <h2 className="font-serif-display text-[34px] sm:text-[44px] uppercase leading-none">
              MY BOOKINGS & PASSES
            </h2>
          </div>

          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={loadBookings}
              className="border border-[#111111]/35 p-2 hover:border-[#111111] cursor-pointer"
              title="Refresh bookings"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={handleSignOut}
              className="inline-flex items-center gap-1.5 border border-[#111111]/40 px-3 py-1.5 text-[11.5px] font-medium hover:border-[#111111] cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span>Sign Out</span>
            </button>
            <button
              type="button"
              onClick={onClose}
              className="inline-flex items-center gap-1.5 border border-[#111111] px-3 py-1.5 text-[11.5px] font-medium hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
            >
              <X className="h-3.5 w-3.5" />
              <span>Back to Stage</span>
            </button>
          </div>
        </div>

        {error && (
          <p className="mt-4 border border-[#891A20] bg-[#891A20]/10 px-3 py-2 text-[12px] text-[#891A20]">
            {error}
          </p>
        )}

        <div className="mt-8 space-y-5">
          {loading ? (
            <p className="text-[13px] text-[#111111]/65">Loading your bookings...</p>
          ) : bookings.length === 0 ? (
            <div className="border border-[#111111]/35 bg-white/50 p-8 text-center space-y-4">
              <div className="space-y-2">
                <p className="font-serif-display text-[26px] uppercase">NO BOOKINGS YET</p>
                <p className="text-[13px] text-[#111111]/70">
                  Open any event disc on the stage to create an individual or team registration.
                </p>
              </div>
              <button
                type="button"
                onClick={onGoToEvents}
                className="inline-flex items-center justify-center bg-[#111111] px-5 py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] transition-colors cursor-pointer"
              >
                GO TO EVENTS
              </button>
            </div>
          ) : (
            bookings.map((b) => (
              <div key={b.id} className="border border-[#111111] bg-white/60 p-5 sm:p-6 space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#111111]/25 pb-3">
                  <div>
                    <div className="flex items-center gap-2.5">
                      <span className="font-mono text-[11px] bg-[#111111] text-[#F3F2EE] px-2 py-0.5">
                        {b.booking_ref}
                      </span>
                      <span className="font-eyebrow text-[#891A20]">{b.status}</span>
                    </div>
                    <h3 className="mt-2 font-serif-display text-[28px] uppercase leading-none">
                      {b.event.official_name}
                    </h3>
                    {b.team_name && (
                      <p className="mt-1.5 inline-block border border-[#111111]/30 bg-[#F3F2EE] px-2 py-0.5 text-[12px] font-semibold uppercase tracking-wide text-[#111111]">
                        TEAM: {b.team_name}
                      </p>
                    )}
                  </div>

                  <div className="text-right">
                    <p className="font-mono text-[16px] font-semibold">₹{b.amount_rupees}</p>
                    <p className="font-eyebrow text-[#111111]/55">
                      {b.booking_type === 'INDIVIDUAL' ? 'PER PARTICIPANT' : 'PER TEAM'}
                    </p>
                  </div>
                </div>

                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="font-eyebrow text-[#111111]/65">
                      REGISTERED {b.booking_type === 'INDIVIDUAL' ? 'PARTICIPANT' : `CREW (${b.members.length})`}
                    </p>
                    {b.status === 'CONFIRMED' && (
                      <span className="font-mono text-[10px] text-[#111111]/55">
                        Roster locked upon payment confirmation
                      </span>
                    )}
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    {b.members.map((m) => (
                      <div key={m.id} className="border border-[#111111]/20 bg-[#F3F2EE]/70 px-3 py-2 text-[12px]">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium">{m.full_name}</span>
                          {m.is_leader && (
                            <span className="bg-[#891A20] px-1.5 py-0.5 font-mono text-[9.5px] font-semibold uppercase text-[#F3F2EE]">
                              TEAM LEADER
                            </span>
                          )}
                        </div>
                        <p className="text-[#111111]/70 truncate mt-0.5">
                          {m.year_of_study ? `${m.year_of_study} · ` : ''}
                          {m.college}
                        </p>
                        <p className="text-[#111111]/55 text-[11px] truncate">{m.email}</p>
                      </div>
                    ))}
                  </div>
                </div>

                {(() => {
                  const remainingSec = getLiveRemainingSeconds(b, fetchedAtMs, nowMs);
                  const recovery = deriveBookingRecoveryState(b, remainingSec);
                  const canEdit = recovery.canEditDetails;
                  const isEditingThis = editingId === b.id;

                  return (
                    <>
                      {syncNotice && syncNotice.id === b.id && (
                        <p className="border border-[#111111]/35 bg-[#F3F2EE] px-3 py-2 text-[12px] text-[#111111]">
                          {syncNotice.text}
                        </p>
                      )}

                      {isEditingThis && (
                        <div className="border border-[#111111]/40 bg-[#F3F2EE] p-4 space-y-3 text-[12px]">
                          <div className="flex items-center justify-between border-b border-[#111111]/20 pb-2">
                            <span className="font-eyebrow text-[#891A20]">
                              EDIT REGISTRATION DETAILS
                            </span>
                            <button
                              type="button"
                              onClick={() => setEditingId(null)}
                              className="text-[11px] underline cursor-pointer"
                            >
                              Close
                            </button>
                          </div>

                          {b.booking_type === 'TEAM' && (
                            <div>
                              <label className="block font-eyebrow text-[#111111]/70 mb-1">
                                TEAM NAME
                              </label>
                              <input
                                type="text"
                                value={editTeamName}
                                onChange={(e) => setEditTeamName(e.target.value)}
                                className="w-full border border-[#111111]/35 bg-white px-2.5 py-1.5"
                              />
                            </div>
                          )}

                          {b.event.requires_submission_link && (
                            <div>
                              <label className="block font-eyebrow text-[#111111]/70 mb-1">
                                {b.event.submission_link_label || 'SUBMISSION LINK'}
                              </label>
                              <input
                                type="url"
                                value={editSubmissionLink}
                                onChange={(e) => setEditSubmissionLink(e.target.value)}
                                className="w-full border border-[#111111]/35 bg-white px-2.5 py-1.5"
                              />
                            </div>
                          )}

                          <div className="space-y-2">
                            <div className="flex items-center justify-between">
                              <span className="font-eyebrow text-[#111111]/70">
                                CREW MEMBERS ({editMembers.length})
                              </span>
                              {b.booking_type === 'TEAM' &&
                                (b.event.max_team_size === null ||
                                  editMembers.length < b.event.max_team_size) && (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setEditMembers((prev) => [
                                        ...prev,
                                        {
                                          full_name: '',
                                          email: '',
                                          phone: '',
                                          college: '',
                                          department: '',
                                          year_of_study: '',
                                          role_in_team: '',
                                          is_leader: false,
                                        },
                                      ])
                                    }
                                    className="inline-flex items-center gap-1 border border-[#111111] px-2 py-0.5 text-[11px] cursor-pointer"
                                  >
                                    <Plus className="h-3 w-3" />
                                    <span>Add Member</span>
                                  </button>
                                )}
                            </div>

                            {editMembers.map((member, idx) => (
                              <div
                                key={idx}
                                className="border border-[#111111]/25 bg-white p-2.5 space-y-2"
                              >
                                <div className="flex items-center justify-between">
                                  <span className="font-mono text-[10.5px] uppercase text-[#891A20]">
                                    {idx === 0 || member.is_leader
                                      ? 'TEAM LEADER (PRIMARY ACCOUNT)'
                                      : `MEMBER ${idx + 1}`}
                                  </span>
                                  {idx > 0 &&
                                    !member.is_leader &&
                                    editMembers.length > (b.event.min_team_size ?? 1) && (
                                      <button
                                        type="button"
                                        onClick={() =>
                                          setEditMembers((prev) =>
                                            prev.filter((_, i) => i !== idx)
                                          )
                                        }
                                        className="text-[#891A20] hover:underline inline-flex items-center gap-1 text-[11px] cursor-pointer"
                                      >
                                        <Trash2 className="h-3 w-3" />
                                        <span>Remove</span>
                                      </button>
                                    )}
                                </div>
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                                  <input
                                    type="text"
                                    placeholder="Full Name *"
                                    value={member.full_name}
                                    onChange={(e) =>
                                      setEditMembers((prev) =>
                                        prev.map((m, i) =>
                                          i === idx ? { ...m, full_name: e.target.value } : m
                                        )
                                      )
                                    }
                                    className="border border-[#111111]/30 px-2 py-1"
                                  />
                                  <input
                                    type="email"
                                    placeholder="Email *"
                                    disabled={idx === 0 || Boolean(member.is_leader)}
                                    value={member.email}
                                    onChange={(e) =>
                                      setEditMembers((prev) =>
                                        prev.map((m, i) =>
                                          i === idx ? { ...m, email: e.target.value } : m
                                        )
                                      )
                                    }
                                    className="border border-[#111111]/30 px-2 py-1 disabled:bg-[#F3F2EE]"
                                  />
                                  <input
                                    type="tel"
                                    placeholder="Phone *"
                                    value={member.phone || ''}
                                    onChange={(e) =>
                                      setEditMembers((prev) =>
                                        prev.map((m, i) =>
                                          i === idx ? { ...m, phone: e.target.value } : m
                                        )
                                      )
                                    }
                                    className="border border-[#111111]/30 px-2 py-1"
                                  />
                                  <input
                                    type="text"
                                    placeholder="College *"
                                    value={member.college}
                                    onChange={(e) =>
                                      setEditMembers((prev) =>
                                        prev.map((m, i) =>
                                          i === idx ? { ...m, college: e.target.value } : m
                                        )
                                      )
                                    }
                                    className="border border-[#111111]/30 px-2 py-1"
                                  />
                                  <input
                                    type="text"
                                    placeholder="Department"
                                    value={member.department || ''}
                                    onChange={(e) =>
                                      setEditMembers((prev) =>
                                        prev.map((m, i) =>
                                          i === idx ? { ...m, department: e.target.value } : m
                                        )
                                      )
                                    }
                                    className="border border-[#111111]/30 px-2 py-1"
                                  />
                                  <select
                                    value={member.year_of_study || ''}
                                    onChange={(e) =>
                                      setEditMembers((prev) =>
                                        prev.map((m, i) =>
                                          i === idx ? { ...m, year_of_study: e.target.value } : m
                                        )
                                      )
                                    }
                                    className="border border-[#111111]/30 bg-white px-2 py-1"
                                  >
                                    <option value="">Year of Study *</option>
                                    {YEAR_OPTIONS.map((y) => (
                                      <option key={y} value={y}>
                                        {y}
                                      </option>
                                    ))}
                                  </select>
                                </div>
                              </div>
                            ))}
                          </div>

                          {editError && (
                            <p className="border border-[#891A20] bg-[#891A20]/10 px-2.5 py-1.5 text-[11.5px] text-[#891A20]">
                              {editError}
                            </p>
                          )}

                          <div className="flex flex-wrap items-center gap-2 pt-1">
                            <button
                              type="button"
                              disabled={savingEdit}
                              onClick={() => handleSaveEdit(b, false)}
                              className="bg-[#111111] px-3.5 py-1.5 text-[11.5px] font-medium text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer disabled:opacity-50"
                            >
                              {savingEdit ? 'Saving...' : 'Save Changes'}
                            </button>
                            {(recovery.showResumeButton || recovery.holdExpired) && !recovery.hasUnresolvedOrder && (
                              <button
                                type="button"
                                disabled={savingEdit}
                                onClick={() => handleSaveEdit(b, true)}
                                className="bg-[#891A20] px-3.5 py-1.5 text-[11.5px] font-medium text-[#F3F2EE] hover:bg-[#111111] cursor-pointer disabled:opacity-50"
                              >
                                {savingEdit ? 'Reserving...' : 'Save & Reserve Seat (7m 30s)'}
                              </button>
                            )}
                          </div>
                        </div>
                      )}

                      {recovery.uiState === 'ACTIVE_HOLD' && (
                        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#111111]/20 pt-3 text-[12px]">
                          <span className="inline-flex items-center gap-1.5 text-[#111111]/80">
                            <Clock className="h-3.5 w-3.5 text-[#891A20]" />
                            <span>
                              Seat held for{' '}
                              <strong className="font-mono text-[#891A20]">
                                {formatMmSs(remainingSec)}
                              </strong>{' '}
                              · {recovery.guidance}
                            </span>
                          </span>
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              disabled={payingId === b.id || resumingId === b.id || syncingId === b.id}
                              onClick={() => handlePay(b)}
                              className="inline-flex items-center gap-1.5 bg-[#891A20] px-3.5 py-1.5 text-[11.5px] font-medium text-[#F3F2EE] hover:bg-[#111111] cursor-pointer disabled:opacity-50"
                            >
                              <CreditCard className="h-3.5 w-3.5" />
                              <span>
                                {payingId === b.id
                                  ? 'Verifying...'
                                  : b.amount_paise === 0
                                    ? 'Confirm Free Slot'
                                    : `Pay ₹${b.amount_rupees}`}
                              </span>
                            </button>
                            {recovery.showCheckStatusButton && (
                              <button
                                type="button"
                                disabled={syncingId === b.id || payingId === b.id || resumingId === b.id}
                                onClick={() => handleSyncPayment(b)}
                                className="inline-flex items-center gap-1.5 border border-[#111111] px-3 py-1.5 text-[11.5px] font-medium hover:bg-[#111111]/5 cursor-pointer disabled:opacity-50"
                              >
                                <RefreshCw className={`h-3.5 w-3.5 ${syncingId === b.id ? 'animate-spin' : ''}`} />
                                <span>
                                  {syncingId === b.id ? 'Checking Status...' : 'Check Payment Status'}
                                </span>
                              </button>
                            )}
                            {canEdit && !isEditingThis && (
                              <button
                                type="button"
                                disabled={payingId === b.id || resumingId === b.id || syncingId === b.id}
                                onClick={() => openEditor(b)}
                                className="inline-flex items-center gap-1.5 border border-[#111111]/40 px-3 py-1.5 text-[11.5px] font-medium hover:border-[#111111] cursor-pointer disabled:opacity-50"
                              >
                                <Edit3 className="h-3.5 w-3.5" />
                                <span>Edit Details</span>
                              </button>
                            )}
                          </div>
                        </div>
                      )}

                      {recovery.uiState === 'VERIFICATION_IN_PROGRESS' && (
                        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#111111]/20 bg-[#891A20]/5 p-3 text-[12px]">
                          <div className="flex items-start gap-2 text-[#111111]">
                            <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5 text-[#891A20]" />
                            <div>
                              <p className="font-eyebrow text-[#891A20]">{recovery.heading}</p>
                              <p className="mt-0.5 text-[#111111]/85">{recovery.guidance}</p>
                            </div>
                          </div>
                          <button
                            type="button"
                            disabled={syncingId === b.id || payingId === b.id || resumingId === b.id}
                            onClick={() => handleSyncPayment(b)}
                            className="inline-flex items-center gap-1.5 bg-[#111111] px-3.5 py-1.5 text-[11.5px] font-medium text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer disabled:opacity-50"
                          >
                            <RefreshCw className={`h-3.5 w-3.5 ${syncingId === b.id ? 'animate-spin' : ''}`} />
                            <span>
                              {syncingId === b.id ? 'Checking Status...' : 'Check Payment Status'}
                            </span>
                          </button>
                        </div>
                      )}

                      {recovery.uiState === 'NEW_RESERVATION_REQUIRED' && (
                        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#111111]/20 pt-3 text-[12px]">
                          <span className="inline-flex items-start gap-1.5 text-[#111111]/80">
                            <Clock className="h-3.5 w-3.5 shrink-0 mt-0.5 text-[#891A20]" />
                            <span>
                              <strong className="font-eyebrow block text-[#111111]">
                                {recovery.heading}
                              </strong>
                              {recovery.guidance}
                            </span>
                          </span>
                          <div className="flex flex-wrap items-center gap-2">
                            {recovery.showResumeButton && (
                              <button
                                type="button"
                                disabled={resumingId === b.id || syncingId === b.id}
                                onClick={() => handleResume(b)}
                                className="inline-flex items-center gap-1.5 bg-[#891A20] px-3.5 py-1.5 text-[11.5px] font-medium text-[#F3F2EE] hover:bg-[#111111] cursor-pointer disabled:opacity-50"
                              >
                                <RotateCw className="h-3.5 w-3.5" />
                                <span>
                                  {resumingId === b.id
                                    ? 'Reserving...'
                                    : 'Resume & Reserve Seat (7m 30s)'}
                                </span>
                              </button>
                            )}
                          </div>
                        </div>
                      )}

                      {recovery.uiState === 'MANUAL_REVIEW_REQUIRED' && (
                        <div className="border-t border-[#891A20]/40 bg-[#891A20]/10 p-3 text-[12px] text-[#891A20]">
                          <div className="flex items-start gap-2">
                            <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
                            <div>
                              <p className="font-eyebrow">{recovery.heading}</p>
                              <p className="mt-0.5">
                                Booking <strong className="font-mono">{b.booking_ref}</strong>:{' '}
                                {recovery.guidance}
                              </p>
                            </div>
                          </div>
                        </div>
                      )}
                    </>
                  );
                })()}

                {b.status === 'CONFIRMED' && (() => {
                  const ticketPayload = bookingToTicketPayload(b);
                  const isOpen = expandedTicketId === b.id;
                  return (
                    <div className="space-y-4 border-t border-[#111111]/20 pt-3 text-[12px]">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <span className="inline-flex items-center gap-1.5 text-[#111111]">
                          <CheckCircle2 className="h-3.5 w-3.5 text-[#891A20]" />
                          <span>
                            Payment confirmed
                            {b.confirmed_at ? ` · ${new Date(b.confirmed_at).toLocaleString()}` : ''}
                            {b.ticket ? ` · Pass ${b.ticket.ticket_code} (${b.ticket.status})` : ''}
                          </span>
                        </span>
                        {ticketPayload && (
                          <button
                            type="button"
                            onClick={() => setExpandedTicketId(isOpen ? null : b.id)}
                            className="inline-flex items-center gap-1.5 bg-[#111111] px-3.5 py-1.5 text-[11.5px] font-medium text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
                          >
                            <QrCode className="h-3.5 w-3.5" />
                            <span>{isOpen ? 'Hide QR Pass' : 'Open Single QR Pass'}</span>
                          </button>
                        )}
                      </div>
                      {isOpen && ticketPayload && <TicketStub ticket={ticketPayload} />}
                    </div>
                  );
                })()}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
