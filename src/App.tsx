import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { RefreshCw, Plus } from 'lucide-react';
import type { AuthUser, FestivalEvent, ScheduleResponse } from './types/api';
import {
  fetchMe,
  fetchPublicEvents,
  fetchPublicSchedule,
} from './lib/api-client';
import { Navbar } from './components/Navbar';
import { DiscCarousel } from './components/DiscCarousel';
import { EditorialChrome } from './components/EditorialChrome';
import { ScheduleOverlay } from './components/ScheduleOverlay';
import { EventDossierView } from './components/EventDossierView';
import { AdminEventsView } from './features/admin/AdminEventsView';
import type { OperationsTab } from './features/admin/AdminOperationsPanel';
import { AuthView } from './features/auth/AuthView';
import { MyBookingsView } from './features/bookings/MyBookingsView';
import { ScannerView } from './features/checkin/ScannerView';
import { ArchivalPrologue } from './features/prologue/ArchivalPrologue';
import {
  usePrologueReadiness,
  shouldPlayPrologue,
  markPrologueSeen,
} from './features/prologue/usePrologueReadiness';

const LAB_STATUS_WORDS = ['Projecting...', 'Developing...', 'Splicing...', 'Spooling...', 'Printing...'];

function getDefaultAdminTab(user: AuthUser): 'events' | OperationsTab {
  if (user.role === 'FINANCE_ADMIN') return 'finance';
  if (user.role === 'TECH_ADMIN') return 'roles';
  if (user.is_event_admin) return 'events';
  return 'bookings';
}

