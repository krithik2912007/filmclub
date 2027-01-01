import type { AuthUser } from '../types/api';
import type { AppView } from '../features/admin/adminNavigation';

export type AuthSyncEventType = 'login' | 'logout' | 'session_changed';

export interface AuthSyncMessage {
  type: AuthSyncEventType;
  ts: number;
  nonce: string;
  senderId: string;
}

export type AuthSyncReason = 'cross_tab' | 'focus' | 'auth_error_401' | 'auth_error_403';

export interface AuthTransitionEvaluation {
  identityChanged: boolean;
  roleChanged: boolean;
  loggedOut: boolean;
  loggedIn: boolean;
  switchedAccount: boolean;
  shouldResetViewState: boolean;
  mustExitView: boolean;
  bannerMessage: string | null;
}

const AUTH_CHANNEL_NAME = 'ff27_auth_sync';
const AUTH_STORAGE_KEY = 'ff27_auth_sync_event';

function randomToken(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

const CURRENT_TAB_ID = randomToken();

function hasSamePrivileges(a: AuthUser | null, b: AuthUser | null): boolean {
  if (!a || !b) return a === b;
  return (
    a.role === b.role &&
    Boolean(a.is_staff) === Boolean(b.is_staff) &&
    Boolean(a.is_superuser) === Boolean(b.is_superuser) &&
    Boolean(a.is_event_admin) === Boolean(b.is_event_admin) &&
    Boolean(a.is_finance_admin) === Boolean(b.is_finance_admin) &&
    Boolean(a.is_super_or_tech_admin) === Boolean(b.is_super_or_tech_admin) &&
    Boolean(a.is_operations_staff) === Boolean(b.is_operations_staff) &&
    Boolean(a.is_checkin_staff) === Boolean(b.is_checkin_staff)
  );
}

/**
 * Pure state-transition evaluator comparing the tab's previously known user
 * against the authoritative backend /api/auth/me/ result.
 */
export function evaluateAuthSessionChange(
  prevUser: AuthUser | null,
  nextUser: AuthUser | null,
  activeView: AppView,
  reason: AuthSyncReason
): AuthTransitionEvaluation {
  const prevId = prevUser?.id ?? null;
  const nextId = nextUser?.id ?? null;

  const loggedOut = prevId !== null && nextId === null;
  const loggedIn = prevId === null && nextId !== null;
  const switchedAccount = prevId !== null && nextId !== null && prevId !== nextId;
  const identityChanged = prevId !== nextId;
  const roleChanged = prevId !== null && nextId !== null && !hasSamePrivileges(prevUser, nextUser);
  const shouldResetViewState = identityChanged || roleChanged;

  const mustExitAdmin = activeView === 'admin' && !nextUser?.is_operations_staff;
  const mustExitCheckIn = activeView === 'checkin' && !nextUser?.is_checkin_staff;
  const mustExitBookings = activeView === 'bookings' && !nextUser;
  const mustExitProfile = activeView === 'profile' && !nextUser;
  const mustExitView = mustExitAdmin || mustExitCheckIn || mustExitBookings || mustExitProfile;

  let bannerMessage: string | null = null;

  if (loggedOut) {
    if (reason === 'auth_error_401') {
      bannerMessage = mustExitAdmin
        ? 'Your session has expired. You were returned from the Admin Dashboard — please sign in again.'
        : 'Your session has expired. Please sign in again.';
    } else {
      bannerMessage = mustExitAdmin
        ? 'You were signed out in another tab. Admin Dashboard access has been closed.'
        : 'You were signed out in another tab.';
    }
  } else if (switchedAccount) {
    if (mustExitAdmin) {
      bannerMessage =
        'Your session changed in another tab. The active account does not have Admin Dashboard access.';
    } else if (mustExitCheckIn) {
      bannerMessage =
        'Your session changed in another tab. The active account does not have Check-In Scanner access.';
    } else if (activeView === 'admin') {
      bannerMessage =
        'Your session switched to a different staff account in another tab. Admin Dashboard data has been refreshed.';
    } else {
      bannerMessage =
        'Your account changed in another tab. Displaying the active session.';
    }
  } else if (roleChanged) {
    if (mustExitAdmin) {
      bannerMessage =
        'Your account permissions changed. You no longer have Admin Dashboard access.';
    } else if (mustExitCheckIn) {
      bannerMessage =
        'Your account permissions changed. You no longer have Check-In Scanner access.';
    } else if (activeView === 'admin') {
      bannerMessage =
        'Your account permissions were updated. Admin Dashboard view has been refreshed.';
    }
  } else if (loggedIn && reason === 'cross_tab') {
    bannerMessage = 'You signed in from another tab. Your session has been synced.';
  } else if (reason === 'auth_error_403' && mustExitAdmin) {
    bannerMessage =
      'Your session no longer has Admin Dashboard access. You have been returned to the public stage.';
  }

  return {
    identityChanged,
    roleChanged,
    loggedOut,
    loggedIn,
    switchedAccount,
    shouldResetViewState,
    mustExitView,
    bannerMessage,
  };
}

/**
 * Broadcasts a token-free, PII-free wake-up ping to sibling browser tabs
 * telling them to re-fetch GET /api/auth/me/ from the backend.
 */
export function broadcastAuthEvent(type: AuthSyncEventType): void {
  if (typeof window === 'undefined') return;

  const message: AuthSyncMessage = {
    type,
    ts: Date.now(),
    nonce: randomToken(),
    senderId: CURRENT_TAB_ID,
  };

  if (typeof BroadcastChannel !== 'undefined') {
    try {
      const ch = new BroadcastChannel(AUTH_CHANNEL_NAME);
      ch.postMessage(message);
      ch.close();
    } catch {
      // Ignore environments restricting BroadcastChannel; storage event fallback follows.
    }
  }

  try {
    // Only non-sensitive event metadata is written — zero tokens, cookies, emails, or roles.
    window.localStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify(message));
  } catch {
    // Ignore storage quota/privacy-mode errors; focus/visibility/401 listeners still catch changes.
  }
}

