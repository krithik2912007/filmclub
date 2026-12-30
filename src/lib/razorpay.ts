import type { BookingRecord, RazorpayOrderPayload } from '../types/api';
import {
  confirmFreeBooking,
  createPaymentOrder,
  syncBookingPayment,
  verifyPayment,
} from './api-client';

interface RazorpaySuccessResponse {
  razorpay_order_id: string;
  razorpay_payment_id: string;
  razorpay_signature: string;
}

interface RazorpayInstance {
  open: () => void;
  on: (event: string, cb: (resp: { error?: { description?: string } }) => void) => void;
}

declare global {
  interface Window {
    Razorpay?: new (options: Record<string, unknown>) => RazorpayInstance;
  }
}

let scriptPromise: Promise<void> | null = null;

function loadRazorpayScript(): Promise<void> {
  if (typeof window !== 'undefined' && window.Razorpay) {
    return Promise.resolve();
  }
  if (scriptPromise) {
    return scriptPromise;
  }

  scriptPromise = new Promise<void>((resolve, reject) => {
    const script = document.createElement('script');
    script.src = 'https://checkout.razorpay.com/v1/checkout.js';
    script.async = true;
    script.onload = () => resolve();
    script.onerror = () => {
      scriptPromise = null;
      reject(new Error('Failed to load Razorpay Checkout script.'));
    };
    document.body.appendChild(script);
  });

  return scriptPromise;
}

export async function payForBooking(booking: BookingRecord): Promise<BookingRecord> {
  if (booking.amount_paise === 0) {
    const { booking: confirmed } = await confirmFreeBooking(booking.id);
    return confirmed;
  }

  const order: RazorpayOrderPayload = await createPaymentOrder(booking.id);
  if (order.remaining_seconds !== undefined && order.remaining_seconds <= 0) {
    throw new Error(
      'Your 7m 30s seat reservation has expired. Click Resume Registration to reserve a new seat hold before paying.'
    );
  }
  await loadRazorpayScript();

  if (!window.Razorpay) {
    throw new Error('Razorpay Checkout is unavailable in this browser.');
  }

  const checkoutTimeoutSeconds =
    order.remaining_seconds !== undefined && order.remaining_seconds > 0
      ? Math.max(30, order.remaining_seconds)
      : 450;

  const response = await new Promise<RazorpaySuccessResponse>((resolve, reject) => {
    const rzp = new window.Razorpay!({
      key: order.key_id,
      amount: order.amount_paise,
      currency: order.currency,
      name: import.meta.env.VITE_APP_TITLE?.trim() || 'FILM FEST 2027 — Film Club REC',
      description: `${order.event_name} (${order.booking_ref})`,
      order_id: order.razorpay_order_id,
      timeout: checkoutTimeoutSeconds,
      prefill: order.prefill,
      theme: {
        color: '#891A20',
      },
      modal: {
        ondismiss: () => {
          reject(
            new Error(
              'Checkout window closed before confirmation. If money was debited or UPI is still processing, click Check Payment Status instead of paying again.'
            )
          );
        },
      },
      handler: (res: RazorpaySuccessResponse) => {
        resolve(res);
      },
    });

    rzp.on('payment.failed', (failure) => {
      const gatewayDesc = failure?.error?.description?.trim();
      reject(
        new Error(
          gatewayDesc
            ? `${gatewayDesc} If any amount was debited, click Check Payment Status before retrying.`
            : 'Payment did not complete at gateway. If money was debited, click Check Payment Status before retrying.'
        )
      );
    });

    rzp.open();
  });

  try {
    const { booking: verifiedBooking } = await verifyPayment({
      razorpay_order_id: response.razorpay_order_id,
      razorpay_payment_id: response.razorpay_payment_id,
      razorpay_signature: response.razorpay_signature,
    });
    return verifiedBooking;
  } catch (verifyErr) {
    // If client-to-server verify failed after bank approval (e.g., mobile switch / flaky network),
    // immediately query authoritative booking state via sync-payment rather than claiming failure.
    try {
      const synced = await syncBookingPayment(booking.id);
      if (synced.booking.status === 'CONFIRMED') {
        return synced.booking;
      }
      throw new Error(
        synced.message ||
          'Payment verification is in progress. Do not attempt payment again — click Check Payment Status.'
      );
    } catch (syncErr) {
      if (syncErr instanceof Error && syncErr.message !== verifyErr) {
        throw syncErr;
      }
      throw new Error(
        verifyErr instanceof Error
          ? `${verifyErr.message} Do not pay again — click Check Payment Status to verify your transaction.`
          : 'Payment verification is in progress. Do not pay again — click Check Payment Status to verify your transaction.'
      );
    }
  }
}