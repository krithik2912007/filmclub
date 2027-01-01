import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { AlertTriangle, Lock, RefreshCw, Plus, X } from 'lucide-react';
import type {
  AuthUser,
  FestivalEvent,
  FestivalSiteSettings,
  ScheduleResponse,
} from './types/api';
import {
  fetchMe,
  fetchPublicEvents,
  fetchPublicSchedule,
  fetchPublicSiteSettings,
  resetCachedCsrfToken,
  setAuthRejectionListener,
} from './lib/api-client';
import {
  type AuthSyncReason,
  evaluateAuthSessionChange,
  subscribeToAuthEvents,
} from './lib/authSync';
import { Navbar } from './components/Navbar';
import { DiscCarousel } from './components/DiscCarousel';
import { EditorialChrome } from './components/EditorialChrome';
import { ResponsiveBackdropPicture } from './components/ResponsiveBackdropPicture';
import { ScheduleOverlay } from './components/ScheduleOverlay';
import { EventDossierView } from './components/EventDossierView';
import { AdminEventsView } from './features/admin/AdminEventsView';
import {
  type AdminRouteState,
  type AppView,
  buildSearchStringFromRoute,
  DEFAULT_ADMIN_ROUTE,
  getDefaultAdminTab,
  getProtectedRouteAccessMessage,
  isAdminTabAllowed,
  isProtectedView,
  parseAppRouteFromSearch,
  type PendingProtectedRoute,
  resolvePostLoginDestination,
} from './features/admin/adminNavigation';
import { AuthView } from './features/auth/AuthView';
import { MyBookingsView } from './features/bookings/MyBookingsView';
import { ScannerView } from './features/checkin/ScannerView';
import { ProfileView } from './features/profile/ProfileView';
import { ArchivalPrologue } from './features/prologue/ArchivalPrologue';
import {
  isPrologueSkipRequested,
  usePrologueReadiness,
  shouldPlayPrologue,
  markPrologueSeen,
} from './features/prologue/usePrologueReadiness';

const LAB_STATUS_WORDS = ['Projecting...', 'Developing...', 'Splicing...', 'Spooling...', 'Printing...'];

