import type {
  AdminOpsHealthResponse,
  AuditLogItem,
  AuthUser,
  AuthorizedPaymentRecord,
  BookingCreateInput,
  BookingInvestigationResponse,
  BookingPaymentSyncResponse,
  BookingRecord,
  BookingResumeInput,
  BookingUpdateInput,
  CheckInAdmitResponse,
  CheckInLookupResponse,
  CheckInStatsResponse,
  EmailOutboxPaginatedResponse,
  EventCoordinatorSummary,
  FailedWebhookRecord,
  FestivalEvent,
  FestivalSiteSettings,
  FinanceSummaryResponse,
  FinancialEventRecord,
  PaginatedResponse,
  PaymentHealthResponse,
  PaymentOrderAttemptRecord,
  RazorpayOrderPayload,
  ReconciliationRunRecord,
  ScheduleResponse,
  TicketRecord,
} from '../types/api';

import { broadcastAuthEvent } from './authSync';

const API_BASE = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/$/, '');
let cachedCsrfToken: string | null = null;
let authRejectionListener: ((status: 401 | 403) => void) | null = null;

export function setAuthRejectionListener(
  listener: ((status: 401 | 403) => void) | null
): void {
  authRejectionListener = listener;
}

function shouldNotifyAuthRejection(path: string, status: number): status is 401 | 403 {
  if (status !== 401 && status !== 403) return false;
  return !path.startsWith('/api/auth/');
}

export function resetCachedCsrfToken(): void {
  cachedCsrfToken = null;
}

function getCookie(name: string): string | null {
  const match = document.cookie.match(new RegExp(`(^|;\\s*)${name}=([^;]*)`));
  return match ? decodeURIComponent(match[2]) : null;
}

