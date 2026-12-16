import type { BookingRecord, RazorpayOrderPayload } from '../types/api';
import {
  confirmFreeBooking,
  createPaymentOrder,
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
  await loadRazorpayScript();

  if (!window.Razorpay) {
    throw new Error('Razorpay Checkout is unavailable in this browser.');
  }

  const response = await new Promise<RazorpaySuccessResponse>((resolve, reject) => {
    const rzp = new window.Razorpay!({
      key: order.key_id,
      amount: order.amount_paise,
      currency: order.currency,
      name: import.meta.env.VITE_APP_TITLE?.trim() || 'FILM FEST 2027 — Film Club REC',
      description: `${order.event_name} (${order.booking_ref})`,
      order_id: order.razorpay_order_id,
      prefill: order.prefill,
      theme: {
        color: '#891A20',
      },
      modal: {
        ondismiss: () => {
          reject(new Error('Payment window closed before completion.'));
        },
      },
      handler: (res: RazorpaySuccessResponse) => {
        resolve(res);
      },
    });

    rzp.on('payment.failed', (failure) => {
      reject(
        new Error(
          failure?.error?.description || 'Payment failed at gateway. Please retry or check My Bookings.'
        )
      );
    });

    rzp.open();
  });

  const { booking: verifiedBooking } = await verifyPayment({
    razorpay_order_id: response.razorpay_order_id,
    razorpay_payment_id: response.razorpay_payment_id,
    razorpay_signature: response.razorpay_signature,
  });

  return verifiedBooking;
}