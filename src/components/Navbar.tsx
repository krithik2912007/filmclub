import React, { useEffect, useRef } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { ChevronDown } from 'lucide-react';
import type { AuthUser, FestivalEvent } from '../types/api';
import { getPrimaryNavItems } from '../features/admin/adminNavigation';

interface NavbarProps {
  events: FestivalEvent[];
  activeIndex: number;
  activeView: 'events' | 'schedule' | 'dossier' | 'admin' | 'bookings' | 'checkin' | 'profile';
  currentUser: AuthUser | null;
  statusLabel: string | null;
  isIndexOpen: boolean;
  onToggleIndex: () => void;
  onCloseIndex: () => void;
  onSelectView: (view: 'events' | 'schedule' | 'admin' | 'bookings' | 'checkin' | 'profile') => void;
  onOpenAuth: () => void;
  onSelectEvent: (index: number) => void;
  onReplayPrologue?: () => void;
}

const HoverLabel: React.FC<{ text: string }> = ({ text }) => (
  <span className="a24-hover-link">
    <span className="a24-hover-primary">{text}</span>
    <span className="a24-hover-secondary" aria-hidden="true">
      {text}
    </span>
  </span>
);

export const Navbar: React.FC<NavbarProps> = ({
  events,
  activeIndex,
  activeView,
  currentUser,
  statusLabel,
  isIndexOpen,
  onToggleIndex,
  onCloseIndex,
  onSelectView,
  onOpenAuth,
  onSelectEvent,
  onReplayPrologue,
}) => {
  const navRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!isIndexOpen) return;
    const handleOutside = (e: MouseEvent) => {
      if (navRef.current && !navRef.current.contains(e.target as Node)) {
        onCloseIndex();
      }
    };
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCloseIndex();
    };
    document.addEventListener('mousedown', handleOutside);
    window.addEventListener('keydown', handleEsc);
    return () => {
      document.removeEventListener('mousedown', handleOutside);
      window.removeEventListener('keydown', handleEsc);
    };
  }, [isIndexOpen, onCloseIndex]);

  const isScrollView =
    activeView === 'dossier' ||
    activeView === 'admin' ||
    activeView === 'bookings' ||
    activeView === 'checkin' ||
    activeView === 'profile';

  const navItems = getPrimaryNavItems(currentUser, activeView, isIndexOpen);

  return (
    <>
      <AnimatePresence>
        {isIndexOpen && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.35 }}
            onClick={onCloseIndex}
            className="fixed inset-0 z-40 bg-black/28 backdrop-blur-[1px]"
          />
        )}
      </AnimatePresence>

      <header
        ref={navRef}
        className="fixed bottom-[max(1rem,env(safe-area-inset-bottom))] left-1/2 -translate-x-1/2 md:bottom-auto md:top-0 md:left-0 md:right-0 md:translate-x-0 z-50 flex flex-col items-center pointer-events-none"
      >
        <div
          className={`pointer-events-auto relative flex flex-col items-center max-w-[94vw] md:max-w-none transition-colors duration-300 ${
            isIndexOpen
              ? 'bg-white shadow-[0_18px_50px_rgba(0,0,0,0.16)]'
              : isScrollView
                ? 'bg-white md:w-full md:bg-[#F3F2EE]/92 md:backdrop-blur-md md:border-b md:border-[#111111]/10 shadow-[0_10px_28px_rgba(0,0,0,0.12)] md:shadow-none'
                : 'bg-white md:bg-transparent shadow-[0_10px_28px_rgba(0,0,0,0.12)] md:shadow-none [@media(orientation:landscape)_and_(max-height:560px)]:w-full [@media(orientation:landscape)_and_(max-height:560px)]:bg-[#F3F2EE]/88 [@media(orientation:landscape)_and_(max-height:560px)]:backdrop-blur-sm [@media(orientation:landscape)_and_(max-height:560px)]:border-b [@media(orientation:landscape)_and_(max-height:560px)]:border-[#111111]/10'
          }`}
        >
          <nav
            aria-label="Primary Navigation"
            className="flex items-center justify-center px-3 py-2 sm:px-4 md:pt-2.5 md:pb-1.5 [@media(orientation:landscape)_and_(max-height:560px)]:py-1.5 gap-2 sm:gap-5 whitespace-nowrap overflow-x-auto max-w-full"
          >
            <button
              type="button"
              onClick={() => {
                onSelectView('events');
                onSelectEvent(0);
                onCloseIndex();
              }}
              className="font-serif-display text-[14px] sm:text-[18px] tracking-[-0.02em] font-semibold text-[#111111] px-0.5 sm:px-1 py-0.5 cursor-pointer hover:opacity-75 transition-opacity whitespace-nowrap shrink-0"
            >
              FILM FEST ’27
            </button>

            {statusLabel ? (
              <motion.span
                key={statusLabel}
                initial={{ opacity: 0, y: 4 }}
                animate={{ opacity: 0.72, y: 0 }}
                transition={{ duration: 0.16 }}
                className="font-sans text-[12px] sm:text-[13px] font-medium tracking-[-0.02em] text-[#111111] px-1 py-0.5"
              >
                {statusLabel}
              </motion.span>
            ) : (
              <div className="flex items-center gap-2 sm:gap-5 text-[11.5px] sm:text-[13px]">
                {navItems.map((item) => {
                  if (item.key === 'index') {
                    return (
                      <button
                        key={item.key}
                        type="button"
                        onClick={onToggleIndex}
                        aria-expanded={isIndexOpen}
                        disabled={events.length === 0}
                        className={`inline-flex shrink-0 items-center gap-1 text-[11.5px] sm:text-[13px] font-medium tracking-[-0.02em] text-[#111111] px-0.5 sm:px-1.5 py-0.5 cursor-pointer hover:opacity-75 transition-opacity disabled:opacity-35 ${
                          item.active ? 'opacity-100' : 'opacity-70'
                        }`}
                      >
                        <HoverLabel text="Index" />
                        <span className="font-mono text-[11px] opacity-65">
                          {String(events.length).padStart(2, '0')}
                        </span>
                        <ChevronDown
                          className={`h-3.5 w-3.5 transition-transform duration-300 ${
                            isIndexOpen ? 'rotate-180' : 'rotate-0'
                          }`}
                        />
                      </button>
                    );
                  }

                  const handleClick = () => {
                    onCloseIndex();
                    if (item.key === 'signin') {
                      onOpenAuth();
                    } else if (item.key === 'events') {
                      onSelectView('events');
                    } else if (item.key === 'schedule') {
                      onSelectView(activeView === 'schedule' ? 'events' : 'schedule');
                    } else if (item.key === 'bookings') {
                      onSelectView(activeView === 'bookings' ? 'events' : 'bookings');
                    } else if (item.key === 'checkin') {
                      onSelectView(activeView === 'checkin' ? 'events' : 'checkin');
                    } else if (item.key === 'admin') {
                      onSelectView(activeView === 'admin' ? 'events' : 'admin');
                    } else if (item.key === 'profile') {
                      onSelectView(activeView === 'profile' ? 'events' : 'profile');
                    }
                  };

                  const activeColor = item.accent ? 'text-[#891A20]' : 'text-[#111111]';
                  const dotColor = item.accent ? 'bg-[#891A20]' : 'bg-[#111111]';

                  return (
                    <button
                      key={item.key}
                      type="button"
                      onClick={handleClick}
                      aria-current={item.active ? 'page' : undefined}
                      title={item.key === 'profile' ? 'View Profile' : undefined}
                      className={`relative shrink-0 text-[11.5px] sm:text-[13px] font-medium tracking-[-0.02em] px-0.5 sm:px-1 py-0.5 transition-opacity cursor-pointer ${
                        item.key === 'signin'
                          ? 'text-[#111111] opacity-75 hover:opacity-100'
                          : item.active
                            ? `${activeColor} opacity-100`
                            : 'text-[#111111] opacity-55 hover:opacity-95'
                      }`}
                    >
                      {item.key === 'profile' ? (
                        <span className="inline-flex items-center gap-1.5">
                          <span
                            aria-hidden="true"
                            className="inline-flex h-5 w-5 items-center justify-center rounded-full border border-[#111111]/40 bg-[#111111] font-mono text-[9px] text-[#F3F2EE]"
                          >
                            {item.initials || 'PR'}
                          </span>
                          <HoverLabel text={item.label} />
                        </span>
                      ) : (
                        <HoverLabel text={item.label} />
                      )}
                      {item.active && (
                        <motion.span
                          layoutId="nav-active-dot"
                          className={`absolute left-1/2 -bottom-[2px] md:-bottom-1 h-[3.5px] w-[3.5px] -translate-x-1/2 rounded-full ${dotColor}`}
                        />
                      )}
                    </button>
                  );
                })}
              </div>
            )}
          </nav>

          <AnimatePresence>
            {isIndexOpen && (
              <motion.div
                initial={{ height: 0, opacity: 0 }}
                animate={{ height: 'auto', opacity: 1 }}
                exit={{ height: 0, opacity: 0 }}
                transition={{ duration: 0.56, ease: [0.32, 0.72, 0, 1] }}
                className="flex flex-col w-[310px] sm:w-[410px] max-h-[calc(100dvh-5.5rem)] [@media(orientation:landscape)_and_(max-height:560px)]:max-h-[calc(100dvh-3.25rem)] overflow-hidden bg-white border-t border-[#111111]/15 order-first md:order-last"
              >
                <div className="shrink-0 px-3.5 py-2.5 flex items-center justify-between gap-4 border-b border-[#111111]/15">
                  <span className="font-eyebrow text-[9px] sm:text-[10px] tracking-[0.12em] text-[#111111]/60 whitespace-nowrap">
                    FILM FEST 2027 · DISC INDEX
                  </span>
                  <span className="font-eyebrow text-[9px] sm:text-[10px] tracking-[0.12em] text-[#111111]/60 shrink-0 whitespace-nowrap">
                    MODE · FEE
                  </span>
                </div>

                <ul className="flex-1 min-h-0 divide-y divide-[#111111]/12 py-1 max-h-[300px] overflow-y-auto swiss-scroll">
                  {events.map((item, idx) => {
                    const isCurrent = idx === activeIndex;
                    return (
                      <li key={item.id}>
                        <button
                          type="button"
                          onClick={() => {
                            onSelectView('events');
                            onSelectEvent(idx);
                            onCloseIndex();
                          }}
                          className={`group flex w-full items-center justify-between gap-3 px-3 py-2 text-left transition-colors cursor-pointer ${
                            isCurrent
                              ? 'bg-[#111111] text-[#F3F2EE]'
                              : 'text-[#111111] hover:bg-[#111111] hover:text-[#F3F2EE]'
                          }`}
                        >
                          <div className="flex items-baseline gap-2.5 min-w-0">
                            <span
                              className={`font-mono text-[10px] ${
                                isCurrent
                                  ? 'text-[#F3F2EE]/70'
                                  : 'text-[#111111]/45 group-hover:text-[#F3F2EE]/70'
                              }`}
                            >
                              {String(idx + 1).padStart(2, '0')}
                            </span>
                            <span className="text-[13px] font-medium tracking-[-0.02em] truncate">
                              {item.official_name}
                            </span>
                          </div>
                          <span
                            className={`font-mono text-[10px] shrink-0 ${
                              isCurrent
                                ? 'text-[#F3F2EE]/80'
                                : 'text-[#111111]/55 group-hover:text-[#F3F2EE]/80'
                            }`}
                          >
                            {item.registration_mode === 'INDIVIDUAL' ? 'SOLO' : 'TEAM'} · ₹{item.fee_rupees}
                          </span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
                {onReplayPrologue && (
                  <div className="shrink-0 border-t border-[#111111]/12 px-4 py-2 flex items-center justify-between bg-[#ECEAE4]/60">
                    <span className="font-mono text-[9px] uppercase tracking-[0.16em] text-[#6E6D68]">
                      OPENING ARCHIVE
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        onCloseIndex();
                        onReplayPrologue();
                      }}
                      className="font-mono text-[10px] uppercase tracking-[0.14em] text-[#111111] hover:underline cursor-pointer"
                    >
                      Replay Prologue ↻
                    </button>
                  </div>
                )}
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </header>
    </>
  );
};