async function apiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const method = (init.method || 'GET').toUpperCase();

  if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
    const csrf = getCookie('csrftoken') || cachedCsrfToken;
    if (csrf) headers.set('X-CSRFToken', csrf);
    if (!(init.body instanceof FormData) && !headers.has('Content-Type')) {
      headers.set('Content-Type', 'application/json');
    }
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
    credentials: 'include',
  });

  if (res.status === 204) {
    return undefined as T;
  }

  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text || 'Unexpected server response.' };
  }

  if (!res.ok) {
    if (shouldNotifyAuthRejection(path, res.status)) {
      authRejectionListener?.(res.status);
    }
    const msg =
      (data as { detail?: string })?.detail ||
      (typeof data === 'object' && data !== null
        ? Object.entries(data as Record<string, unknown>)
            .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(', ') : String(v)}`)
            .join(' · ')
        : `Request failed (${res.status})`);
    throw new Error(msg);
  }

  return data as T;
}

export async function ensureCsrfCookie(): Promise<void> {
  const res = await apiRequest<{ detail: string; csrfToken?: string }>('/api/auth/csrf/');
  if (res?.csrfToken) {
    cachedCsrfToken = res.csrfToken;
  }
}

export async function fetchMe(): Promise<{ authenticated: boolean; user: AuthUser | null }> {
  return apiRequest('/api/auth/me/');
}

export async function signupUser(payload: {
  full_name: string;
  email: string;
  phone: string;
  password: string;
}): Promise<{
  detail: string;
  verification_required: boolean;
  expires_in_seconds?: number;
  resend_cooldown_seconds?: number;
}> {
  await ensureCsrfCookie();
  return apiRequest('/api/auth/signup/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function sendOtp(
  email: string,
  purpose: 'SIGNUP_VERIFY' | 'LOGIN_OTP' | 'PASSWORD_RESET'
): Promise<{
  detail: string;
  expires_in_seconds?: number;
  resend_cooldown_seconds?: number;
}> {
  await ensureCsrfCookie();
  return apiRequest('/api/auth/otp/send/', {
    method: 'POST',
    body: JSON.stringify({ email, purpose }),
  });
}

export async function verifyOtp(
  email: string,
  code: string,
  purpose: 'SIGNUP_VERIFY' | 'LOGIN_OTP' = 'SIGNUP_VERIFY'
): Promise<{ authenticated: boolean; user: AuthUser }> {
  await ensureCsrfCookie();
  const res = await apiRequest<{ authenticated: boolean; user: AuthUser }>('/api/auth/otp/verify/', {
    method: 'POST',
    body: JSON.stringify({ email, code, purpose }),
  });
  if (res.authenticated) {
    resetCachedCsrfToken();
    broadcastAuthEvent('login');
  }
  return res;
}

export async function resetPassword(
  email: string,
  code: string,
  new_password: string
): Promise<{ detail: string }> {
  await ensureCsrfCookie();
  const res = await apiRequest<{ detail: string }>('/api/auth/password-reset/', {
    method: 'POST',
    body: JSON.stringify({ email, code, new_password }),
  });
  resetCachedCsrfToken();
  broadcastAuthEvent('logout');
  return res;
}

export async function requestPasswordResetLink(
  email: string
): Promise<{ detail: string; expires_in_seconds?: number }> {
  await ensureCsrfCookie();
  return apiRequest('/api/auth/password-reset/request/', {
    method: 'POST',
    body: JSON.stringify({ email }),
  });
}

export async function confirmPasswordResetToken(
  token: string,
  new_password: string,
  confirm_password: string
): Promise<{ detail: string }> {
  await ensureCsrfCookie();
  const res = await apiRequest<{ detail: string }>('/api/auth/password-reset/confirm/', {
    method: 'POST',
    body: JSON.stringify({ token, new_password, confirm_password }),
  });
  resetCachedCsrfToken();
  broadcastAuthEvent('logout');
  return res;
}

export async function loginUser(
  email: string,
  password: string
): Promise<{ authenticated: boolean; user: AuthUser }> {
  await ensureCsrfCookie();
  const res = await apiRequest<{ authenticated: boolean; user: AuthUser }>('/api/auth/login/', {
    method: 'POST',
    body: JSON.stringify({ email, password }),
  });
  resetCachedCsrfToken();
  broadcastAuthEvent('login');
  return res;
}

export async function loginWithGoogle(
  credential: string
): Promise<{ authenticated: boolean; user: AuthUser }> {
  await ensureCsrfCookie();
  const res = await apiRequest<{ authenticated: boolean; user: AuthUser }>('/api/auth/google/', {
    method: 'POST',
    body: JSON.stringify({ credential }),
  });
  resetCachedCsrfToken();
  broadcastAuthEvent('login');
  return res;
}

export async function logoutUser(): Promise<void> {
  await ensureCsrfCookie();
  await apiRequest('/api/auth/logout/', { method: 'POST' });
  resetCachedCsrfToken();
  broadcastAuthEvent('logout');
}

export async function fetchPublicEvents(): Promise<FestivalEvent[]> {
  return apiRequest('/api/events/');
}

export async function fetchPublicEventDetail(slug: string): Promise<FestivalEvent> {
  return apiRequest(`/api/events/${encodeURIComponent(slug)}/`);
}

export async function fetchPublicSchedule(): Promise<ScheduleResponse> {
  return apiRequest('/api/schedule/');
}

export async function fetchPublicSiteSettings(): Promise<FestivalSiteSettings> {
  return apiRequest('/api/site-settings/');
}

export async function fetchAdminSiteSettings(): Promise<FestivalSiteSettings> {
  return apiRequest('/api/admin/site-settings/');
}

export async function updateAdminSiteSettings(formData: FormData): Promise<FestivalSiteSettings> {
  await ensureCsrfCookie();
  return apiRequest('/api/admin/site-settings/', {
    method: 'PATCH',
    body: formData,
  });
}

export async function fetchAdminEvents(): Promise<FestivalEvent[]> {
  return apiRequest('/api/admin/events/');
}

export async function createAdminEvent(formData: FormData): Promise<FestivalEvent> {
  await ensureCsrfCookie();
  return apiRequest('/api/admin/events/', {
    method: 'POST',
    body: formData,
  });
}

export async function updateAdminEvent(id: number, formData: FormData): Promise<FestivalEvent> {
  await ensureCsrfCookie();
  return apiRequest(`/api/admin/events/${id}/`, {
    method: 'PATCH',
    body: formData,
  });
}

export async function deleteAdminEvent(id: number): Promise<void> {
  await ensureCsrfCookie();
  await apiRequest(`/api/admin/events/${id}/`, {
    method: 'DELETE',
  });
}

export async function createBooking(payload: BookingCreateInput): Promise<BookingRecord> {
  await ensureCsrfCookie();
  return apiRequest('/api/bookings/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function fetchMyBookings(): Promise<BookingRecord[]> {
  return apiRequest('/api/bookings/mine/');
}

export async function updateBooking(
  id: string,
  payload: BookingUpdateInput
): Promise<BookingRecord> {
  await ensureCsrfCookie();
  return apiRequest(`/api/bookings/${id}/`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });
}

export async function resumeBooking(
  id: string,
  payload?: BookingResumeInput
): Promise<BookingRecord> {
  await ensureCsrfCookie();
  return apiRequest(`/api/bookings/${id}/resume/`, {
    method: 'POST',
    body: JSON.stringify(payload ?? {}),
  });
}

export async function syncBookingPayment(id: string): Promise<BookingPaymentSyncResponse> {
  await ensureCsrfCookie();
  return apiRequest(`/api/bookings/${id}/sync-payment/`, {
    method: 'POST',
    body: JSON.stringify({}),
  });
}

export async function createPaymentOrder(bookingId: string): Promise<RazorpayOrderPayload> {
  await ensureCsrfCookie();
  return apiRequest('/api/payments/orders/', {
    method: 'POST',
    body: JSON.stringify({ booking_id: bookingId }),
  });
}

export async function verifyPayment(payload: {
  razorpay_order_id: string;
  razorpay_payment_id: string;
  razorpay_signature: string;
}): Promise<{ booking: BookingRecord }> {
  await ensureCsrfCookie();
  return apiRequest('/api/payments/verify/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function confirmFreeBooking(bookingId: string): Promise<{ booking: BookingRecord }> {
  await ensureCsrfCookie();
  return apiRequest('/api/payments/free-confirm/', {
    method: 'POST',
    body: JSON.stringify({ booking_id: bookingId }),
  });
}

async function checkInRequest<T>(path: string, payload: {
  qr_payload?: string;
  ticket_code?: string;
  event_slug?: string;
}): Promise<T> {
  await ensureCsrfCookie();
  const headers = new Headers();
  const csrf = getCookie('csrftoken') || cachedCsrfToken;
  if (csrf) headers.set('X-CSRFToken', csrf);
  headers.set('Content-Type', 'application/json');

  const res = await fetch(`${API_BASE}${path}`, {
    method: 'POST',
    headers,
    credentials: 'include',
    body: JSON.stringify(payload),
  });
  const data = (await res.json()) as T & { detail?: string };
  if (res.status === 401 || res.status === 403 || res.status >= 500) {
    if (shouldNotifyAuthRejection(path, res.status)) {
      authRejectionListener?.(res.status);
    }
    throw new Error(data.detail || `Check-in request failed (${res.status})`);
  }
  return data;
}

export async function lookupTicketCheckIn(payload: {
  qr_payload?: string;
  ticket_code?: string;
  event_slug?: string;
}): Promise<CheckInLookupResponse> {
  return checkInRequest<CheckInLookupResponse>('/api/checkin/lookup/', payload);
}

export async function admitTicketCheckIn(payload: {
  qr_payload?: string;
  ticket_code?: string;
  event_slug?: string;
}): Promise<CheckInAdmitResponse> {
  return checkInRequest<CheckInAdmitResponse>('/api/checkin/admit/', payload);
}

export async function fetchCheckInStats(): Promise<CheckInStatsResponse> {
  return apiRequest('/api/checkin/stats/');
}

export async function fetchAdminBookings(params?: {
  event_slug?: string;
  status?: string;
  q?: string;
  page?: number;
  page_size?: number;
}): Promise<PaginatedResponse<BookingRecord>> {
  const qs = new URLSearchParams();
  if (params?.event_slug) qs.set('event_slug', params.event_slug);
  if (params?.status) qs.set('status', params.status);
  if (params?.q) qs.set('q', params.q);
  if (params?.page) qs.set('page', String(params.page));
  if (params?.page_size) qs.set('page_size', String(params.page_size));
  const query = qs.toString();
  return apiRequest(`/api/admin/bookings/${query ? `?${query}` : ''}`);
}

export async function fetchAdminBookingInvestigation(
  bookingId: string
): Promise<BookingInvestigationResponse> {
  return apiRequest(`/api/admin/bookings/${bookingId}/investigation/`);
}

export async function postAdminBookingInvestigationNote(
  bookingId: string,
  note: string
): Promise<AuditLogItem> {
  await ensureCsrfCookie();
  return apiRequest(`/api/admin/bookings/${bookingId}/investigation-note/`, {
    method: 'POST',
    body: JSON.stringify({ note }),
  });
}

export async function revokeAdminTicket(
  ticketId: string,
  reason: string
): Promise<TicketRecord> {
  await ensureCsrfCookie();
  return apiRequest(`/api/admin/tickets/${ticketId}/revoke/`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  });
}

export function getAdminBookingsCsvUrl(params?: {
  event_slug?: string;
  status?: string;
  q?: string;
}): string {
  const qs = new URLSearchParams();
  if (params?.event_slug) qs.set('event_slug', params.event_slug);
  if (params?.status) qs.set('status', params.status);
  if (params?.q) qs.set('q', params.q);
  const query = qs.toString();
  return `${API_BASE}/api/admin/bookings/export.csv${query ? `?${query}` : ''}`;
}

export async function fetchFinanceSummary(): Promise<FinanceSummaryResponse> {
  return apiRequest('/api/admin/finance/summary/');
}

export async function reconcileAdminPayments(olderThanMinutes = 0): Promise<{
  checked: number;
  confirmed: number;
  manual_review: number;
  uncertain: number;
  expired: number;
  recovered_orders?: number;
  errors: number;
  skipped_overlap?: boolean;
  stopped_early?: boolean;
}> {
  await ensureCsrfCookie();
  return apiRequest('/api/admin/payments/reconcile/', {
    method: 'POST',
    body: JSON.stringify({ older_than_minutes: olderThanMinutes }),
  });
}

export async function fetchAdminUsers(q = ''): Promise<AuthUser[]> {
  const qs = q ? `?q=${encodeURIComponent(q)}` : '';
  return apiRequest(`/api/admin/users/${qs}`);
}

export async function fetchAdminUsersPage(params?: {
  q?: string;
  page?: number;
  page_size?: number;
}): Promise<PaginatedResponse<AuthUser>> {
  const qs = new URLSearchParams();
  if (params?.q) qs.set('q', params.q);
  qs.set('page', String(params?.page ?? 1));
  qs.set('page_size', String(params?.page_size ?? 25));
  return apiRequest(`/api/admin/users/?${qs.toString()}`);
}

export async function fetchAdminCoordinators(q = ''): Promise<EventCoordinatorSummary[]> {
  const qs = q ? `?q=${encodeURIComponent(q)}` : '';
  return apiRequest(`/api/admin/coordinators/${qs}`);
}

export async function updateUserRole(
  userId: number,
  role: string,
  reason = ''
): Promise<AuthUser> {
  await ensureCsrfCookie();
  return apiRequest(`/api/admin/users/${userId}/role/`, {
    method: 'PATCH',
    body: JSON.stringify({ role, reason }),
  });
}

export async function fetchOutboxItems(params?: {
  page?: number;
  page_size?: number;
  status?: string;
}): Promise<EmailOutboxPaginatedResponse> {
  const qs = new URLSearchParams();
  if (params?.page) qs.set('page', String(params.page));
  if (params?.page_size) qs.set('page_size', String(params.page_size));
  if (params?.status) qs.set('status', params.status);
  const query = qs.toString();
  return apiRequest(`/api/admin/outbox/${query ? `?${query}` : ''}`);
}

export async function flushOutboxItems(): Promise<{ checked: number; sent: number; failed: number }> {
  await ensureCsrfCookie();
  return apiRequest('/api/admin/outbox/flush/', { method: 'POST' });
}

export async function fetchAuditLogs(params?: {
  target_type?: string;
  target_id?: string;
  q?: string;
}): Promise<AuditLogItem[]> {
  const qs = new URLSearchParams();
  if (params?.target_type) qs.set('target_type', params.target_type);
  if (params?.target_id) qs.set('target_id', params.target_id);
  if (params?.q) qs.set('q', params.q);
  const query = qs.toString();
  return apiRequest(`/api/admin/audit-logs/${query ? `?${query}` : ''}`);
}

export async function fetchAdminOpsHealth(): Promise<AdminOpsHealthResponse> {
  return apiRequest('/api/admin/ops/health/');
}

export async function fetchPaymentHealth(): Promise<PaymentHealthResponse> {
  return apiRequest('/api/admin/payments/health/');
}

export async function fetchAuthorizedPayments(): Promise<{
  count: number;
  results: AuthorizedPaymentRecord[];
}> {
  return apiRequest('/api/admin/payments/authorized/');
}

export async function fetchPaymentOrderAttempts(params?: {
  status?: string;
  booking_ref?: string;
  page?: number;
  page_size?: number;
}): Promise<PaginatedResponse<PaymentOrderAttemptRecord>> {
  const qs = new URLSearchParams();
  if (params?.status) qs.set('status', params.status);
  if (params?.booking_ref) qs.set('booking_ref', params.booking_ref);
  if (params?.page) qs.set('page', String(params.page));
  if (params?.page_size) qs.set('page_size', String(params.page_size));
  const query = qs.toString();
  return apiRequest(`/api/admin/payments/order-attempts/${query ? `?${query}` : ''}`);
}

export async function fetchFinancialEvents(params?: {
  resolution_status?: string;
  event_type?: string;
  booking_ref?: string;
  page?: number;
  page_size?: number;
}): Promise<PaginatedResponse<FinancialEventRecord>> {
  const qs = new URLSearchParams();
  if (params?.resolution_status) qs.set('resolution_status', params.resolution_status);
  if (params?.event_type) qs.set('event_type', params.event_type);
  if (params?.booking_ref) qs.set('booking_ref', params.booking_ref);
  if (params?.page) qs.set('page', String(params.page));
  if (params?.page_size) qs.set('page_size', String(params.page_size));
  const query = qs.toString();
  return apiRequest(`/api/admin/payments/financial-events/${query ? `?${query}` : ''}`);
}

export async function acknowledgeFinancialEvent(
  eventId: string,
  reason: string
): Promise<FinancialEventRecord> {
  await ensureCsrfCookie();
  return apiRequest(`/api/admin/payments/financial-events/${eventId}/acknowledge/`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  });
}

export async function fetchFailedWebhooks(params?: {
  state?: 'all' | 'active' | 'reviewed';
  page?: number;
  page_size?: number;
}): Promise<PaginatedResponse<FailedWebhookRecord>> {
  const qs = new URLSearchParams();
  if (params?.state) qs.set('state', params.state);
  if (params?.page) qs.set('page', String(params.page));
  if (params?.page_size) qs.set('page_size', String(params.page_size));
  const query = qs.toString();
  return apiRequest(`/api/admin/payments/webhooks/failed/${query ? `?${query}` : ''}`);
}

export async function acknowledgeFailedWebhook(
  webhookId: number,
  reason: string
): Promise<FailedWebhookRecord> {
  await ensureCsrfCookie();
  return apiRequest(`/api/admin/payments/webhooks/${webhookId}/acknowledge/`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  });
}

export async function fetchReconciliationRuns(params?: {
  page?: number;
  page_size?: number;
}): Promise<PaginatedResponse<ReconciliationRunRecord>> {
  const qs = new URLSearchParams();
  if (params?.page) qs.set('page', String(params.page));
  if (params?.page_size) qs.set('page_size', String(params.page_size));
  const query = qs.toString();
  return apiRequest(`/api/admin/payments/reconciliation-runs/${query ? `?${query}` : ''}`);
}
