import { useEffect, useState } from 'react';

export const PROLOGUE_ASSETS = {
  landscape: '/prologue/hero-landscape.webp',
  male: '/prologue/prologue-male.webp',
  female: '/prologue/prologue-female.webp',
  disc: '/prologue/prologue-disc.webp',
} as const;

export const PROLOGUE_SESSION_KEY = 'ff27_prologue_seen';

const OPERATIONAL_VIEWS = new Set(['admin', 'checkin', 'bookings', 'schedule']);

export function isOperationalRequestContext(): boolean {
  if (typeof window === 'undefined') return false;
  const search = new URLSearchParams(window.location.search);
  if (search.has('reset_token')) return true;

  const viewParam = (search.get('view') || '').trim().toLowerCase();
  if (OPERATIONAL_VIEWS.has(viewParam)) return true;

  const path = window.location.pathname.toLowerCase();
  if (/^\/(admin|checkin|bookings|schedule)(\/|$)/.test(path)) return true;

  const hash = window.location.hash.toLowerCase();
  if (/^#\/?(admin|checkin|bookings|schedule)(\/|$)/.test(hash)) return true;

  return false;
}

export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || !window.matchMedia) return false;
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

export function isPrologueSkipRequested(searchString?: string): boolean {
  const raw =
    searchString !== undefined
      ? searchString
      : typeof window !== 'undefined'
        ? window.location.search
        : '';
  const search = new URLSearchParams(raw);
  return (search.get('prologue') || '').trim().toLowerCase() === 'skip';
}

export function shouldPlayPrologue(): boolean {
  if (typeof window === 'undefined') return false;
  if (isPrologueSkipRequested()) return false;
  if (prefersReducedMotion()) return false;
  if (isOperationalRequestContext()) return false;

  const search = new URLSearchParams(window.location.search);
  if (search.get('prologue') === '1') return true;

  try {
    return window.sessionStorage.getItem(PROLOGUE_SESSION_KEY) !== '1';
  } catch {
    return true;
  }
}

export function markPrologueSeen(): void {
  if (typeof window === 'undefined') return;
  try {
    window.sessionStorage.setItem(PROLOGUE_SESSION_KEY, '1');
  } catch {
    // Ignore storage restriction errors in private browsing
  }
}

function preloadImageWithTimeout(src: string, timeoutMs = 4000): Promise<boolean> {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (ok: boolean) => {
      if (settled) return;
      settled = true;
      window.clearTimeout(timer);
      resolve(ok);
    };
    const timer = window.setTimeout(() => finish(false), timeoutMs);

    const img = new Image();
    img.decoding = 'async';
    img.onload = () => {
      if (typeof img.decode === 'function') {
        img.decode().then(() => finish(true)).catch(() => finish(true));
      } else {
        finish(true);
      }
    };
    img.onerror = () => finish(false);
    img.src = src;
  });
}

interface UsePrologueReadinessOptions {
  enabled: boolean;
  publicDataLoading: boolean;
  firstEventDiscUrls: string[];
}

export interface PrologueReadinessState {
  targetProgress: number;
  assetsReady: boolean;
  publicDataReady: boolean;
  visualReady: boolean;
  hasAssetFailure: boolean;
  allReady: boolean;
}

/**
 * Tracks strictly public startup readiness for the Archival Prologue:
 *  - 40%: four independent /prologue/*.webp assets decoded (or safely failed)
 *  - 40%: public festival events + schedule API settled (NEVER waits for fetchMe / auth)
 *  - 20%: typography + first visible carousel disc images pre-decoded (bounded timeout)
 */
