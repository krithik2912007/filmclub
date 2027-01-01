export interface PullQuote {
  publication: string;
  quoteLine1: string;
  quoteLine2: string;
  stars: number;
}

export interface JudgingCriterion {
  label: string;
  weight: string;
}

export interface EventHighlightCard {
  id?: string;
  title: string;
  value: string;
}

export type EventContentSectionType =
  | 'overview'
  | 'format'
  | 'rounds'
  | 'rules'
  | 'criteria'
  | 'submission'
  | 'eligibility'
  | 'prizes'
  | 'additional';

export interface EventContentSection {
  id: string;
  type: EventContentSectionType;
  heading: string;
  body: string;
  items: string[];
  criteria: JudgingCriterion[];
  cards?: EventHighlightCard[];
}

export interface FestivalSiteSettings {
  homepage_bg_desktop_resolved: string | null;
  homepage_bg_mobile_resolved: string | null;
  updated_by_email?: string;
  updated_at?: string | null;
}

export interface EventCoordinatorSummary {
  id: number;
  full_name: string;
  email: string;
}

export type RegistrationMode = 'TEAM' | 'INDIVIDUAL';
export type CapacityUnit = 'BOOKINGS' | 'PARTICIPANTS';
export type FestivalDay = 'DAY_1' | 'DAY_2' | 'UNSCHEDULED';
export type DiscMotif = 'cinewars' | 'nalaiya' | 'script' | 'lens' | 'maven' | 'spoof';
export type TitleFont = 'condensed' | 'bodoni' | 'syne' | 'serif' | 'grotesque' | 'stencil';

export interface FestivalEvent {
  id: number;
  slug: string;
  official_name: string;
  short_name: string;
  code: string;
  category: string;
  edition: string;
  format_label: string;
  tagline: string;
  description?: string;
  registration_mode: RegistrationMode;
  fee_paise: number;
  fee_rupees: number;
  currency: string;
  capacity: number | null;
  capacity_unit?: CapacityUnit;
  remaining_capacity?: number | null;
  occupied_bookings?: number;
  occupied_participants?: number;
  pending_bookings_count?: number;
  pending_participants_count?: number;
  min_team_size: number | null;
  max_team_size: number | null;
  team_label: string;
  allow_cross_college: boolean;
  requires_submission_link: boolean;
  submission_link_label: string;
  submission_link_placeholder: string;
  registration_opens_at: string | null;
  registration_closes_at: string | null;
  is_published: boolean;
  is_registration_open: boolean;
  day: FestivalDay;
  day_label: string;
  start_at: string | null;
  end_at: string | null;
  time_slot_label: string;
  venue: string;
  is_schedule_published: boolean;
  schedule_display: string;
  coordinators: string[];
  assigned_coordinator_ids?: number[];
  assigned_coordinator_details?: EventCoordinatorSummary[];
  content_sections?: EventContentSection[];
  eligibility?: string;
  rules?: string[];
  judging_criteria?: JudgingCriterion[];
  pull_quotes?: PullQuote[];
  prize_pool: string;
  display_order: number;
  disc_image_resolved: string | null;
  disc_image_url?: string;
  hero_bg_desktop_resolved: string | null;
  hero_bg_mobile_resolved: string | null;
  disc_motif: DiscMotif;
  disc_bg_primary: string;
  disc_bg_secondary: string;
  disc_accent: string;
  disc_title_color: string;
  disc_rim_text_color: string;
  disc_title_font: TitleFont;
  disc_title_top: string;
  disc_title_main: string;
  disc_title_sub: string;
  rim_credits: string;
  rim_footer: string;
}

export interface ScheduleResponse {
  scheduled: FestivalEvent[];
  pending_confirmation: FestivalEvent[];
}

export interface AuthUser {
  id: number;
  email: string;
  full_name: string;
  phone: string;
  role: string;
  is_verified: boolean;
  is_staff: boolean;
  is_superuser: boolean;
  is_event_admin: boolean;
  is_finance_admin: boolean;
  is_super_or_tech_admin: boolean;
  is_operations_staff: boolean;
  is_checkin_staff: boolean;
  coordinated_events?: Array<{
    id: number;
    slug: string;
    official_name: string;
  }>;
}

