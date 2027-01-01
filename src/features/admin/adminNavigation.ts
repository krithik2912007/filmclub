import type {
  AdminOpsHealthResponse,
  AdvisoryOperationalWarning,
  AuthUser,
  PaymentHealthAlert,
  PaymentHealthResponse,
} from '../../types/api';

export type AppView = 'events' | 'schedule' | 'dossier' | 'admin' | 'bookings' | 'checkin' | 'profile';
export type AdminTab = 'overview' | 'events' | 'bookings' | 'finance' | 'outbox' | 'roles';
export type AdminOpsSubTab = 'authorized' | 'attempts' | 'financial' | 'webhooks' | 'runs';

export interface AdminRouteState {
  adminTab: AdminTab;
  eventSlug: string;
  status: string;
  q: string;
  page: number;
  outboxStatus: string;
  outboxPage: number;
  opsTab: AdminOpsSubTab;
  finStatus: string;
  bookingId: string;
  runId: string;
  auditQ: string;
  returnTo: AdminTab | '';
}

export interface ParsedAppRoute {
  view: AppView;
  eventSlug: string;
  admin: AdminRouteState;
  isUnknownView?: boolean;
}

const VALID_VIEWS = new Set<AppView>(['events', 'schedule', 'dossier', 'admin', 'bookings', 'checkin', 'profile']);
const PROTECTED_VIEWS = new Set<AppView>(['admin', 'bookings', 'checkin', 'profile']);

export function isProtectedView(view: AppView): boolean {
  return PROTECTED_VIEWS.has(view);
}

export type ProtectedView = 'admin' | 'bookings' | 'checkin' | 'profile';

export interface PendingProtectedRoute {
  view: ProtectedView;
  eventSlug: string;
  admin: AdminRouteState;
}

export function getProtectedRouteAccessMessage(view: AppView): {
  title: string;
  description: string;
} {
  switch (view) {
    case 'profile':
      return {
        title: 'Sign in to view your profile',
        description:
          'Your account details are private. Sign in with your verified account to open your profile.',
      };
    case 'bookings':
      return {
        title: 'Sign in to view your bookings',
        description:
          'Sign in to access your event registrations, payment status, and QR entry passes.',
      };
    case 'checkin':
      return {
        title: 'Authorized sign-in required',
        description:
          'The Check-In Scanner is restricted to authorized volunteers, coordinators, and festival admins.',
      };
    case 'admin':
      return {
        title: 'Authorized sign-in required',
        description:
          'The Admin Dashboard is restricted to authorized coordinators, finance admins, and festival admins.',
      };
    default:
      return {
        title: 'Sign in required',
        description: 'Please sign in to continue to the requested page.',
      };
  }
}

export function resolvePostLoginDestination(
  user: AuthUser,
  pending: PendingProtectedRoute | null,
  currentView: AppView,
  currentAdmin: AdminRouteState
): {
  view: AppView;
  eventSlug: string;
  admin: AdminRouteState;
  unauthorizedMessage: string | null;
} {
  if (pending) {
    if (pending.view === 'profile' || pending.view === 'bookings') {
      return {
        view: pending.view,
        eventSlug: '',
        admin: DEFAULT_ADMIN_ROUTE,
        unauthorizedMessage: null,
      };
    }

    if (pending.view === 'checkin') {
      if (user.is_checkin_staff) {
        return {
          view: 'checkin',
          eventSlug: pending.eventSlug,
          admin: DEFAULT_ADMIN_ROUTE,
          unauthorizedMessage: null,
        };
      }
      return {
        view: 'events',
        eventSlug: '',
        admin: DEFAULT_ADMIN_ROUTE,
        unauthorizedMessage:
          'Your account does not have permission to access the Check-In Scanner.',
      };
    }

    if (pending.view === 'admin') {
      if (user.is_operations_staff) {
        const targetTab = isAdminTabAllowed(pending.admin.adminTab, user)
          ? pending.admin.adminTab
          : getDefaultAdminTab(user);
        return {
          view: 'admin',
          eventSlug: '',
          admin: {
            ...DEFAULT_ADMIN_ROUTE,
            ...pending.admin,
            adminTab: targetTab,
          },
          unauthorizedMessage: null,
        };
      }
      return {
        view: 'events',
        eventSlug: '',
        admin: DEFAULT_ADMIN_ROUTE,
        unauthorizedMessage:
          'Your account does not have permission to access the Admin Dashboard.',
      };
    }
  }

  if (user.is_operations_staff) {
    const targetTab =
      currentView === 'admin' && isAdminTabAllowed(currentAdmin.adminTab, user)
        ? currentAdmin.adminTab
        : getDefaultAdminTab(user);
    return {
      view: 'admin',
      eventSlug: '',
      admin: { ...DEFAULT_ADMIN_ROUTE, ...currentAdmin, adminTab: targetTab },
      unauthorizedMessage: null,
    };
  }

  if (user.role === 'VOLUNTEER' && user.is_checkin_staff) {
    return {
      view: 'checkin',
      eventSlug: '',
      admin: DEFAULT_ADMIN_ROUTE,
      unauthorizedMessage: null,
    };
  }

  if (currentView === 'dossier') {
    return {
      view: 'dossier',
      eventSlug: '',
      admin: DEFAULT_ADMIN_ROUTE,
      unauthorizedMessage: null,
    };
  }

  return {
    view: 'bookings',
    eventSlug: '',
    admin: DEFAULT_ADMIN_ROUTE,
    unauthorizedMessage: null,
  };
}