export function App() {
  const initialRoute = useMemo(
    () => parseAppRouteFromSearch(window.location.search),
    []
  );

  const [events, setEvents] = useState<FestivalEvent[]>([]);
  const [schedule, setSchedule] = useState<ScheduleResponse | null>(null);
  const [siteSettings, setSiteSettings] = useState<FestivalSiteSettings | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [currentUser, setCurrentUser] = useState<AuthUser | null>(null);
  const [authLoaded, setAuthLoaded] = useState<boolean>(false);
  const [authEpoch, setAuthEpoch] = useState<number>(0);
  const [authSessionNotice, setAuthSessionNotice] = useState<string | null>(null);
  const [isAuthModalOpen, setIsAuthModalOpen] = useState<boolean>(false);
  const [initialResetToken, setInitialResetToken] = useState<string | null>(() => {
    const token = new URLSearchParams(window.location.search).get('reset_token');
    return token ? token.trim() : null;
  });

  const [activeIndex, setActiveIndex] = useState<number>(0);
  const [activeView, setActiveView] = useState<AppView>(initialRoute.view);
  const [dossierSlug, setDossierSlug] = useState<string>(
    initialRoute.view === 'dossier' ? initialRoute.eventSlug : ''
  );
  const [adminRoute, setAdminRoute] = useState<AdminRouteState>(initialRoute.admin);
  const [scannerEventSlug, setScannerEventSlug] = useState<string>(
    initialRoute.view === 'checkin' ? initialRoute.eventSlug : ''
  );
  const [pendingProtectedRoute, setPendingProtectedRoute] =
    useState<PendingProtectedRoute | null>(() =>
      isProtectedView(initialRoute.view)
        ? {
            view: initialRoute.view as PendingProtectedRoute['view'],
            eventSlug: initialRoute.view === 'checkin' ? initialRoute.eventSlug : '',
            admin: initialRoute.view === 'admin' ? initialRoute.admin : DEFAULT_ADMIN_ROUTE,
          }
        : null
    );
  const [isIndexOpen, setIsIndexOpen] = useState<boolean>(false);
  const [isZoomingIntoDossier, setIsZoomingIntoDossier] = useState<boolean>(false);
  const [isSettling, setIsSettling] = useState<boolean>(false);
  const [statusLabel, setStatusLabel] = useState<string | null>(null);
  const [showPrologue, setShowPrologue] = useState<boolean>(() => shouldPlayPrologue());
  const [prologueRevealingStage, setPrologueRevealingStage] = useState<boolean>(false);
  const zoomTimerRef = useRef<number | null>(null);
  const statusTimerRef = useRef<number | null>(null);
  const currentUserRef = useRef<AuthUser | null>(null);
  const activeViewRef = useRef<AppView>(initialRoute.view);
  const adminRouteRef = useRef<AdminRouteState>(initialRoute.admin);
  const eventsRef = useRef<FestivalEvent[]>([]);
  const authSyncInFlightRef = useRef<boolean>(false);
  const authSyncQueuedReasonRef = useRef<AuthSyncReason | null>(null);

  useEffect(() => {
    currentUserRef.current = currentUser;
  }, [currentUser]);

  useEffect(() => {
    activeViewRef.current = activeView;
  }, [activeView]);

  useEffect(() => {
    adminRouteRef.current = adminRoute;
  }, [adminRoute]);

  useEffect(() => {
    eventsRef.current = events;
  }, [events]);

  const firstEventDiscUrls = useMemo(
    () => events.slice(0, 3).map((e) => e.disc_image_resolved || '').filter(Boolean),
    [events]
  );

  const prologueReadiness = usePrologueReadiness({
    enabled: showPrologue,
    publicDataLoading: loading,
    firstEventDiscUrls,
  });

  const handlePrologueRevealStageStart = useCallback(() => {
    setPrologueRevealingStage(true);
  }, []);

  const handlePrologueComplete = useCallback(() => {
    markPrologueSeen();
    setShowPrologue(false);
    setPrologueRevealingStage(false);
    const url = new URL(window.location.href);
    if (url.searchParams.has('prologue')) {
      url.searchParams.delete('prologue');
      window.history.replaceState({}, '', url.toString());
    }
  }, []);

  useEffect(() => {
    if (!isPrologueSkipRequested()) return;
    markPrologueSeen();
    const url = new URL(window.location.href);
    url.searchParams.delete('prologue');
    window.history.replaceState({}, '', url.toString());
  }, []);

  const handleReplayPrologue = useCallback(() => {
    setActiveView('events');
    setIsIndexOpen(false);
    setPrologueRevealingStage(false);
    setShowPrologue(true);
  }, []);

  const loadFestivalData = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [evList, sched, nextSiteSettings] = await Promise.all([
        fetchPublicEvents(),
        fetchPublicSchedule(),
        fetchPublicSiteSettings().catch(() => null),
      ]);
      setEvents(evList);
      setSchedule(sched);
      if (nextSiteSettings) {
        setSiteSettings(nextSiteSettings);
      }
      setActiveIndex((prev) => (evList.length > 0 ? Math.min(prev, evList.length - 1) : 0));
    } catch (err) {
      setLoadError(
        err instanceof Error ? err.message : 'Unable to connect to FILM FEST 2027 backend API.'
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (initialResetToken) {
      setIsAuthModalOpen(true);
    }
  }, [initialResetToken]);

  const syncBrowserUrl = useCallback(
    (
      nextView: AppView,
      nextAdmin: AdminRouteState,
      eventSlugForView = '',
      pushHistory = true
    ) => {
      const nextSearch = buildSearchStringFromRoute(window.location.search, {
        view: nextView,
        eventSlug: eventSlugForView,
        admin: nextAdmin,
      });
      const nextUrl = `${window.location.pathname}${nextSearch}${window.location.hash}`;
      const currentRelative = `${window.location.pathname}${window.location.search}${window.location.hash}`;
      if (nextUrl === currentRelative) return;
      if (pushHistory) {
        window.history.pushState({}, '', nextUrl);
      } else {
        window.history.replaceState({}, '', nextUrl);
      }
    },
    []
  );

  useEffect(() => {
    if (initialRoute.isUnknownView) {
      syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', false);
    }
  }, [initialRoute.isUnknownView, syncBrowserUrl]);

  const reconcileAuthFromBackend = useCallback(
    async (reason: AuthSyncReason) => {
      if (authSyncInFlightRef.current) {
        // Coalesce overlapping triggers, preferring explicit cross-tab / 401/403 reasons over focus.
        if (reason !== 'focus' || authSyncQueuedReasonRef.current === null) {
          authSyncQueuedReasonRef.current = reason;
        }
        return;
      }

      authSyncInFlightRef.current = true;
      try {
        const res = await fetchMe();
        const prevUser = currentUserRef.current;
        const nextUser = res.authenticated ? res.user : null;
        const currentView = activeViewRef.current;

        const evaluation = evaluateAuthSessionChange(prevUser, nextUser, currentView, reason);

        if (evaluation.shouldResetViewState) {
          resetCachedCsrfToken();
          setAuthEpoch((n) => n + 1);
          setCurrentUser(nextUser);
          currentUserRef.current = nextUser;
        }

        if (evaluation.mustExitView) {
          setPendingProtectedRoute(null);
          setActiveView('events');
          setDossierSlug('');
          setScannerEventSlug('');
          setAdminRoute(DEFAULT_ADMIN_ROUTE);
          syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', false);
        } else if (
          currentView === 'admin' &&
          nextUser?.is_operations_staff &&
          evaluation.shouldResetViewState
        ) {
          const currentAdmin = adminRouteRef.current;
          const nextTab = isAdminTabAllowed(currentAdmin.adminTab, nextUser)
            ? currentAdmin.adminTab
            : getDefaultAdminTab(nextUser);
          const nextAdmin: AdminRouteState = {
            ...DEFAULT_ADMIN_ROUTE,
            adminTab: nextTab,
          };
          setAdminRoute(nextAdmin);
          syncBrowserUrl('admin', nextAdmin, '', false);
        }

        if (evaluation.bannerMessage) {
          setAuthSessionNotice(evaluation.bannerMessage);
        }
      } catch {
        // Network hiccup: never assume logout blindly; backend remains authoritative.
      } finally {
        authSyncInFlightRef.current = false;
        const queued = authSyncQueuedReasonRef.current;
        authSyncQueuedReasonRef.current = null;
        if (queued) {
          void reconcileAuthFromBackend(queued);
        }
      }
    },
    [syncBrowserUrl]
  );

  useEffect(() => {
    const handlePopState = () => {
      const parsed = parseAppRouteFromSearch(window.location.search);
      setIsIndexOpen(false);
      setIsAuthModalOpen(false);

      if (parsed.isUnknownView) {
        setPendingProtectedRoute(null);
        setActiveView('events');
        setDossierSlug('');
        setScannerEventSlug('');
        setAdminRoute(DEFAULT_ADMIN_ROUTE);
        syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', false);
        return;
      }

      if (isProtectedView(parsed.view) && !currentUserRef.current) {
        setPendingProtectedRoute({
          view: parsed.view as PendingProtectedRoute['view'],
          eventSlug: parsed.view === 'checkin' ? parsed.eventSlug : '',
          admin: parsed.view === 'admin' ? parsed.admin : DEFAULT_ADMIN_ROUTE,
        });
      } else {
        setPendingProtectedRoute(null);
      }

      setActiveView(parsed.view);
      setAdminRoute(parsed.admin);
      setScannerEventSlug(parsed.view === 'checkin' ? parsed.eventSlug : '');

      if (parsed.view === 'dossier') {
        setDossierSlug(parsed.eventSlug);
        const list = eventsRef.current;
        if (parsed.eventSlug && list.length > 0) {
          const idx = list.findIndex((e) => e.slug === parsed.eventSlug);
          if (idx >= 0) {
            setActiveIndex(idx);
          } else {
            // Unknown event slug in history: fall back cleanly without looping
            setActiveView('events');
            setDossierSlug('');
            syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', false);
            return;
          }
        }
      } else {
        setDossierSlug('');
      }

      // Revalidate session/permissions from backend whenever navigating into a protected route via history
      if (isProtectedView(parsed.view)) {
        void reconcileAuthFromBackend('focus');
      }
    };
    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, [reconcileAuthFromBackend, syncBrowserUrl]);

  useEffect(() => {
    loadFestivalData();
    fetchMe()
      .then((res) => setCurrentUser(res.authenticated ? res.user : null))
      .catch(() => setCurrentUser(null))
      .finally(() => setAuthLoaded(true));
  }, [loadFestivalData]);

  useEffect(() => {
    const unsubscribe = subscribeToAuthEvents(() => {
      void reconcileAuthFromBackend('cross_tab');
    });

    const handleFocus = () => {
      void reconcileAuthFromBackend('focus');
    };

    const handleVisibility = () => {
      if (document.visibilityState === 'visible') {
        void reconcileAuthFromBackend('focus');
      }
    };

    setAuthRejectionListener((status) => {
      void reconcileAuthFromBackend(status === 401 ? 'auth_error_401' : 'auth_error_403');
    });

    window.addEventListener('focus', handleFocus);
    document.addEventListener('visibilitychange', handleVisibility);

    return () => {
      unsubscribe();
      setAuthRejectionListener(null);
      window.removeEventListener('focus', handleFocus);
      document.removeEventListener('visibilitychange', handleVisibility);
    };
  }, [reconcileAuthFromBackend]);

  useEffect(() => {
    if (activeView !== 'dossier' || loading || loadError || events.length === 0) return;
    if (!dossierSlug) {
      const fallbackSlug = events[activeIndex]?.slug || events[0]?.slug || '';
      if (fallbackSlug) {
        setDossierSlug(fallbackSlug);
        syncBrowserUrl('dossier', DEFAULT_ADMIN_ROUTE, fallbackSlug, false);
      }
      return;
    }
    const idx = events.findIndex((e) => e.slug === dossierSlug);
    if (idx >= 0) {
      setActiveIndex(idx);
    } else {
      // Unknown event slug from direct URL / stale link -> fall back safely to homepage
      setActiveView('events');
      setDossierSlug('');
      syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', false);
    }
  }, [activeView, dossierSlug, loading, loadError, events, activeIndex, syncBrowserUrl]);

  // Enforce strict role-based view guard once session auth is resolved.
  // Signed-out visitors on protected routes see a friendly Sign-In prompt instead of a silent redirect.
  useEffect(() => {
    if (!authLoaded) return;

    if (!currentUser) {
      if (isProtectedView(activeView)) {
        setPendingProtectedRoute((prev) => {
          const nextEventSlug = activeView === 'checkin' ? scannerEventSlug : '';
          const nextAdmin = activeView === 'admin' ? adminRoute : DEFAULT_ADMIN_ROUTE;
          if (
            prev &&
            prev.view === activeView &&
            prev.eventSlug === nextEventSlug &&
            prev.admin === nextAdmin
          ) {
            return prev;
          }
          return {
            view: activeView as PendingProtectedRoute['view'],
            eventSlug: nextEventSlug,
            admin: nextAdmin,
          };
        });
      }
      return;
    }

    if (activeView === 'admin') {
      if (!currentUser.is_operations_staff) {
        setPendingProtectedRoute(null);
        setActiveView('events');
        setAdminRoute(DEFAULT_ADMIN_ROUTE);
        setScannerEventSlug('');
        syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', false);
        setAuthSessionNotice(
          'Your account does not have permission to access the Admin Dashboard.'
        );
      } else if (!isAdminTabAllowed(adminRoute.adminTab, currentUser)) {
        const nextAdmin = {
          ...adminRoute,
          adminTab: getDefaultAdminTab(currentUser),
          bookingId: '',
        };
        setAdminRoute(nextAdmin);
        syncBrowserUrl('admin', nextAdmin, '', false);
      }
    } else if (activeView === 'checkin' && !currentUser.is_checkin_staff) {
      setPendingProtectedRoute(null);
      setActiveView('events');
      setScannerEventSlug('');
      syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', false);
      setAuthSessionNotice(
        'Your account does not have permission to access the Check-In Scanner.'
      );
    }
  }, [authLoaded, activeView, adminRoute, scannerEventSlug, currentUser, syncBrowserUrl]);

  const activeEvent = events[activeIndex] ?? null;
  const nextEvent =
    events.length > 1 ? events[(activeIndex + 1) % events.length] : null;

  const triggerLabTransition = useCallback((onDone: () => void, withZoom = false) => {
    if (zoomTimerRef.current) window.clearTimeout(zoomTimerRef.current);
    if (statusTimerRef.current) window.clearTimeout(statusTimerRef.current);
    const word = LAB_STATUS_WORDS[Math.floor(Math.random() * LAB_STATUS_WORDS.length)];
    setStatusLabel(word);
    if (withZoom) setIsZoomingIntoDossier(true);

    zoomTimerRef.current = window.setTimeout(() => {
      onDone();
      setIsZoomingIntoDossier(false);
      statusTimerRef.current = window.setTimeout(() => setStatusLabel(null), 160);
    }, withZoom ? 420 : 240);
  }, []);

  const handleSelectIndex = useCallback((idx: number) => {
    setActiveIndex(idx);
  }, []);

  const handleOpenDossier = useCallback(() => {
    if (!activeEvent) return;
    setIsIndexOpen(false);
    const targetSlug = activeEvent.slug;
    triggerLabTransition(() => {
      setDossierSlug(targetSlug);
      setActiveView('dossier');
      syncBrowserUrl('dossier', DEFAULT_ADMIN_ROUTE, targetSlug, true);
    }, true);
  }, [activeEvent, syncBrowserUrl, triggerLabTransition]);

  const handleBackToStage = useCallback(() => {
    triggerLabTransition(() => {
      setActiveView('events');
      setDossierSlug('');
      syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', true);
    }, false);
  }, [syncBrowserUrl, triggerLabTransition]);

  const handleJumpFromSchedule = useCallback(
    (idx: number) => {
      setActiveIndex(idx);
      setDossierSlug('');
      setActiveView('events');
      syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', true);
    },
    [syncBrowserUrl]
  );

  const handleJumpNextFromDossier = useCallback(() => {
    if (events.length <= 1) return;
    const nextIdx = (activeIndex + 1) % events.length;
    const nextSlug = events[nextIdx]?.slug || '';
    triggerLabTransition(() => {
      setActiveIndex(nextIdx);
      setDossierSlug(nextSlug);
      setActiveView('dossier');
      syncBrowserUrl('dossier', DEFAULT_ADMIN_ROUTE, nextSlug, true);
    }, false);
  }, [activeIndex, events, syncBrowserUrl, triggerLabTransition]);

  const handleSelectView = useCallback(
    (view: 'events' | 'schedule' | 'admin' | 'bookings' | 'checkin' | 'profile') => {
      if (view === 'admin') {
        if (!currentUser?.is_operations_staff) {
          setPendingProtectedRoute({
            view: 'admin',
            eventSlug: '',
            admin: DEFAULT_ADMIN_ROUTE,
          });
          setIsAuthModalOpen(true);
          return;
        }
        const nextAdmin: AdminRouteState = {
          ...DEFAULT_ADMIN_ROUTE,
          adminTab: getDefaultAdminTab(currentUser),
        };
        setPendingProtectedRoute(null);
        setDossierSlug('');
        setAdminRoute(nextAdmin);
        setActiveView('admin');
        syncBrowserUrl('admin', nextAdmin, '', true);
        void reconcileAuthFromBackend('focus');
        return;
      } else if (view === 'checkin') {
        if (!currentUser?.is_checkin_staff) {
          setPendingProtectedRoute({
            view: 'checkin',
            eventSlug: scannerEventSlug,
            admin: DEFAULT_ADMIN_ROUTE,
          });
          setIsAuthModalOpen(true);
          return;
        }
        setPendingProtectedRoute(null);
        setDossierSlug('');
        setActiveView('checkin');
        syncBrowserUrl('checkin', DEFAULT_ADMIN_ROUTE, scannerEventSlug, true);
        void reconcileAuthFromBackend('focus');
        return;
      } else if (view === 'bookings') {
        if (!currentUser) {
          setPendingProtectedRoute({
            view: 'bookings',
            eventSlug: '',
            admin: DEFAULT_ADMIN_ROUTE,
          });
          setIsAuthModalOpen(true);
          return;
        }
        setPendingProtectedRoute(null);
        setDossierSlug('');
        setActiveView('bookings');
        syncBrowserUrl('bookings', DEFAULT_ADMIN_ROUTE, '', true);
        void reconcileAuthFromBackend('focus');
        return;
      } else if (view === 'profile') {
        if (!currentUser) {
          setPendingProtectedRoute({
            view: 'profile',
            eventSlug: '',
            admin: DEFAULT_ADMIN_ROUTE,
          });
          setIsAuthModalOpen(true);
          return;
        }
        setPendingProtectedRoute(null);
        setDossierSlug('');
        setActiveView('profile');
        syncBrowserUrl('profile', DEFAULT_ADMIN_ROUTE, '', true);
        void reconcileAuthFromBackend('focus');
        return;
      }

      setPendingProtectedRoute(null);
      if (view === 'events' && activeView === 'dossier') {
        handleBackToStage();
      } else {
        setActiveView(view);
        setDossierSlug('');
        setScannerEventSlug('');
        syncBrowserUrl(view, DEFAULT_ADMIN_ROUTE, '', true);
      }
    },
    [activeView, currentUser, handleBackToStage, reconcileAuthFromBackend, scannerEventSlug, syncBrowserUrl]
  );

  const handleAdminRouteChange = useCallback(
    (patch: Partial<AdminRouteState>, pushHistory = false) => {
      setAdminRoute((prev) => {
        const next = { ...prev, ...patch };
        syncBrowserUrl('admin', next, '', pushHistory);
        return next;
      });
    },
    [syncBrowserUrl]
  );

  const handleProfileUserRefreshed = useCallback((user: AuthUser) => {
    setCurrentUser((prev) => {
      if (
        prev &&
        prev.id === user.id &&
        prev.email === user.email &&
        prev.full_name === user.full_name &&
        prev.phone === user.phone &&
        prev.role === user.role &&
        prev.is_verified === user.is_verified &&
        prev.is_staff === user.is_staff &&
        prev.is_superuser === user.is_superuser &&
        prev.is_event_admin === user.is_event_admin &&
        prev.is_finance_admin === user.is_finance_admin &&
        prev.is_super_or_tech_admin === user.is_super_or_tech_admin &&
        prev.is_operations_staff === user.is_operations_staff &&
        prev.is_checkin_staff === user.is_checkin_staff
      ) {
        return prev;
      }
      return user;
    });
  }, []);

  const handleProfileLogout = useCallback(() => {
    setCurrentUser(null);
    setAuthSessionNotice(null);
    setAuthEpoch((n) => n + 1);
    setActiveView('events');
    syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', true);
  }, [syncBrowserUrl]);

  const handleProfileClose = useCallback(() => {
    setActiveView('events');
    syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', true);
  }, [syncBrowserUrl]);

  const handleOpenScannerFromAdmin = useCallback(
    (eventSlug = '') => {
      setScannerEventSlug(eventSlug);
      setActiveView('checkin');
      syncBrowserUrl('checkin', adminRoute, eventSlug, true);
    },
    [adminRoute, syncBrowserUrl]
  );

  return (
    <div className="relative flex min-h-dvh w-full flex-col justify-between overflow-hidden bg-[#F3F2EE] text-[#111111]">
      {activeView === 'events' && !loading && !loadError && activeEvent && (
        <div
          className={`pointer-events-none absolute inset-0 z-0 overflow-hidden transition-opacity duration-500 ${showPrologue && !prologueRevealingStage ? 'opacity-0' : 'opacity-100'
            }`}
          aria-hidden="true"
        >
          <ResponsiveBackdropPicture
            desktopUrl={siteSettings?.homepage_bg_desktop_resolved}
            mobileUrl={siteSettings?.homepage_bg_mobile_resolved}
            fallbackUrl="/stage-bg.webp"
            className="block h-full w-full"
            imgClassName="h-full w-full object-cover object-center select-none"
          />
          <div
            className="hidden md:block [@media(orientation:landscape)_and_(max-height:560px)]:hidden absolute inset-0"
            style={{
              background:
                'radial-gradient(ellipse 36% 44% at 10% 18%, rgba(243,242,238,0.82) 0%, rgba(243,242,238,0.45) 55%, rgba(243,242,238,0) 100%)',
            }}
          />
          <div
            className="md:hidden [@media(orientation:landscape)_and_(max-height:560px)]:block absolute inset-0"
            style={{
              background:
                'linear-gradient(180deg, rgba(243,242,238,0.9) 0%, rgba(243,242,238,0.78) 28%, rgba(243,242,238,0) 44%)',
            }}
          />
        </div>
      )}

      <div className="film-grain" aria-hidden="true" />

      <div
        className={`relative z-50 shrink-0 transition-opacity duration-400 ${showPrologue && !prologueRevealingStage ? 'opacity-0 pointer-events-none' : 'opacity-100'
          }`}
      >
        <Navbar
          events={events}
          activeIndex={activeIndex}
          activeView={activeView}
          currentUser={currentUser}
          statusLabel={statusLabel}
          isIndexOpen={isIndexOpen}
          onToggleIndex={() => setIsIndexOpen((v) => !v)}
          onCloseIndex={() => setIsIndexOpen(false)}
          onSelectView={handleSelectView}
          onOpenAuth={() => setIsAuthModalOpen(true)}
          onSelectEvent={(idx) => {
            handleSelectIndex(idx);
            if (activeView === 'dossier') {
              setActiveView('events');
              setDossierSlug('');
              syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', true);
            }
          }}
          onReplayPrologue={handleReplayPrologue}
        />
      </div>

      <main
        className={`relative flex flex-1 flex-col justify-start md:justify-between pt-2 md:pt-3 [@media(orientation:landscape)_and_(max-height:560px)]:pt-10 transition-opacity duration-400 ${showPrologue && !prologueRevealingStage ? 'opacity-0 pointer-events-none' : 'opacity-100'
          }`}
      >
        {loading ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-3 px-4 text-center">
            <p className="font-eyebrow text-[#891A20]">LOADING ARCHIVE</p>
            <p className="font-serif-display text-[32px] uppercase">
              FILM FEST 2027 · REC
            </p>
          </div>
        ) : loadError ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-4 px-6 text-center max-w-md mx-auto">
            <p className="font-eyebrow text-[#891A20]">BACKEND UNAVAILABLE</p>
            <h1 className="font-serif-display text-[32px] uppercase leading-tight">
              COULD NOT LOAD EVENTS
            </h1>
            <p className="text-[13px] text-[#111111]/75">{loadError}</p>
            <button
              type="button"
              onClick={loadFestivalData}
              className="inline-flex items-center gap-1.5 border border-[#111111] bg-[#111111] px-4 py-2 text-[12px] font-medium text-[#F3F2EE] hover:bg-[#891A20] hover:border-[#891A20] cursor-pointer"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              <span>Retry Connection</span>
            </button>
          </div>
        ) : !activeEvent ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-4 px-6 text-center max-w-lg mx-auto">
            <p className="font-eyebrow text-[#891A20]">FILM FEST 2027 · 22–23 JAN 2027</p>
            <h1 className="font-serif-display text-[36px] sm:text-[46px] uppercase leading-none">
              NO EVENTS PUBLISHED YET
            </h1>
            <p className="text-[13.5px] text-[#111111]/75">
              Events are dynamically managed by the Film Club REC organizers and will appear here once published.
            </p>
            {currentUser?.is_event_admin ? (
              <button
                type="button"
                onClick={() => handleSelectView('admin')}
                className="inline-flex items-center gap-1.5 border border-[#111111] bg-[#111111] px-4 py-2 text-[12px] font-medium text-[#F3F2EE] hover:bg-[#891A20] hover:border-[#891A20] cursor-pointer"
              >
                <Plus className="h-3.5 w-3.5" />
                <span>Open Admin Studio</span>
              </button>
            ) : !currentUser ? (
              <button
                type="button"
                onClick={() => setIsAuthModalOpen(true)}
                className="inline-flex items-center gap-1.5 border border-[#111111] bg-[#111111] px-4 py-2 text-[12px] font-medium text-[#F3F2EE] hover:bg-[#891A20] hover:border-[#891A20] cursor-pointer"
              >
                <span>Sign In</span>
              </button>
            ) : null}
          </div>
        ) : (
          <>
            <EditorialChrome
              event={activeEvent}
              activeIndex={activeIndex}
              totalCount={events.length}
              onOpenDossier={handleOpenDossier}
              isSettling={isSettling}
              isZoomingIntoDossier={isZoomingIntoDossier}
              isPrimaryHeading={activeView === 'events'}
            />

            <div className="order-2 relative flex-1 md:flex-none md:absolute md:inset-0 z-20 flex items-center justify-center pb-[152px] md:pb-0 min-h-[260px] md:min-h-0">
              <DiscCarousel
                events={events}
                activeIndex={activeIndex}
                onSelectIndex={handleSelectIndex}
                onOpenDossier={handleOpenDossier}
                isOverlayOpen={isIndexOpen || isAuthModalOpen || activeView !== 'events' || showPrologue}
                isZoomingIntoDossier={isZoomingIntoDossier}
                onSettleChange={setIsSettling}
              />
            </div>
          </>
        )}
      </main>

      <AnimatePresence>
        {isZoomingIntoDossier && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 0.72 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.32 }}
            className="pointer-events-none fixed inset-0 z-30 bg-[#F3F2EE]"
          />
        )}
      </AnimatePresence>

      <AnimatePresence>
        {activeView === 'schedule' && (
          <ScheduleOverlay
            events={events}
            schedule={schedule}
            onClose={() => {
              setActiveView('events');
              syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', true);
            }}
            onJumpToEvent={handleJumpFromSchedule}
          />
        )}
      </AnimatePresence>

      <AnimatePresence>
        {activeView === 'dossier' && activeEvent && (
          <EventDossierView
            event={activeEvent}
            nextEvent={nextEvent}
            currentUser={currentUser}
            onOpenAuth={() => setIsAuthModalOpen(true)}
            onOpenMyBookings={() => {
              setActiveView('bookings');
              setDossierSlug('');
              syncBrowserUrl('bookings', DEFAULT_ADMIN_ROUTE, '', true);
              void reconcileAuthFromBackend('focus');
            }}
            onBackToStage={handleBackToStage}
            onJumpNextEvent={handleJumpNextFromDossier}
          />
        )}
      </AnimatePresence>

      <AnimatePresence>
        {activeView === 'bookings' && currentUser && (
          <MyBookingsView
            key={`bookings-${currentUser.id}-${currentUser.role}-${authEpoch}`}
            currentUser={currentUser}
            onOpenProfile={() => handleSelectView('profile')}
            onLogout={() => {
              setCurrentUser(null);
              setAuthSessionNotice(null);
              setAuthEpoch((n) => n + 1);
              setActiveView('events');
              syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', true);
            }}
            onGoToEvents={() => {
              setActiveView('events');
              syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', true);
            }}
            onClose={() => {
              setActiveView('events');
              syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', true);
            }}
          />
        )}
      </AnimatePresence>

      <AnimatePresence>
        {activeView === 'checkin' && currentUser?.is_checkin_staff && (
          <ScannerView
            key={`checkin-${currentUser.id}-${currentUser.role}-${authEpoch}`}
            currentUser={currentUser}
            events={events}
            initialEventSlug={scannerEventSlug}
            onOpenProfile={() => handleSelectView('profile')}
            onBackToAdmin={
              currentUser.is_operations_staff
                ? () => {
                  setActiveView('admin');
                  syncBrowserUrl('admin', adminRoute, '', true);
                }
                : undefined
            }
            onLogout={() => {
              setCurrentUser(null);
              setAuthSessionNotice(null);
              setAuthEpoch((n) => n + 1);
              syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', true);
            }}
            onClose={() => {
              setActiveView('events');
              syncBrowserUrl('events', adminRoute, '', true);
            }}
          />
        )}
      </AnimatePresence>

      <AnimatePresence>
        {activeView === 'admin' && currentUser?.is_operations_staff && (
          <AdminEventsView
            key={`admin-${currentUser.id}-${currentUser.role}-${authEpoch}`}
            currentUser={currentUser}
            routeState={adminRoute}
            onRouteChange={handleAdminRouteChange}
            onOpenScanner={handleOpenScannerFromAdmin}
            onOpenProfile={() => handleSelectView('profile')}
            onAuthChange={(user) => {
              setCurrentUser(user);
              setAuthEpoch((n) => n + 1);
              if (!user) {
                setAuthSessionNotice(null);
              }
            }}
            onEventsMutated={loadFestivalData}
            onSiteSettingsMutated={setSiteSettings}
            onClose={() => {
              setActiveView('events');
              syncBrowserUrl('events', adminRoute, '', true);
            }}
          />
        )}
      </AnimatePresence>

      <AnimatePresence>
        {activeView === 'profile' && currentUser && (
          <ProfileView
            key={`profile-${currentUser.id}-${currentUser.role}-${authEpoch}`}
            currentUser={currentUser}
            onUserRefreshed={handleProfileUserRefreshed}
            onOpenBookings={() => handleSelectView('bookings')}
            onOpenCheckIn={
              currentUser.is_checkin_staff ? () => handleSelectView('checkin') : undefined
            }
            onOpenAdmin={
              currentUser.is_operations_staff ? () => handleSelectView('admin') : undefined
            }
            onLogout={handleProfileLogout}
            onClose={handleProfileClose}
          />
        )}
      </AnimatePresence>

      {authLoaded && !currentUser && isProtectedView(activeView) && (() => {
        const prompt = getProtectedRouteAccessMessage(activeView);
        return (
          <div className="fixed inset-0 z-40 flex items-center justify-center overflow-y-auto bg-[#F3F2EE] px-4 pt-12 pb-24 text-[#111111]">
            <div className="w-full max-w-md border border-[#111111] bg-white/85 p-6 sm:p-8 text-center space-y-5 shadow-[0_14px_40px_rgba(0,0,0,0.08)]">
              <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-full border border-[#111111]/25 bg-[#F3F2EE]">
                <Lock className="h-5 w-5 text-[#891A20]" aria-hidden="true" />
              </div>
              <div className="space-y-2">
                <p className="font-eyebrow text-[#891A20]">FILM FEST 2027 · SIGN IN REQUIRED</p>
                <h1 className="font-serif-display text-[28px] sm:text-[32px] uppercase leading-tight">
                  {prompt.title}
                </h1>
                <p className="text-[13px] leading-relaxed text-[#111111]/75">
                  {prompt.description}
                </p>
              </div>
              <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-center gap-2.5 pt-1">
                <button
                  type="button"
                  onClick={() => setIsAuthModalOpen(true)}
                  className="bg-[#111111] px-5 py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] transition-colors cursor-pointer"
                >
                  Sign In
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setPendingProtectedRoute(null);
                    setActiveView('events');
                    setDossierSlug('');
                    setScannerEventSlug('');
                    setAdminRoute(DEFAULT_ADMIN_ROUTE);
                    syncBrowserUrl('events', DEFAULT_ADMIN_ROUTE, '', true);
                  }}
                  className="border border-[#111111]/40 px-5 py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#111111] hover:border-[#111111] transition-colors cursor-pointer"
                >
                  Back to Events
                </button>
              </div>
            </div>
          </div>
        );
      })()}

      {authSessionNotice && (
        <div
          role="alert"
          aria-live="assertive"
          className="fixed top-14 left-1/2 -translate-x-1/2 z-[70] w-[min(92vw,560px)] border border-[#891A20] bg-[#111111] px-4 py-3 text-[#F3F2EE] shadow-xl flex items-start gap-3"
        >
          <AlertTriangle className="h-4 w-4 text-[#E9C68D] shrink-0 mt-0.5" />
          <div className="flex-1 min-w-0 text-[12.5px] leading-snug">
            <p className="font-mono text-[10px] uppercase tracking-wider text-[#E9C68D] mb-0.5">
              Session Updated
            </p>
            <p>{authSessionNotice}</p>
          </div>
          <button
            type="button"
            onClick={() => setAuthSessionNotice(null)}
            aria-label="Dismiss session notification"
            className="text-[#F3F2EE]/70 hover:text-white p-0.5 shrink-0 cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {isAuthModalOpen && (
        <AuthView
          initialResetToken={initialResetToken}
          onResetTokenCleared={() => {
            setInitialResetToken(null);
            const url = new URL(window.location.href);
            if (url.searchParams.has('reset_token')) {
              url.searchParams.delete('reset_token');
              window.history.replaceState({}, '', url.toString());
            }
          }}
          onSuccess={(user) => {
            setCurrentUser(user);
            setAuthEpoch((n) => n + 1);
            setIsAuthModalOpen(false);
            const dest = resolvePostLoginDestination(
              user,
              pendingProtectedRoute,
              activeView,
              adminRoute
            );
            setPendingProtectedRoute(null);
            setAuthSessionNotice(dest.unauthorizedMessage);
            setScannerEventSlug(dest.view === 'checkin' ? dest.eventSlug : '');
            setAdminRoute(dest.admin);
            setActiveView(dest.view);
            if (dest.view === 'dossier') {
              syncBrowserUrl('dossier', DEFAULT_ADMIN_ROUTE, dossierSlug, false);
            } else {
              syncBrowserUrl(dest.view, dest.admin, dest.eventSlug, true);
            }
          }}
          onClose={() => setIsAuthModalOpen(false)}
        />
      )}

      {showPrologue && (
        <ArchivalPrologue
          readiness={prologueReadiness}
          onRevealStageStart={handlePrologueRevealStageStart}
          onComplete={handlePrologueComplete}
        />
      )}
    </div>
  );
}

export default App;