export function App() {
  const [events, setEvents] = useState<FestivalEvent[]>([]);
  const [schedule, setSchedule] = useState<ScheduleResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [currentUser, setCurrentUser] = useState<AuthUser | null>(null);
  const [isAuthModalOpen, setIsAuthModalOpen] = useState<boolean>(false);
  const [initialResetToken, setInitialResetToken] = useState<string | null>(() => {
    const token = new URLSearchParams(window.location.search).get('reset_token');
    return token ? token.trim() : null;
  });

  const [activeIndex, setActiveIndex] = useState<number>(0);
  const [activeView, setActiveView] = useState<'events' | 'schedule' | 'dossier' | 'admin' | 'bookings' | 'checkin'>('events');
  const [adminInitialTab, setAdminInitialTab] = useState<'events' | OperationsTab>('events');
  const [isIndexOpen, setIsIndexOpen] = useState<boolean>(false);
  const [isZoomingIntoDossier, setIsZoomingIntoDossier] = useState<boolean>(false);
  const [isSettling, setIsSettling] = useState<boolean>(false);
  const [statusLabel, setStatusLabel] = useState<string | null>(null);
  const [showPrologue, setShowPrologue] = useState<boolean>(() => shouldPlayPrologue());
  const [prologueRevealingStage, setPrologueRevealingStage] = useState<boolean>(false);
  const zoomTimerRef = useRef<number | null>(null);
  const statusTimerRef = useRef<number | null>(null);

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
      const [evList, sched] = await Promise.all([
        fetchPublicEvents(),
        fetchPublicSchedule(),
      ]);
      setEvents(evList);
      setSchedule(sched);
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

  useEffect(() => {
    loadFestivalData();
    fetchMe()
      .then((res) => setCurrentUser(res.user))
      .catch(() => setCurrentUser(null));
  }, [loadFestivalData]);

  // Enforce strict role-based view guard
  useEffect(() => {
    if (activeView === 'admin' && !currentUser?.is_operations_staff) {
      setActiveView('events');
    } else if (activeView === 'checkin' && !currentUser?.is_checkin_staff) {
      setActiveView('events');
    } else if (activeView === 'bookings' && !currentUser) {
      setActiveView('events');
    }
  }, [activeView, currentUser]);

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
    triggerLabTransition(() => {
      setActiveView('dossier');
    }, true);
  }, [activeEvent, triggerLabTransition]);

  const handleBackToStage = useCallback(() => {
    triggerLabTransition(() => {
      setActiveView('events');
    }, false);
  }, [triggerLabTransition]);

  const handleJumpFromSchedule = useCallback((idx: number) => {
    setActiveIndex(idx);
    setActiveView('events');
  }, []);

  const handleJumpNextFromDossier = useCallback(() => {
    if (events.length <= 1) return;
    const nextIdx = (activeIndex + 1) % events.length;
    triggerLabTransition(() => {
      setActiveIndex(nextIdx);
      setActiveView('dossier');
    }, false);
  }, [activeIndex, events.length, triggerLabTransition]);

  const handleSelectView = useCallback(
    (view: 'events' | 'schedule' | 'admin' | 'bookings' | 'checkin') => {
      if (view === 'admin') {
        if (!currentUser?.is_operations_staff) {
          setIsAuthModalOpen(true);
          return;
        }
        setAdminInitialTab(getDefaultAdminTab(currentUser));
      } else if (view === 'checkin' && !currentUser?.is_checkin_staff) {
        setIsAuthModalOpen(true);
        return;
      } else if (view === 'bookings' && !currentUser) {
        setIsAuthModalOpen(true);
        return;
      }

      if (view === 'events' && activeView === 'dossier') {
        handleBackToStage();
      } else {
        setActiveView(view);
      }
    },
    [activeView, currentUser, handleBackToStage]
  );

  return (
    <div className="relative flex min-h-dvh w-full flex-col justify-between overflow-hidden bg-[#F3F2EE] text-[#111111]">
      {activeView === 'events' && !loading && !loadError && activeEvent && (
        <div
          className={`pointer-events-none absolute inset-0 z-0 overflow-hidden transition-opacity duration-500 ${
            showPrologue && !prologueRevealingStage ? 'opacity-0' : 'opacity-100'
          }`}
          aria-hidden="true"
        >
          <img
            src="/stage-bg.webp"
            alt=""
            className="h-full w-full object-cover object-center select-none"
          />
          <div
            className="absolute inset-0 hidden md:block"
            style={{
              background:
                'radial-gradient(ellipse 36% 44% at 10% 18%, rgba(243,242,238,0.82) 0%, rgba(243,242,238,0.45) 55%, rgba(243,242,238,0) 100%)',
            }}
          />
          <div
            className="absolute inset-0 md:hidden"
            style={{
              background:
                'linear-gradient(180deg, rgba(243,242,238,0.9) 0%, rgba(243,242,238,0.78) 28%, rgba(243,242,238,0) 44%)',
            }}
          />
        </div>
      )}

      <div className="film-grain" aria-hidden="true" />

      <div
        className={`relative z-30 shrink-0 transition-opacity duration-400 ${
          showPrologue && !prologueRevealingStage ? 'opacity-0 pointer-events-none' : 'opacity-100'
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
            }
          }}
          onReplayPrologue={handleReplayPrologue}
        />
      </div>

      <main
        className={`relative flex flex-1 flex-col justify-start md:justify-between pt-2 md:pt-3 transition-opacity duration-400 ${
          showPrologue && !prologueRevealingStage ? 'opacity-0 pointer-events-none' : 'opacity-100'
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
            />

            <div className="order-2 relative flex-1 md:flex-none md:absolute md:inset-0 z-20 flex items-center justify-center pb-16 md:pb-0 min-h-[280px] md:min-h-0">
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
            onClose={() => setActiveView('events')}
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
            onOpenMyBookings={() => setActiveView('bookings')}
            onBackToStage={handleBackToStage}
            onJumpNextEvent={handleJumpNextFromDossier}
            onOpenAdmin={currentUser?.is_event_admin ? () => handleSelectView('admin') : undefined}
          />
        )}
      </AnimatePresence>

      <AnimatePresence>
        {activeView === 'bookings' && currentUser && (
          <MyBookingsView
            currentUser={currentUser}
            onLogout={() => setCurrentUser(null)}
            onGoToEvents={() => setActiveView('events')}
            onClose={() => setActiveView('events')}
          />
        )}
      </AnimatePresence>

      <AnimatePresence>
        {activeView === 'checkin' && currentUser?.is_checkin_staff && (
          <ScannerView
            currentUser={currentUser}
            events={events}
            onLogout={() => setCurrentUser(null)}
            onClose={() => setActiveView('events')}
          />
        )}
      </AnimatePresence>

      <AnimatePresence>
        {activeView === 'admin' && currentUser?.is_operations_staff && (
          <AdminEventsView
            currentUser={currentUser}
            initialTab={adminInitialTab}
            onAuthChange={setCurrentUser}
            onEventsMutated={loadFestivalData}
            onClose={() => setActiveView('events')}
          />
        )}
      </AnimatePresence>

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
            setIsAuthModalOpen(false);
            if (user.is_operations_staff) {
              setAdminInitialTab(getDefaultAdminTab(user));
              setActiveView('admin');
            } else if (user.role === 'VOLUNTEER' && user.is_checkin_staff) {
              setActiveView('checkin');
            } else if (activeView !== 'dossier') {
              setActiveView('bookings');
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