export interface BookingMemberInput {
  full_name: string;
  email: string;
  phone: string;
  college: string;
  department?: string;
  year_of_study?: string;
  role_in_team?: string;
  is_leader?: boolean;
}

export interface BookingCreateInput {
  event_slug: string;
  team_name?: string;
  submission_link?: string;
  members: BookingMemberInput[];
}

export interface BookingUpdateInput {
  team_name?: string;
  submission_link?: string;
  members: BookingMemberInput[];
}

export interface BookingResumeInput {
  team_name?: string;
  submission_link?: string;
  members?: BookingMemberInput[];
}

export interface BookingMember extends BookingMemberInput {
  id: number;
}

export type BookingStatus =
  | 'PENDING_PAYMENT'
  | 'PAYMENT_UNCERTAIN'
  | 'CONFIRMED'
  | 'PAYMENT_FAILED'
  | 'EXPIRED'
  | 'MANUAL_REVIEW_REQUIRED';

export type TicketStatus = 'ACTIVE' | 'USED' | 'REVOKED';

export interface TicketRecord {
  id: string;
  ticket_code: string;
  status: TicketStatus;
  issued_at: string;
  checked_in_at: string | null;
  qr_payload: string;
}

export interface BookingRecord {
  id: string;
  booking_ref: string;
  event: FestivalEvent;
  team_name: string;
  booking_type: RegistrationMode;
  status: BookingStatus;
  amount_paise: number;
  amount_rupees: number;
  currency: string;
  submission_link: string;
  reservation_expires_at: string | null;
  remaining_seconds?: number;
  has_unresolved_payment?: boolean;
  has_authorized_payment?: boolean;
  can_resume?: boolean;
  confirmed_at: string | null;
  created_at: string;
  members: BookingMember[];
  ticket: TicketRecord | null;
}

export interface BookingPaymentSyncResponse {
  sync_outcome: BookingStatus;
  gateway_checked: boolean;
  gateway_reachable: boolean;
  gateway_payment_state: string;
  message: string;
  booking: BookingRecord;
}

export interface CheckInMemberBrief {
  full_name: string;
  email: string;
  phone: string;
  college: string;
  department: string;
  year_of_study: string;
  is_leader: boolean;
}

export interface CheckInTicketBrief {
  ticket_id: string;
  ticket_code: string;
  status: TicketStatus;
  issued_at: string;
  checked_in_at: string | null;
  checked_in_by_email: string | null;
  booking_ref: string;
  booking_status: BookingStatus;
  booking_type: RegistrationMode;
  team_name: string;
  event_slug: string;
  event_name: string;
  event_code: string;
  admit_count: number;
  lead_name: string;
  college: string;
  members: CheckInMemberBrief[];
}

export interface CheckInLookupResponse {
  found: boolean;
  outcome: string;
  message: string;
  ticket: CheckInTicketBrief | null;
}

export interface CheckInAdmitResponse {
  admitted: boolean;
  outcome: string;
  message: string;
  ticket: CheckInTicketBrief | null;
}

export interface CheckInStatsResponse {
  events: Array<{
    slug: string;
    official_name: string;
    code: string;
    confirmed_bookings: number;
    checked_in_tickets: number;
    remaining: number;
    confirmed_participants?: number;
    checked_in_participants?: number;
  }>;
  recent_logs: Array<{
    id: number;
    scanned_ref: string;
    outcome: string;
    details: string;
    scanner_email: string | null;
    event_name: string;
    created_at: string;
  }>;
}

export interface FinanceSummaryResponse {
  total_revenue_paise: number;
  total_revenue_rupees: number;
  manual_review_paise: number;
  confirmed_count: number;
  pending_count: number;
  uncertain_count: number;
  manual_review_count: number;
  events: Array<{
    slug: string;
    official_name: string;
    registration_mode: RegistrationMode;
    capacity: number | null;
    capacity_unit?: 'BOOKINGS' | 'PARTICIPANTS';
    fee_rupees: number;
    confirmed_count: number;
    revenue_rupees: number;
    manual_review_count: number;
    uncertain_count: number;
  }>;
}

