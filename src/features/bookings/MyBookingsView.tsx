import React, { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, Clock, CreditCard, LogOut, QrCode, RefreshCw, X } from 'lucide-react';
import type { AuthUser, BookingRecord } from '../../types/api';
import { cancelBooking, fetchMyBookings, logoutUser } from '../../lib/api-client';
import { payForBooking } from '../../lib/razorpay';
import { bookingToTicketPayload, TicketStub } from '../../components/TicketStub';
import { ConfirmDialog } from '../../components/ConfirmDialog';

interface MyBookingsViewProps {
  currentUser: AuthUser;
  onLogout: () => void;
  onGoToEvents: () => void;
  onClose: () => void;
}

export const MyBookingsView: React.FC<MyBookingsViewProps> = ({
  currentUser,
  onLogout,
  onGoToEvents,
  onClose,
}) => {
  const [bookings, setBookings] = useState<BookingRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [payingId, setPayingId] = useState<string | null>(null);
  const [cancellingId, setCancellingId] = useState<string | null>(null);
  const [cancelTarget, setCancelTarget] = useState<BookingRecord | null>(null);
  const [cancelError, setCancelError] = useState('');
  const [expandedTicketId, setExpandedTicketId] = useState<string | null>(null);
  const [error, setError] = useState('');

  const loadBookings = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const list = await fetchMyBookings();
      setBookings(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load bookings.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadBookings();
  }, [loadBookings]);

  const handleCancelRequest = (b: BookingRecord) => {
    setCancelError('');
    setCancelTarget(b);
  };

  const handleConfirmCancel = async () => {
    if (!cancelTarget) return;
    setCancelError('');
    setCancellingId(cancelTarget.id);
    try {
      await cancelBooking(cancelTarget.id);
      setCancelTarget(null);
      await loadBookings();
    } catch (err) {
      setCancelError(err instanceof Error ? err.message : 'Cancel failed.');
    } finally {
      setCancellingId(null);
    }
  };

  const handlePay = async (b: BookingRecord) => {
    setError('');
    setPayingId(b.id);
    try {
      await payForBooking(b);
      await loadBookings();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Payment verification failed.');
      await loadBookings();
    } finally {
      setPayingId(null);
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
              PARTICIPANT DASHBOARD · {currentUser.email}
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

                {(b.status === 'PENDING_PAYMENT' || b.status === 'PAYMENT_FAILED') && (
                  <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#111111]/20 pt-3 text-[12px]">
                    <span className="inline-flex items-center gap-1.5 text-[#111111]/75">
                      <Clock className="h-3.5 w-3.5 text-[#891A20]" />
                      <span>
                        {b.status === 'PAYMENT_FAILED'
                          ? 'Previous payment attempt failed. Retry checkout or cancel.'
                          : 'Awaiting server-verified Razorpay checkout to confirm slot.'}
                      </span>
                    </span>
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        disabled={payingId === b.id || cancellingId === b.id}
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
                      <button
                        type="button"
                        disabled={payingId === b.id || cancellingId === b.id}
                        onClick={() => handleCancelRequest(b)}
                        className="border border-[#111111]/40 px-3 py-1.5 text-[11.5px] font-medium hover:border-[#891A20] hover:text-[#891A20] cursor-pointer disabled:opacity-50"
                      >
                        {cancellingId === b.id ? 'Cancelling...' : 'Cancel'}
                      </button>
                    </div>
                  </div>
                )}

                {b.status === 'CONFIRMED' && (() => {
                  const ticketPayload = bookingToTicketPayload(b);
                  const isOpen = expandedTicketId === b.id;
                  return (
                    <div className="space-y-4 border-t border-[#111111]/20 pt-3 text-[12px]">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <span className="inline-flex items-center gap-1.5 text-[#111111]">
                          <CheckCircle2 className="h-3.5 w-3.5 text-[#891A20]" />
                          <span>
                            Confirmed{b.confirmed_at ? ` · ${new Date(b.confirmed_at).toLocaleString()}` : ''}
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

      <ConfirmDialog
        isOpen={Boolean(cancelTarget)}
        title="Cancel Pending Booking?"
        description={
          cancelTarget
            ? `Are you sure you want to cancel ${cancelTarget.booking_ref} for ${cancelTarget.event.official_name}? Your reserved slot will be released immediately.`
            : ''
        }
        confirmLabel="Cancel Booking"
        cancelLabel="Keep Booking"
        variant="danger"
        loading={Boolean(cancellingId)}
        error={cancelError}
        onConfirm={handleConfirmCancel}
        onCancel={() => {
          if (!cancellingId) {
            setCancelTarget(null);
            setCancelError('');
          }
        }}
      />
    </div>
  );
};