function isValidAuthSyncMessage(raw: unknown): raw is AuthSyncMessage {
  if (!raw || typeof raw !== 'object') return false;
  const candidate = raw as Partial<AuthSyncMessage>;
  return (
    (candidate.type === 'login' ||
      candidate.type === 'logout' ||
      candidate.type === 'session_changed') &&
    typeof candidate.nonce === 'string' &&
    typeof candidate.senderId === 'string'
  );
}

/**
 * Subscribes to cross-tab auth wake-up pings using BroadcastChannel plus
 * the storage event fallback, deduplicating by nonce.
 */
export function subscribeToAuthEvents(onEvent: (msg: AuthSyncMessage) => void): () => void {
  if (typeof window === 'undefined') return () => undefined;

  const seenNonces = new Set<string>();
  const handleMessage = (raw: unknown) => {
    if (!isValidAuthSyncMessage(raw)) return;
    if (raw.senderId === CURRENT_TAB_ID) return;
    if (seenNonces.has(raw.nonce)) return;
    seenNonces.add(raw.nonce);
    if (seenNonces.size > 64) {
      const first = seenNonces.values().next().value;
      if (first) seenNonces.delete(first);
    }
    onEvent(raw);
  };

  let channel: BroadcastChannel | null = null;
  if (typeof BroadcastChannel !== 'undefined') {
    try {
      channel = new BroadcastChannel(AUTH_CHANNEL_NAME);
      channel.onmessage = (ev: MessageEvent) => handleMessage(ev.data);
    } catch {
      channel = null;
    }
  }

  const handleStorage = (ev: StorageEvent) => {
    if (ev.key !== AUTH_STORAGE_KEY || !ev.newValue) return;
    try {
      handleMessage(JSON.parse(ev.newValue));
    } catch {
      // Ignore malformed storage entries.
    }
  };

  window.addEventListener('storage', handleStorage);

  return () => {
    window.removeEventListener('storage', handleStorage);
    if (channel) {
      try {
        channel.close();
      } catch {
        // Ignore close errors.
      }
    }
  };
}