export interface EmailOutboxItem {
  id: string;
  recipient_email: string;
  subject: string;
  template_key: string;
  dedupe_key?: string;
  booking_ref: string;
  status: 'PENDING' | 'PROCESSING' | 'SENT' | 'FAILED' | 'EXPIRED';
  attempts: number;
  max_attempts?: number;
  next_retry_at?: string | null;
  locked_until?: string | null;
  last_error: string;
  provider_message_id: string;
  sent_at: string | null;
  created_at: string;
}

export interface PaginatedResponse<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export interface EmailOutboxPaginatedResponse extends PaginatedResponse<EmailOutboxItem> {
  counts?: {
    pending: number;
    processing: number;
    sent: number;
    failed: number;
    expired: number;
  };
}

export interface AuditLogItem {
  id: number;
  actor_email: string;
  action: string;
  target_type: string;
  target_id: string;
  reason: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface RazorpayOrderPayload {
  key_id: string;
  razorpay_order_id: string;
  amount_paise: number;
  currency: string;
  booking_id: string;
  booking_ref: string;
  event_name: string;
  reservation_expires_at: string | null;
  remaining_seconds?: number;
  prefill: {
    name: string;
    email: string;
    contact: string;
  };
}

export interface PaymentHealthAlert {
  code: string;
  severity: 'CRITICAL' | 'HIGH' | 'WARNING' | 'INFORMATIONAL';
  title: string;
  detail: string;
  count: number;
  oldest_age_minutes?: number | null;
  affected_refs?: string[];
  first_detected_at?: string | null;
  latest_occurrence_at?: string | null;
  investigation_state?: string;
  last_notified_at?: string | null;
  last_delivery_status?: string | null;
}

export interface AdvisoryOperationalWarning {
  code: string;
  severity: 'CRITICAL' | 'HIGH' | 'WARNING' | 'INFORMATIONAL';
  title: string;
  detail: string;
  count: number;
  affected_refs: string[];
  investigation_state: string;
  target_tab: 'events' | 'roles';
}

export interface ReconciliationRunRecord {
  id: string;
  trigger: string;
  status: string;
  worker_id: string;
  older_than_minutes: number;
  max_bookings: number;
  started_at: string | null;
  completed_at: string | null;
  checked_count: number;
  confirmed_count: number;
  manual_review_count: number;
  uncertain_count: number;
  expired_count: number;
  recovered_orders_count: number;
  error_count: number;
  error_classifications: string[];
  last_error: string;
}

export interface PaymentHealthResponse {
  timestamp: string;
  outbox: {
    pending: number;
    processing: number;
    sent: number;
    failed: number;
    expired: number;
    expired_leases: number;
    due_retries: number;
    exhausted_max_attempts: number;
  };
  stale_pending_bookings: number;
  uncertain_bookings: number;
  stale_uncertain_bookings: number;
  manual_review_bookings: number;
  ambiguous_order_attempts: number;
  unresolved_financial_events: number;
  acknowledged_financial_events?: number;
  authorized_payments: {
    count: number;
    over_12h_count: number;
    approaching_72h_count: number;
    oldest_created_at: string | null;
    oldest_age_hours: number | null;
  };
  failed_webhooks: {
    total_error_or_unprocessed: number;
    unprocessed_count: number;
    handled_unreviewed_count?: number;
    reviewed_count?: number;
  };
  reconciliation: {
    active_registration: boolean;
    stale_over_15m: boolean;
    minutes_since_last_success: number | null;
    last_successful_run: ReconciliationRunRecord | null;
    latest_run: ReconciliationRunRecord | null;
    latest_error_run: ReconciliationRunRecord | null;
  };
  alerts: PaymentHealthAlert[];
  advisory_warnings?: AdvisoryOperationalWarning[];
}

export interface AuthorizedPaymentRecord {
  id: string;
  booking_id: string;
  booking_ref: string;
  booking_status: string;
  event_slug: string;
  event_official_name: string;
  razorpay_order_id: string;
  razorpay_payment_id: string;
  amount_paise: number;
  amount_rupees: number;
  currency: string;
  reservation_generation: number;
  booking_generation: number;
  created_at: string;
  age_hours: number;
  hours_until_72h_refund: number;
  over_12h: boolean;
  needs_capture_review?: boolean;
  extended_age_48h?: boolean;
  approaching_72h_refund: boolean;
}

export interface PaymentOrderAttemptRecord {
  id: string;
  booking_id: string;
  booking_ref: string;
  event_slug: string;
  event_official_name: string;
  reservation_generation: number;
  idempotency_key: string;
  status: string;
  razorpay_order_id: string;
  amount_paise: number;
  currency: string;
  recovery_attempts: number;
  last_error_classification: string;
  error_message: string;
  last_recovery_at: string | null;
  expires_at: string;
  created_at: string;
  updated_at: string;
}

export interface FinancialEventRecord {
  id: string;
  external_event_id: string;
  event_type: string;
  resolution_status: string;
  gateway_entity_id: string;
  razorpay_order_id: string;
  razorpay_payment_id: string;
  amount_paise: number | null;
  currency: string;
  booking_id: string | null;
  booking_ref: string;
  payment_id: string | null;
  payment_status_snapshot: string;
  summary: string;
  raw_metadata: Record<string, unknown>;
  created_at: string;
}

export interface FailedWebhookRecord {
  id: number;
  event_id: string;
  event_type: string;
  processed: boolean;
  processing_error: string;
  received_at: string | null;
  processed_at: string | null;
  reviewed_at?: string | null;
  reviewed_by_email?: string | null;
  review_note?: string;
}

export interface BookingInvestigationPayment {
  id: string;
  razorpay_order_id: string;
  razorpay_payment_id: string;
  amount_paise: number;
  amount_rupees: number;
  currency: string;
  status: string;
  reservation_generation: number;
  method: string;
  failure_reason: string;
  verified_at: string | null;
  created_at: string;
}

export interface BookingInvestigationTimelineItem {
  timestamp: string;
  category: string;
  title: string;
  detail: string;
  severity: 'CRITICAL' | 'HIGH' | 'WARNING' | 'INFORMATIONAL';
}

export interface BookingInvestigationResponse {
  booking: BookingRecord & {
    reservation_generation: number;
    updated_at: string;
    leader_email: string;
  };
  statuses: {
    gateway_status: string;
    application_payment_status: string;
    booking_status: BookingStatus;
    ticket_status: TicketStatus | 'NOT_ISSUED';
  };
  manual_review_reason: string;
  gateway_telemetry_restricted: boolean;
  payments: BookingInvestigationPayment[];
  order_attempts: PaymentOrderAttemptRecord[];
  webhook_events: FailedWebhookRecord[];
  financial_events: FinancialEventRecord[];
  checkin_logs: Array<{
    id: number;
    scanned_ref: string;
    outcome: string;
    details: string;
    scanner_email: string | null;
    event_name: string;
    created_at: string;
  }>;
  email_outbox: EmailOutboxItem[];
  reconciliation_runs: ReconciliationRunRecord[];
  audit_logs: AuditLogItem[];
  timeline: BookingInvestigationTimelineItem[];
  resolution_support: {
    in_app_resolution_supported: boolean;
    supported_actions: string[];
    note: string;
  };
}

export interface AdminOpsHealthResponse extends PaymentHealthResponse {
  status: 'ok' | 'degraded';
  database: {
    status: string;
    latency_ms?: number;
    active_connections?: number | null;
  };
  cache: {
    status: string;
    latency_ms?: number;
    entry_count?: number | null;
  };
  config?: {
    proxy_hops_configured: boolean;
    internal_cron_configured: boolean;
    async_dispatch_only: boolean;
    ops_alert_emails_configured: boolean;
  };
}
