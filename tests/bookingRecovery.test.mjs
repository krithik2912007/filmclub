import test from 'node:test';
import assert from 'node:assert/strict';

import {
  deriveBookingRecoveryState,
  formatMmSs,
  getLiveRemainingSeconds,
} from '../src/features/bookings/bookingRecovery.ts';

function makeBooking(overrides = {}) {
  return {
    id: '00000000-0000-0000-0000-000000000001',
    booking_ref: 'FF27-TEST001',
    event: {
      id: 1,
      slug: 'test-event',
      official_name: 'TEST EVENT',
      short_name: 'Test',
    },
    team_name: 'Crew One',
    booking_type: 'TEAM',
    status: 'PENDING_PAYMENT',
    amount_paise: 30000,
    amount_rupees: 300,
    currency: 'INR',
    submission_link: '',
    reservation_expires_at: new Date(Date.now() + 300_000).toISOString(),
    remaining_seconds: 300,
    has_unresolved_payment: false,
    has_authorized_payment: false,
    can_resume: false,
    confirmed_at: null,
    created_at: new Date().toISOString(),
    members: [{ full_name: 'Leader', email: 'leader@rec.edu', phone: '9876543210', college: 'REC' }],
    ticket: null,
    ...overrides,
  };
}

test('formatMmSs and getLiveRemainingSeconds compute live hold countdown cleanly', () => {
  assert.equal(formatMmSs(450), '07:30');
  assert.equal(formatMmSs(0), '00:00');
  const b = makeBooking({ remaining_seconds: 120 });
  assert.equal(getLiveRemainingSeconds(b, 1000, 16_000), 105);
  assert.equal(getLiveRemainingSeconds(makeBooking({ status: 'CONFIRMED' }), 1000, 2000), 0);
});

test('active hold shows Pay and Check Payment Status without false expiry', () => {
  const state = deriveBookingRecoveryState(makeBooking({ remaining_seconds: 120 }), 120);
  assert.equal(state.uiState, 'ACTIVE_HOLD');
  assert.equal(state.heading, 'BOOKING SAVED · SEAT HELD FOR 02:00');
  assert.equal(state.showPayButton, true);
  assert.equal(state.showCheckStatusButton, true);
  assert.equal(state.showResumeButton, false);
  assert.equal(state.canEditDetails, true);
});

test('elapsed hold with unresolved Razorpay order shows Payment verification in progress, NOT Hold expired', () => {
  const state = deriveBookingRecoveryState(
    makeBooking({
      status: 'PENDING_PAYMENT',
      remaining_seconds: 0,
      has_unresolved_payment: true,
    }),
    0
  );
  assert.equal(state.uiState, 'VERIFICATION_IN_PROGRESS');
  assert.equal(state.heading, 'PAYMENT VERIFICATION IN PROGRESS');
  assert.match(state.guidance, /Do not attempt payment again/i);
  assert.doesNotMatch(state.heading, /HOLD EXPIRED/i);
  assert.equal(state.showPayButton, false);
  assert.equal(state.showResumeButton, false);
  assert.equal(state.showCheckStatusButton, true);
  assert.equal(state.canEditDetails, false);
});

test('authorized payment or PAYMENT_UNCERTAIN forces verification-in-progress and disables Pay/Resume', () => {
  const authState = deriveBookingRecoveryState(
    makeBooking({
      status: 'PENDING_PAYMENT',
      remaining_seconds: 90,
      has_unresolved_payment: true,
      has_authorized_payment: true,
    }),
    90
  );
  assert.equal(authState.uiState, 'VERIFICATION_IN_PROGRESS');
  assert.equal(authState.heading, 'PAYMENT VERIFICATION IN PROGRESS');
  assert.equal(authState.showPayButton, false);
  assert.equal(authState.showResumeButton, false);
  assert.equal(authState.showCheckStatusButton, true);
});

test('conclusively expired or failed booking shows Payment not completed — a new reservation is required', () => {
  for (const status of ['EXPIRED', 'PAYMENT_FAILED']) {
    const state = deriveBookingRecoveryState(
      makeBooking({ status, can_resume: true, has_unresolved_payment: false }),
      0
    );
    assert.equal(state.uiState, 'NEW_RESERVATION_REQUIRED');
    assert.equal(state.heading, 'PAYMENT NOT COMPLETED — A NEW RESERVATION IS REQUIRED');
    assert.equal(state.showResumeButton, true);
    assert.equal(state.showPayButton, false);
    assert.equal(state.showCheckStatusButton, false);
  }
});

test('confirmed and manual review bookings present clear terminal/review states without pay or resume buttons', () => {
  const confirmed = deriveBookingRecoveryState(makeBooking({ status: 'CONFIRMED' }), 0);
  assert.equal(confirmed.uiState, 'CONFIRMED');
  assert.equal(confirmed.heading, 'PAYMENT CONFIRMED');
  assert.equal(confirmed.showPayButton, false);
  assert.equal(confirmed.showResumeButton, false);
  assert.equal(confirmed.showCheckStatusButton, false);

  const review = deriveBookingRecoveryState(makeBooking({ status: 'MANUAL_REVIEW_REQUIRED' }), 0);
  assert.equal(review.uiState, 'MANUAL_REVIEW_REQUIRED');
  assert.equal(review.heading, 'PAYMENT REQUIRES ADMINISTRATOR REVIEW');
  assert.equal(review.showPayButton, false);
  assert.equal(review.showResumeButton, false);
  assert.equal(review.showCheckStatusButton, false);
});
