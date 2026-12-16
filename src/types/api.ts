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
}

export interface EventCoordinatorSummary {
  id: number;
  full_name: string;
  email: string;
}

export type RegistrationMode = 'TEAM' | 'INDIVIDUAL';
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
  description: string;
  registration_mode: RegistrationMode;
  fee_paise: number;
  fee_rupees: number;
  currency: string;
  capacity: number | null;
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
  eligibility: string;
  rules: string[];
  judging_criteria: JudgingCriterion[];
  pull_quotes: PullQuote[];
  prize_pool: string;
  display_order: number;
  disc_image_resolved: string | null;
  disc_image_url?: string;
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

export interface BookingMember extends BookingMemberInput {
  id: number;
}

export type BookingStatus =
  | 'DRAFT'
  | 'PENDING_PAYMENT'
  | 'CONFIRMED'
  | 'PAYMENT_FAILED'
  | 'CANCELLED'
  | 'REFUND_PENDING'
  | 'REFUNDED'
  | 'EXPIRED';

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
  confirmed_at: string | null;
  created_at: string;
  members: BookingMember[];
  ticket: TicketRecord | null;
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
  refunded_paise: number;
  refund_pending_paise: number;
  confirmed_count: number;
  pending_count: number;
  refund_pending_count: number;
  refunded_count: number;
  events: Array<{
    slug: string;
    official_name: string;
    registration_mode: RegistrationMode;
    capacity: number | null;
    fee_rupees: number;
    confirmed_count: number;
    revenue_rupees: number;
    refund_pending_count: number;
  }>;
}

export interface EmailOutboxItem {
  id: string;
  recipient_email: string;
  subject: string;
  template_key: string;
  booking_ref: string;
  status: 'PENDING' | 'SENT' | 'FAILED';
  attempts: number;
  last_error: string;
  provider_message_id: string;
  sent_at: string | null;
  created_at: string;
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
  prefill: {
    name: string;
    email: string;
    contact: string;
  };
}
