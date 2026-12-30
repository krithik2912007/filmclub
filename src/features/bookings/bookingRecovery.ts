import type { BookingRecord } from '../../types/api';

export type BookingRecoveryUiState =
  | 'CONFIRMED'
  | 'ACTIVE_HOLD'
  | 'VERIFICATION_IN_PROGRESS'
  | 'NEW_RESERVATION_REQUIRED'
  | 'MANUAL_REVIEW_REQUIRED';

export interface DerivedBookingRecoveryState {
  uiState: BookingRecoveryUiState;
  holdExpired: boolean;
  hasUnresolvedOrder: boolean;
  heading: string;
  guidance: string;
  showPayButton: boolean;
  showCheckStatusButton: boolean;
  showResumeButton: boolean;
  canEditDetails: boolean;
}

export function formatMmSs(totalSeconds: number): string {
  const clamped = Math.max(0, Math.floor(totalSeconds));
  const mins = Math.floor(clamped / 60);
  const secs = clamped % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

export function getLiveRemainingSeconds(
  booking: BookingRecord,
  fetchedAtMs: number,
  nowMs: number
): number {
  if (booking.status !== 'PENDING_PAYMENT') return 0;
  if (typeof booking.remaining_seconds === 'number') {
    const elapsed = Math.max(0, Math.floor((nowMs - fetchedAtMs) / 1000));
    return Math.max(0, booking.remaining_seconds - elapsed);
  }
  if (booking.reservation_expires_at) {
    return Math.max(
      0,
      Math.floor((new Date(booking.reservation_expires_at).getTime() - nowMs) / 1000)
    );
  }
  return 0;
}

export function deriveBookingRecoveryState(
  booking: BookingRecord,
  remainingSec: number
): DerivedBookingRecoveryState {
  const holdExpired = booking.status === 'PENDING_PAYMENT' && remainingSec <= 0;
  const hasUnresolvedOrder = Boolean(
    booking.has_unresolved_payment ||
      booking.has_authorized_payment ||
      booking.status === 'PAYMENT_UNCERTAIN'
  );

  if (booking.status === 'CONFIRMED') {
    return {
      uiState: 'CONFIRMED',
      holdExpired: false,
      hasUnresolvedOrder: false,
      heading: 'PAYMENT CONFIRMED',
      guidance: 'Your booking is confirmed and your official QR pass is ready.',
      showPayButton: false,
      showCheckStatusButton: false,
      showResumeButton: false,
      canEditDetails: false,
    };
  }

  if (booking.status === 'MANUAL_REVIEW_REQUIRED') {
    return {
      uiState: 'MANUAL_REVIEW_REQUIRED',
      holdExpired: true,
      hasUnresolvedOrder: false,
      heading: 'PAYMENT REQUIRES ADMINISTRATOR REVIEW',
      guidance:
        'Payment requires administrator review (for example, late capture after capacity filled or duplicate capture protection). Do not pay again — online cancellations and refunds are disabled per college policy; contact Film Club REC organizers with your booking reference.',
      showPayButton: false,
      showCheckStatusButton: false,
      showResumeButton: false,
      canEditDetails: false,
    };
  }

  if (
    booking.status === 'PAYMENT_UNCERTAIN' ||
    Boolean(booking.has_authorized_payment) ||
    (booking.status === 'PENDING_PAYMENT' && holdExpired && hasUnresolvedOrder)
  ) {
    return {
      uiState: 'VERIFICATION_IN_PROGRESS',
      holdExpired,
      hasUnresolvedOrder: true,
      heading: 'PAYMENT VERIFICATION IN PROGRESS',
      guidance:
        'Do not attempt payment again while your previous transaction is being checked with Razorpay. Your reservation remains protected until gateway status is confirmed.',
      showPayButton: false,
      showCheckStatusButton: true,
      showResumeButton: false,
      canEditDetails: false,
    };
  }

  if (booking.status === 'PENDING_PAYMENT' && !holdExpired) {
    return {
      uiState: 'ACTIVE_HOLD',
      holdExpired: false,
      hasUnresolvedOrder,
      heading: `BOOKING SAVED · SEAT HELD FOR ${formatMmSs(remainingSec)}`,
      guidance: hasUnresolvedOrder
        ? 'An order has already been initiated for this reservation. If you already completed payment or money was debited, click Check Payment Status instead of paying again.'
        : `${booking.members.length} participant(s) saved and seat held for 7m 30s. Complete server-verified Razorpay checkout to confirm this booking and issue your single QR ticket.`,
      showPayButton: true,
      showCheckStatusButton: booking.amount_paise > 0,
      showResumeButton: false,
      canEditDetails: true,
    };
  }

  return {
    uiState: 'NEW_RESERVATION_REQUIRED',
    holdExpired: true,
    hasUnresolvedOrder: false,
    heading: 'PAYMENT NOT COMPLETED — A NEW RESERVATION IS REQUIRED',
    guidance:
      'No active hold or completed payment was recorded for this reservation. Your details are saved — click Resume & Reserve Seat to lock a fresh 7m 30s hold before retrying checkout.',
    showPayButton: false,
    showCheckStatusButton: false,
    showResumeButton: booking.can_resume ?? true,
    canEditDetails: false,
  };
}