export function usePrologueReadiness({
  enabled,
  publicDataLoading,
  firstEventDiscUrls,
}: UsePrologueReadinessOptions): PrologueReadinessState {
  const [assetsDoneCount, setAssetsDoneCount] = useState(0);
  const [hasAssetFailure, setHasAssetFailure] = useState(false);
  const [dataReady, setDataReady] = useState(!publicDataLoading);
  const [fontsReady, setFontsReady] = useState(false);
  const [carouselPreloadReady, setCarouselPreloadReady] = useState(false);

  const validDiscUrlsKey = firstEventDiscUrls.filter(Boolean).slice(0, 2).join('|');

  // Reset per-activation so replays start clean and React StrictMode remounts cleanly
  useEffect(() => {
    if (!enabled) {
      setAssetsDoneCount(0);
      setHasAssetFailure(false);
      setFontsReady(false);
      setCarouselPreloadReady(false);
    }
  }, [enabled]);

  // Sync public data settling + 4.5s timeout guard so backend outages never trap visitors at 99%
  useEffect(() => {
    if (!enabled) return;
    if (!publicDataLoading) {
      setDataReady(true);
      return;
    }
    setDataReady(false);
    const fallbackTimer = window.setTimeout(() => {
      setDataReady(true);
    }, 4500);
    return () => window.clearTimeout(fallbackTimer);
  }, [enabled, publicDataLoading]);

  // Preload 4 independent prologue assets
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    setAssetsDoneCount(0);
    setHasAssetFailure(false);
    const urls = Object.values(PROLOGUE_ASSETS);

    urls.forEach((url) => {
      preloadImageWithTimeout(url, 4000).then((ok) => {
        if (cancelled) return;
        if (!ok) setHasAssetFailure(true);
        setAssetsDoneCount((c) => Math.min(urls.length, c + 1));
      });
    });

    return () => {
      cancelled = true;
    };
  }, [enabled]);

  // Wait for webfonts with a crisp 1.8s upper bound
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      if (!cancelled) setFontsReady(true);
    }, 1800);

    if (document.fonts && document.fonts.ready) {
      document.fonts.ready
        .then(() => {
          if (!cancelled) setFontsReady(true);
        })
        .catch(() => {
          if (!cancelled) setFontsReady(true);
        });
    } else {
      setFontsReady(true);
    }

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [enabled]);

  // Pre-decode up to first 2 public event disc images once public events arrive (1.0s max guard).
  // StrictMode-safe: never skip re-run via a pre-set ref if cleanup cancelled the previous attempt.
  useEffect(() => {
    if (!enabled || !dataReady || carouselPreloadReady) return;

    const validUrls = validDiscUrlsKey ? validDiscUrlsKey.split('|') : [];
    if (validUrls.length === 0) {
      setCarouselPreloadReady(true);
      return;
    }

    let cancelled = false;
    const guard = window.setTimeout(() => {
      if (!cancelled) setCarouselPreloadReady(true);
    }, 1000);

    Promise.allSettled(validUrls.map((u) => preloadImageWithTimeout(u, 900))).then(() => {
      if (!cancelled) {
        window.clearTimeout(guard);
        setCarouselPreloadReady(true);
      }
    });

    return () => {
      cancelled = true;
      window.clearTimeout(guard);
    };
  }, [enabled, dataReady, validDiscUrlsKey, carouselPreloadReady]);

  // Hard 6.0s master ceiling guaranteeing readiness settles under all conditions
  useEffect(() => {
    if (!enabled) return;
    const masterTimer = window.setTimeout(() => {
      setAssetsDoneCount(4);
      setDataReady(true);
      setFontsReady(true);
      setCarouselPreloadReady(true);
    }, 6000);
    return () => window.clearTimeout(masterTimer);
  }, [enabled]);

  const assetsPct = Math.round((assetsDoneCount / 4) * 40);
  const dataPct = dataReady ? 40 : 0;
  const visualPct = (fontsReady ? 10 : 0) + (carouselPreloadReady ? 10 : 0);
  const targetProgress = Math.min(100, assetsPct + dataPct + visualPct);

  const assetsReady = assetsDoneCount >= 4;
  const visualReady = fontsReady && carouselPreloadReady;
  const allReady = assetsReady && dataReady && visualReady;

  return {
    targetProgress,
    assetsReady,
    publicDataReady: dataReady,
    visualReady,
    hasAssetFailure,
    allReady,
  };
}