export type PrimaryNavKey = 'events' | 'schedule' | 'index' | 'signin' | 'bookings' | 'checkin' | 'admin' | 'profile';

export interface PrimaryNavItem {
  key: PrimaryNavKey;
  label: string;
  active: boolean;
  accent?: boolean;
  initials?: string;
}

function deriveUserShortLabel(user: AuthUser): { label: string; initials: string } {
  const full = (user.full_name || '').trim();
  if (full) {
    const parts = full.split(/\s+/).filter(Boolean);
    const first = parts[0].slice(0, 12);
    const initials = parts.length >= 2
      ? `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase()
      : parts[0].slice(0, 2).toUpperCase();
    return { label: first, initials };
  }
  const emailPrefix = (user.email || '').split('@')[0] || 'Profile';
  return {
    label: 'Profile',
    initials: emailPrefix.slice(0, 2).toUpperCase() || 'PR',
  };
}

/**
 * Single source of truth for the shared primary navigation destinations
 * rendered by Navbar (desktop editorial top bar + mobile bottom bar).
 */
export function getPrimaryNavItems(
  currentUser: AuthUser | null,
  activeView: AppView,
  isIndexOpen = false
): PrimaryNavItem[] {
  const items: PrimaryNavItem[] = [
    {
      key: 'events',
      label: 'Events',
      active: activeView === 'events' || activeView === 'dossier',
    },
    {
      key: 'schedule',
      label: 'Schedule',
      active: activeView === 'schedule',
    },
    {
      key: 'index',
      label: 'Index',
      active: isIndexOpen,
    },
  ];

  if (!currentUser) {
    items.push({ key: 'signin', label: 'Sign In', active: false });
    return items;
  }

  items.push({
    key: 'bookings',
    label: 'Bookings',
    active: activeView === 'bookings',
  });

  if (currentUser.is_checkin_staff) {
    items.push({
      key: 'checkin',
      label: 'Check-In',
      active: activeView === 'checkin',
      accent: true,
    });
  }

  if (currentUser.is_operations_staff) {
    const adminLabel =
      currentUser.is_superuser || currentUser.is_staff || currentUser.is_super_or_tech_admin
        ? 'Admin'
        : currentUser.role === 'FINANCE_ADMIN'
          ? 'Finance'
          : currentUser.role === 'EVENT_COORDINATOR'
            ? 'Coordinator'
            : 'Admin';
    items.push({
      key: 'admin',
      label: adminLabel,
      active: activeView === 'admin',
      accent: true,
    });
  }

  const profileMeta = deriveUserShortLabel(currentUser);
  items.push({
    key: 'profile',
    label: profileMeta.label,
    initials: profileMeta.initials,
    active: activeView === 'profile',
  });

  return items;
}
const VALID_ADMIN_TABS = new Set<AdminTab>(['overview', 'events', 'bookings', 'finance', 'outbox', 'roles']);
const VALID_OPS_TABS = new Set<AdminOpsSubTab>(['authorized', 'attempts', 'financial', 'webhooks', 'runs']);

export const DEFAULT_ADMIN_ROUTE: AdminRouteState = {
  adminTab: 'overview',
  eventSlug: '',
  status: '',
  q: '',
  page: 1,
  outboxStatus: '',
  outboxPage: 1,
  opsTab: 'authorized',
  finStatus: '',
  bookingId: '',
  runId: '',
  auditQ: '',
  returnTo: '',
};

export function getDefaultAdminTab(user: AuthUser | null): AdminTab {
  if (!user) return 'overview';
  if (user.is_operations_staff) return 'overview';
  return 'bookings';
}

export function isAdminTabAllowed(tab: AdminTab, user: AuthUser | null): boolean {
  if (!user || !user.is_operations_staff) return false;
  switch (tab) {
    case 'overview':
    case 'bookings':
    case 'finance':
      return true;
    case 'events':
      return Boolean(user.is_event_admin);
    case 'outbox':
      return Boolean(user.is_super_or_tech_admin || user.is_finance_admin);
    case 'roles':
      return Boolean(user.is_super_or_tech_admin);
    default:
      return false;
  }
}

export function parseAppRouteFromSearch(search: string): ParsedAppRoute {
  const params = new URLSearchParams(search || '');
  const rawViewParam = (params.get('view') || '').trim().toLowerCase();
  const isUnknownView = Boolean(rawViewParam) && !VALID_VIEWS.has(rawViewParam as AppView);
  const view: AppView = VALID_VIEWS.has(rawViewParam as AppView)
    ? (rawViewParam as AppView)
    : 'events';

  const rawTab = (params.get('adminTab') || '').trim().toLowerCase() as AdminTab;
  const adminTab: AdminTab = VALID_ADMIN_TABS.has(rawTab) ? rawTab : 'overview';

  const rawOpsTab = (params.get('opsTab') || '').trim().toLowerCase() as AdminOpsSubTab;
  const opsTab: AdminOpsSubTab = VALID_OPS_TABS.has(rawOpsTab) ? rawOpsTab : 'authorized';

  const rawReturn = (params.get('returnTo') || '').trim().toLowerCase() as AdminTab;
  const returnTo: AdminTab | '' = VALID_ADMIN_TABS.has(rawReturn) ? rawReturn : '';

  const pageNum = Number.parseInt(params.get('page') || '1', 10);
  const outboxPageNum = Number.parseInt(params.get('outboxPage') || '1', 10);
  const eventSlug = (params.get('eventSlug') || params.get('event') || '').trim();

  return {
    view,
    eventSlug,
    isUnknownView,
    admin: {
      adminTab,
      eventSlug,
      status: (params.get('status') || '').trim().toUpperCase(),
      q: (params.get('q') || '').trim(),
      page: Number.isFinite(pageNum) && pageNum > 0 ? pageNum : 1,
      outboxStatus: (params.get('outboxStatus') || '').trim().toUpperCase(),
      outboxPage: Number.isFinite(outboxPageNum) && outboxPageNum > 0 ? outboxPageNum : 1,
      opsTab,
      finStatus: (params.get('finStatus') || '').trim().toUpperCase(),
      bookingId: (params.get('bookingId') || '').trim(),
      runId: (params.get('runId') || '').trim(),
      auditQ: (params.get('auditQ') || '').trim(),
      returnTo,
    },
  };
}

export function buildSearchStringFromRoute(
  existingSearch: string,
  route: ParsedAppRoute
): string {
  const params = new URLSearchParams(existingSearch || '');
  const managedKeys = [
    'view',
    'event',
    'adminTab',
    'eventSlug',
    'status',
    'q',
    'page',
    'outboxStatus',
    'outboxPage',
    'opsTab',
    'finStatus',
    'bookingId',
    'runId',
    'auditQ',
    'returnTo',
  ];
  for (const k of managedKeys) params.delete(k);

  if (route.view !== 'events') {
    params.set('view', route.view);
  }
  if (route.view === 'dossier' && route.eventSlug) {
    params.set('event', route.eventSlug);
  }
  if (route.view === 'checkin' && route.eventSlug) {
    params.set('eventSlug', route.eventSlug);
  }
  if (route.view === 'admin') {
    const a = route.admin;
    params.set('adminTab', a.adminTab);
    if (a.eventSlug) params.set('eventSlug', a.eventSlug);
    if (a.status) params.set('status', a.status);
    if (a.q) params.set('q', a.q);
    if (a.page > 1) params.set('page', String(a.page));
    if (a.outboxStatus) params.set('outboxStatus', a.outboxStatus);
    if (a.outboxPage > 1) params.set('outboxPage', String(a.outboxPage));
    if (a.opsTab && a.opsTab !== 'authorized') params.set('opsTab', a.opsTab);
    if (a.finStatus) params.set('finStatus', a.finStatus);
    if (a.bookingId) params.set('bookingId', a.bookingId);
    if (a.runId) params.set('runId', a.runId);
    if (a.auditQ) params.set('auditQ', a.auditQ);
    if (a.returnTo) params.set('returnTo', a.returnTo);
  }

  const encoded = params.toString();
  return encoded ? `?${encoded}` : '';
}

export interface AlertDestination {
  label: string;
  patch: Partial<AdminRouteState>;
}

export function getAlertDestination(
  alert: Pick<PaymentHealthAlert | AdvisoryOperationalWarning, 'code' | 'count' | 'affected_refs'>,
  currentTab: AdminTab
): AlertDestination {
  const firstRef = alert.affected_refs?.[0] || '';

  switch (alert.code) {
    case 'MANUAL_REVIEW_REQUIRED':
      return {
        label: alert.count === 1 ? 'Investigate Booking' : `Investigate ${alert.count} Bookings`,
        patch: {
          adminTab: 'bookings',
          status: 'MANUAL_REVIEW_REQUIRED',
          eventSlug: '',
          q: '',
          page: 1,
          bookingId: '',
          returnTo: currentTab,
        },
      };
    case 'PAYMENT_UNCERTAIN_STALE':
      return {
        label: 'Investigate Uncertain Bookings',
        patch: {
          adminTab: 'bookings',
          status: 'PAYMENT_UNCERTAIN',
          eventSlug: '',
          q: '',
          page: 1,
          bookingId: '',
          returnTo: currentTab,
        },
      };
    case 'AMBIGUOUS_ORDER_ATTEMPTS':
      return {
        label: 'Inspect Ambiguous Attempts',
        patch: {
          adminTab: 'finance',
          opsTab: 'attempts',
          bookingId: '',
          returnTo: currentTab,
        },
      };
    case 'AUTHORIZED_PAYMENT_OVERDUE':
      return {
        label: 'Inspect Authorized Payments',
        patch: {
          adminTab: 'finance',
          opsTab: 'authorized',
          bookingId: '',
          returnTo: currentTab,
        },
      };
    case 'UNRESOLVED_FINANCIAL_EVENTS':
      return {
        label: 'Inspect Financial Events',
        patch: {
          adminTab: 'finance',
          opsTab: 'financial',
          finStatus: 'UNRESOLVED',
          bookingId: '',
          returnTo: currentTab,
        },
      };
    case 'WEBHOOK_PROCESSING_FAILED':
      return {
        label: 'Inspect Failed Webhooks',
        patch: {
          adminTab: 'finance',
          opsTab: 'webhooks',
          bookingId: '',
          returnTo: currentTab,
        },
      };
    case 'RECONCILIATION_FAILED':
    case 'RECONCILIATION_STALE':
      return {
        label: 'Inspect Reconciliation Runs',
        patch: {
          adminTab: 'finance',
          opsTab: 'runs',
          runId: firstRef,
          bookingId: '',
          returnTo: currentTab,
        },
      };
    case 'OUTBOX_EXHAUSTED_RETRIES':
      return {
        label: 'Inspect Failed Outbox Emails',
        patch: {
          adminTab: 'outbox',
          outboxStatus: 'FAILED',
          outboxPage: 1,
          bookingId: '',
          returnTo: currentTab,
        },
      };
    case 'OUTBOX_EXPIRED_LEASES':
      return {
        label: 'Inspect Processing Leases',
        patch: {
          adminTab: 'outbox',
          outboxStatus: 'PROCESSING',
          outboxPage: 1,
          bookingId: '',
          returnTo: currentTab,
        },
      };
    case 'EVENT_CAPACITY_REACHED':
    case 'EVENT_CAPACITY_NEAR_LIMIT':
    case 'EVENT_NO_COORDINATOR_ASSIGNED':
    case 'EVENT_SCHEDULE_UNPUBLISHED':
      return {
        label: firstRef ? 'Open Event in Studio' : 'Open Event Studio',
        patch: {
          adminTab: 'events',
          eventSlug: firstRef,
          bookingId: '',
          returnTo: currentTab,
        },
      };
    case 'COORDINATOR_UNASSIGNED_USER':
    case 'STAFF_USER_UNVERIFIED':
      return {
        label: 'Open Roles & Access',
        patch: {
          adminTab: 'roles',
          q: firstRef,
          bookingId: '',
          returnTo: currentTab,
        },
      };
    default:
      return {
        label: 'Open Finance & Reconcile',
        patch: {
          adminTab: 'finance',
          bookingId: '',
          returnTo: currentTab,
        },
      };
  }
}

export function getAlertRefDestination(
  alert: Pick<PaymentHealthAlert | AdvisoryOperationalWarning, 'code'>,
  ref: string,
  currentTab: AdminTab
): Partial<AdminRouteState> {
  if (
    alert.code === 'EVENT_CAPACITY_REACHED' ||
    alert.code === 'EVENT_CAPACITY_NEAR_LIMIT' ||
    alert.code === 'EVENT_NO_COORDINATOR_ASSIGNED' ||
    alert.code === 'EVENT_SCHEDULE_UNPUBLISHED'
  ) {
    return { adminTab: 'events', eventSlug: ref, bookingId: '', returnTo: currentTab };
  }
  if (alert.code === 'COORDINATOR_UNASSIGNED_USER' || alert.code === 'STAFF_USER_UNVERIFIED') {
    return { adminTab: 'roles', q: ref, bookingId: '', returnTo: currentTab };
  }
  if (alert.code === 'WEBHOOK_PROCESSING_FAILED') {
    return { adminTab: 'finance', opsTab: 'webhooks', bookingId: '', returnTo: currentTab };
  }
  if (alert.code === 'RECONCILIATION_FAILED' || alert.code === 'RECONCILIATION_STALE') {
    return { adminTab: 'finance', opsTab: 'runs', runId: ref, bookingId: '', returnTo: currentTab };
  }
  if (alert.code === 'OUTBOX_EXHAUSTED_RETRIES' || alert.code === 'OUTBOX_EXPIRED_LEASES') {
    const outboxStatus = alert.code === 'OUTBOX_EXHAUSTED_RETRIES' ? 'FAILED' : 'PROCESSING';
    if (ref.startsWith('FF27-')) {
      return { adminTab: 'bookings', q: ref, status: '', page: 1, bookingId: '', returnTo: currentTab };
    }
    return { adminTab: 'outbox', outboxStatus, outboxPage: 1, bookingId: '', returnTo: currentTab };
  }
  if (ref.startsWith('FF27-')) {
    const statusMap: Record<string, string> = {
      MANUAL_REVIEW_REQUIRED: 'MANUAL_REVIEW_REQUIRED',
      PAYMENT_UNCERTAIN_STALE: 'PAYMENT_UNCERTAIN',
    };
    return {
      adminTab: 'bookings',
      status: statusMap[alert.code] || '',
      eventSlug: '',
      q: ref,
      page: 1,
      bookingId: '',
      returnTo: currentTab,
    };
  }
  return getAlertDestination({ code: alert.code, count: 1, affected_refs: [ref] }, currentTab).patch;
}

export interface OverviewEndpointPlan {
  fetchFinanceSummary: boolean;
  fetchPaymentHealth: boolean;
  fetchOpsHealth: boolean;
}

export function getOverviewEndpointPlan(user: AuthUser | null): OverviewEndpointPlan {
  if (!user || !user.is_operations_staff) {
    return {
      fetchFinanceSummary: false,
      fetchPaymentHealth: false,
      fetchOpsHealth: false,
    };
  }
  const canCallOpsHealth = Boolean(user.is_super_or_tech_admin);
  const canCallPaymentHealth = Boolean(user.is_finance_admin || user.is_super_or_tech_admin);
  return {
    fetchFinanceSummary: true,
    fetchPaymentHealth: canCallPaymentHealth,
    fetchOpsHealth: canCallOpsHealth,
  };
}

export function formatLastCleanReconcile(
  run: { completed_at?: string | null; started_at?: string | null } | null | undefined
): string {
  const ts = run?.completed_at || run?.started_at;
  if (!ts) return 'Never';
  const parsed = new Date(ts);
  if (Number.isNaN(parsed.getTime())) return 'Never';
  return parsed.toLocaleTimeString();
}

export function mergeOverviewHealthData(
  paymentHealth: PaymentHealthResponse | null,
  opsHealth: AdminOpsHealthResponse | null
): {
  telemetry: PaymentHealthResponse | null;
  infraHealth: AdminOpsHealthResponse | null;
  alerts: PaymentHealthAlert[];
  advisoryWarnings: AdvisoryOperationalWarning[];
} {
  const baseTelemetry = paymentHealth ?? opsHealth;
  const rawAlerts = paymentHealth?.alerts ?? opsHealth?.alerts ?? [];
  const seenCodes = new Set<string>();
  const dedupedAlerts: PaymentHealthAlert[] = [];
  for (const alert of rawAlerts) {
    if (!seenCodes.has(alert.code)) {
      seenCodes.add(alert.code);
      dedupedAlerts.push(alert);
    }
  }
  return {
    telemetry: baseTelemetry,
    infraHealth: opsHealth,
    alerts: dedupedAlerts,
    advisoryWarnings: paymentHealth?.advisory_warnings ?? opsHealth?.advisory_warnings ?? [],
  };
}
