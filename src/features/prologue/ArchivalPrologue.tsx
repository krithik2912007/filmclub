import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowRight } from 'lucide-react';
import {
  PROLOGUE_ASSETS,
  type PrologueReadinessState,
} from './usePrologueReadiness';

interface ArchivalPrologueProps {
  readiness: PrologueReadinessState;
  onRevealStageStart: () => void;
  onComplete: () => void;
}

type PrologueAct = 'act1' | 'act2' | 'act3' | 'act4';

const ACT1_MS = 750; // Measured Renaissance world & figures entrance
const ACT2_MIN_MS = 1650; // Unhurried balanced fingertip approach (~2.40s at 100% contact)
const ACT3_MS = 580; // Warm golden spark & archival paper dissolve (~2.98s)
const ACT4_MS = 560; // Silky 3D disc turn/scale crossfade into DiscCarousel (~3.54s)
const SKIP_FADE_MS = 280;

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

function easeOutCubic(t: number): number {
  return 1 - Math.pow(1 - t, 3);
}

function easeInOutCubic(t: number): number {
  return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
}

/**
 * Four-act Renaissance opening sequence ("Archival Prologue"):
 *  - Uses the 4 independent assets in /public/prologue/*.webp
 *  - Animates balanced reach toward the central FILM FEST 2027 disc without overlapping branding
 *  - Performs a smooth 3D rotation, scale & crossfade into Event #1 at Act 4
 */
export const ArchivalPrologue: React.FC<ArchivalPrologueProps> = ({
  readiness,
  onRevealStageStart,
  onComplete,
}) => {
  const [viewport, setViewport] = useState<{ w: number; h: number }>({
    w: typeof window !== 'undefined' ? window.innerWidth : 1440,
    h: typeof window !== 'undefined' ? window.innerHeight : 900,
  });
  const [displayPct, setDisplayPct] = useState<number>(0);
  const [act, setAct] = useState<PrologueAct>('act1');
  const [showSkip, setShowSkip] = useState<boolean>(false);
  const [isSkipping, setIsSkipping] = useState<boolean>(false);

  // Continuous RAF-smoothed choreography values (decoupled from bursty network progress)
  const [frame, setFrame] = useState<{
    act1Reveal: number; // 0..1 entrance ease
    connectProgress: number; // 0..1 balanced hand approach during Act 2
    transformProgress: number; // 0..1 Act 3 spark & paper dissolve
    premiereProgress: number; // 0..1 Act 4 3D turn & crossfade into carousel Event #1
  }>({
    act1Reveal: 0,
    connectProgress: 0,
    transformProgress: 0,
    premiereProgress: 0,
  });

  const targetPctRef = useRef<number>(readiness.targetProgress);
  const allReadyRef = useRef<boolean>(readiness.allReady);
  const hasFailureRef = useRef<boolean>(readiness.hasAssetFailure);

  useEffect(() => {
    targetPctRef.current = readiness.targetProgress;
    allReadyRef.current = readiness.allReady;
    hasFailureRef.current = readiness.hasAssetFailure;
  }, [readiness]);

  useEffect(() => {
    const onResize = () => setViewport({ w: window.innerWidth, h: window.innerHeight });
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  const revealNotifiedRef = useRef(false);
  const completedRef = useRef(false);
  const skippingRef = useRef(false);
  const skipStartRef = useRef(0);

  const triggerSkip = useCallback(() => {
    if (completedRef.current || skippingRef.current) return;
    skippingRef.current = true;
    skipStartRef.current = performance.now();
    setIsSkipping(true);
    if (!revealNotifiedRef.current) {
      revealNotifiedRef.current = true;
      onRevealStageStart();
    }
  }, [onRevealStageStart]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        triggerSkip();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [triggerSkip]);

  // Graceful fast fallback if essential prologue assets failed to load
  useEffect(() => {
    if (hasFailureRef.current) {
      triggerSkip();
    }
  }, [readiness.hasAssetFailure, triggerSkip]);

  useEffect(() => {
    const startTime = performance.now();
    let act3StartTime: number | null = null;
    let act4StartTime: number | null = null;
    let smoothPct = 0;
    let rafId = 0;

    const skipTimer = window.setTimeout(() => setShowSkip(true), 350);

    const tick = (now: number) => {
      if (completedRef.current) return;

      if (skippingRef.current) {
        const skipT = clamp((now - skipStartRef.current) / SKIP_FADE_MS, 0, 1);
        setFrame((prev) => ({
          ...prev,
          transformProgress: Math.max(prev.transformProgress, skipT),
          premiereProgress: Math.max(prev.premiereProgress, skipT),
        }));
        if (skipT >= 1 && !completedRef.current) {
          completedRef.current = true;
          onComplete();
          return;
        }
        rafId = window.requestAnimationFrame(tick);
        return;
      }

      const elapsed = now - startTime;
      const totalApproachMs = ACT1_MS + ACT2_MIN_MS;
      const act1Reveal = easeOutCubic(clamp(elapsed / ACT1_MS, 0, 1));

      // Smooth timeline-paced readiness: tracks real readiness without racing ahead or lagging
      const readyNow = allReadyRef.current && elapsed >= totalApproachMs;
      const showcasePct = clamp(elapsed / totalApproachMs, 0, 1) * 99;
      const cappedTarget = readyNow
        ? 100
        : Math.min(99, Math.min(targetPctRef.current, showcasePct));
      if (cappedTarget > smoothPct) {
        smoothPct += Math.max(0.45, (cappedTarget - smoothPct) * 0.22);
        if (smoothPct > cappedTarget) smoothPct = cappedTarget;
      }
      if (readyNow && smoothPct > 98.5) {
        smoothPct = 100;
      }

      const roundedPct = Math.min(100, Math.round(smoothPct));
      setDisplayPct((prev) => (prev !== roundedPct ? roundedPct : prev));

      if (elapsed < ACT1_MS) {
        setAct('act1');
        setFrame({
          act1Reveal,
          connectProgress: 0,
          transformProgress: 0,
          premiereProgress: 0,
        });
      } else if (smoothPct < 100 || !readyNow) {
        setAct('act2');
        const act1SharePct = (ACT1_MS / totalApproachMs) * 99;
        const connectRatio = easeInOutCubic(
          clamp((smoothPct - act1SharePct) / (100 - act1SharePct), 0, 1)
        );
        setFrame({
          act1Reveal: 1,
          connectProgress: connectRatio,
          transformProgress: 0,
          premiereProgress: 0,
        });
      } else {
        if (act3StartTime === null) act3StartTime = now;
        const act3Elapsed = now - act3StartTime;

        if (act3Elapsed < ACT3_MS) {
          setAct('act3');
          setFrame({
            act1Reveal: 1,
            connectProgress: 1,
            transformProgress: easeInOutCubic(clamp(act3Elapsed / ACT3_MS, 0, 1)),
            premiereProgress: 0,
          });
        } else {
          if (act4StartTime === null) {
            act4StartTime = now;
            if (!revealNotifiedRef.current) {
              revealNotifiedRef.current = true;
              onRevealStageStart();
            }
          }
          const act4Elapsed = now - act4StartTime;
          const act4T = clamp(act4Elapsed / ACT4_MS, 0, 1);
          setAct('act4');
          setFrame({
            act1Reveal: 1,
            connectProgress: 1,
            transformProgress: 1,
            premiereProgress: easeInOutCubic(act4T),
          });

          if (act4T >= 1 && !completedRef.current) {
            completedRef.current = true;
            onComplete();
            return;
          }
        }
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => {
      window.clearTimeout(skipTimer);
      window.cancelAnimationFrame(rafId);
    };
  }, [onComplete, onRevealStageStart]);

  // ============================================================================
  // Responsive Geometry & Balanced Fingertip Anchor Math
  //  - Male fingertip normalized inside 454x470 WebP:   (0.976, 0.312)
  //  - Female fingertip normalized inside 754x761 WebP: (0.013, 0.353)
  // Both travel identically (~50px inward on desktop) stopping ~10px CLEAR outside rim!
  // ============================================================================
  const vw = viewport.w;
  const vh = viewport.h;
  const isCompact = vw < 768;
  const isLaptop = vw >= 768 && vw < 1400;

  const discCx = vw * 0.5;
  const discCy = isCompact ? vh * 0.47 : isLaptop ? vh * 0.47 : vh * 0.485;
  const prologueDiscSize = isCompact
    ? clamp(vw * 0.44, 152, 184)
    : isLaptop
      ? clamp(vh * 0.28, 194, 218)
      : clamp(vh * 0.28, 224, 254);

  // Target carousel hero disc size matching DiscCarousel.tsx so Act 4 lands at 1:1 scale
  const carouselHeroSize = isCompact
    ? Math.min(268, Math.max(222, vw * 0.62))
    : vw < 1100
      ? 370
      : Math.min(525, Math.max(410, vw * 0.36));

  // Disc transform interpolation across Acts 1-4
  const discProjHalfW = (prologueDiscSize * 0.5) * 0.955; // accounts for rotateY(-18deg) foreshortening
  const startClearance = isCompact ? 34 : isLaptop ? 50 : 60;
  const endClearance = isCompact ? 8 : 10; // ~8-10px strictly outside outer disc rim (zero logo occlusion!)
  const curClearance =
    startClearance + (endClearance - startClearance) * frame.connectProgress;

  // Male box anchored directly from fingertip coords (0.976, 0.312)
  const maleH = isCompact
    ? clamp(vh * 0.28, 195, 245)
    : isLaptop
      ? clamp(vh * 0.51, 340, 410)
      : clamp(vh * 0.54, 410, 495);
  const maleW = maleH * (454 / 470);
  const maleTipStartX = discCx - (discProjHalfW + startClearance);
  const maleTipEndX = discCx - (discProjHalfW + endClearance);
  const maleTipX = maleTipStartX + (maleTipEndX - maleTipStartX) * frame.connectProgress;
  const maleTipBaseY = discCy + prologueDiscSize * (isCompact ? 0.26 : 0.11);
  const maleTipY = maleTipBaseY + 12 * (1 - frame.connectProgress);
  const maleLeft = maleTipX - 0.976 * maleW - (1 - frame.act1Reveal) * 44;
  const maleTop = maleTipY - 0.312 * maleH + (1 - frame.act1Reveal) * 16;

  // Female box anchored symmetrically from fingertip coords (0.013, 0.353)
  const femaleH = isCompact
    ? clamp(vh * 0.28, 200, 250)
    : isLaptop
      ? clamp(vh * 0.53, 355, 425)
      : clamp(vh * 0.55, 425, 510);
  const femaleW = femaleH * (754 / 761);
  const femaleTipStartX = discCx + (discProjHalfW + startClearance);
  const femaleTipEndX = discCx + (discProjHalfW + endClearance);
  const femaleTipX = femaleTipStartX + (femaleTipEndX - femaleTipStartX) * frame.connectProgress;
  const femaleTipBaseY = discCy - prologueDiscSize * (isCompact ? 0.28 : 0.20);
  const femaleTipY = femaleTipBaseY - 12 * (1 - frame.connectProgress);
  const femaleLeft = femaleTipX - 0.013 * femaleW + (1 - frame.act1Reveal) * 44;
  const femaleTop = femaleTipY - 0.353 * femaleH - (1 - frame.act1Reveal) * 16;

  // Background & character fade during Act 3 dissolution into #F3F2EE paper
  const worldFadeOut = clamp(frame.transformProgress * 1.15, 0, 1);
  const worldOpacity = isSkipping ? 0 : frame.act1Reveal * (1 - worldFadeOut);
  const landscapeScale = 1.05 - 0.035 * frame.act1Reveal + 0.025 * worldFadeOut;

  // Restrained golden amber contact flare peaking cleanly at Act 3 midpoint
  const flarePulse =
    act === 'act3'
      ? Math.sin(clamp(frame.transformProgress, 0, 1) * Math.PI)
      : act === 'act2'
        ? clamp((frame.connectProgress - 0.72) / 0.28, 0, 1) * 0.32
        : 0;

  // Act 4 3D turn & scale handoff (no visual artwork distortion)
  const premT = frame.premiereProgress;
  const currentDiscScale =
    1 + ((carouselHeroSize / prologueDiscSize) - 1) * premT;
  const discTargetY = isCompact ? vh * 0.5 : vh * 0.505;
  const currentDiscY = discCy + (discTargetY - discCy) * premT;
  const rotX = (isCompact ? 18 : 16) + (isCompact ? 0 : 8) * premT;
  const rotY = (isCompact ? 0 : -18) + (isCompact ? 78 : 88) * premT;
  const rotZ = isCompact ? 0 : -6;
  const discOpacity = isSkipping
    ? 0
    : premT > 0.35
      ? clamp(1 - (premT - 0.35) / 0.58, 0, 1)
      : clamp(frame.act1Reveal * 1.2, 0, 1);

  const hudOpacity = isSkipping
    ? 0
    : clamp(frame.act1Reveal * (1 - clamp(frame.transformProgress * 2.2, 0, 1)), 0, 1);

  // Dynamic specular reflection sweep offset across Act 2 -> Act 3
  const glintShift = -25 + frame.connectProgress * 65 + flarePulse * 20;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="FILM FEST 2027 Opening Sequence"
      data-prologue-act={act}
      className="fixed inset-0 z-50 overflow-hidden select-none"
      style={{
        backgroundColor:
          worldFadeOut > 0.02
            ? `rgba(243, 242, 238, ${clamp(worldFadeOut, 0, 1)})`
            : '#241C15',
        transition: isSkipping ? `background-color ${SKIP_FADE_MS}ms ease` : undefined,
        pointerEvents: act === 'act4' && premT > 0.5 ? 'none' : 'auto',
      }}
    >
      {/* Underlying warm umber fill before landscape decodes */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0"
        style={{
          background:
            'radial-gradient(circle at 52% 42%, #59442A 0%, #241C15 72%, #130E0A 100%)',
          opacity: clamp(1 - worldFadeOut * 1.25, 0, 1),
        }}
      />

      {/* 1. Independent Renaissance Landscape Backdrop */}
      <img
        src={PROLOGUE_ASSETS.landscape}
        alt=""
        draggable={false}
        className="pointer-events-none absolute inset-0 h-full w-full object-cover"
        style={{
          objectPosition: isCompact ? '54% 42%' : '50% 48%',
          opacity: worldOpacity,
          transform: `scale(${landscapeScale}) translate3d(0, 0, 0)`,
          willChange: 'transform, opacity',
        }}
      />

      {/* Atmospheric sunlit valley vignette */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0"
        style={{
          opacity: worldOpacity,
          background:
            'radial-gradient(circle at 50% 48%, rgba(255,244,214,0.06) 0%, rgba(18,13,9,0.22) 66%, rgba(12,9,6,0.48) 100%)',
        }}
      />

      {/* Restrained Golden Contact Flare Behind Disc at Act 3 */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute rounded-full"
        style={{
          width: prologueDiscSize * 2.1,
          height: prologueDiscSize * 2.1,
          left: discCx - prologueDiscSize * 1.05,
          top: discCy - prologueDiscSize * 1.05,
          opacity: isSkipping ? 0 : flarePulse * 0.85,
          transform: `scale(${0.86 + flarePulse * 0.28})`,
          background:
            'radial-gradient(circle, rgba(255,232,175,0.85) 0%, rgba(233,198,141,0.34) 38%, rgba(233,198,141,0) 72%)',
        }}
      />

      {/* 2. Independent Male Character (Lower-Left Reach) */}
      <img
        src={PROLOGUE_ASSETS.male}
        alt="Classical figure reaching from left"
        draggable={false}
        className="pointer-events-none absolute max-w-none"
        style={{
          width: maleW,
          height: maleH,
          left: maleLeft,
          top: maleTop,
          opacity: worldOpacity,
          transform: `translate3d(${-worldFadeOut * 16}px, ${worldFadeOut * 8}px, 0) scale(${1 + worldFadeOut * 0.02})`,
          filter: 'drop-shadow(0 18px 26px rgba(15,10,6,0.35))',
          willChange: 'transform, opacity, left, top',
        }}
      />

      {/* 3. Independent Female Character (Upper-Right Reach) */}
      <img
        src={PROLOGUE_ASSETS.female}
        alt="Classical figure descending from right"
        draggable={false}
        className="pointer-events-none absolute max-w-none"
        style={{
          width: femaleW,
          height: femaleH,
          left: femaleLeft,
          top: femaleTop,
          opacity: worldOpacity,
          transform: `translate3d(${worldFadeOut * 16}px, ${-worldFadeOut * 8}px, 0) scale(${1 + worldFadeOut * 0.02})`,
          filter: 'drop-shadow(0 20px 28px rgba(15,10,6,0.32))',
          willChange: 'transform, opacity, left, top',
        }}
      />

      {/* 4. Independent Central Signature Disc (3D Turn & Crossfade Bridge at Act 4) */}
      <div
        className="pointer-events-none absolute"
        style={{
          width: prologueDiscSize,
          height: prologueDiscSize,
          left: discCx - prologueDiscSize / 2,
          top: currentDiscY - prologueDiscSize / 2,
          perspective: '1200px',
          opacity: discOpacity,
          transition: isSkipping ? `opacity ${SKIP_FADE_MS}ms ease` : undefined,
        }}
      >
        <div
          className="relative h-full w-full"
          style={{
            transformStyle: 'preserve-3d',
            transform: `scale(${currentDiscScale}) rotateX(${rotX}deg) rotateY(${rotY}deg) rotateZ(${rotZ}deg)`,
            willChange: 'transform, opacity',
          }}
        >
          <img
            src={PROLOGUE_ASSETS.disc}
            alt="FILM FEST 2027 Rajalakshmi Engineering College Film Club Disc"
            draggable={false}
            className="h-full w-full object-contain"
            style={{
              filter: `drop-shadow(0 ${14 + premT * 10}px ${28 + premT * 12}px rgba(17,12,8,${0.36 - premT * 0.14}))`,
            }}
          />

          {/* Subtle golden specular rim & glare sweep integrating vector disc with Renaissance lighting */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 rounded-full"
            style={{
              opacity: clamp(0.75 - premT * 0.75, 0, 1),
              WebkitMaskImage:
                'radial-gradient(circle, transparent 13.5%, black 14%, black 99%, transparent 100%)',
              maskImage:
                'radial-gradient(circle, transparent 13.5%, black 14%, black 99%, transparent 100%)',
              background: `linear-gradient(128deg, rgba(255,249,232,0) ${Math.max(0, glintShift)}%, rgba(255,248,220,0.34) ${Math.min(100, glintShift + 16)}%, rgba(255,249,232,0) ${Math.min(100, glintShift + 34)}%)`,
              boxShadow: `inset 0 0 0 1.5px rgba(255, 240, 200, ${0.42 + flarePulse * 0.35})`,
            }}
          />
        </div>
      </div>

      {/* Archival Bottom HUD: Caption + Meaningful 0..100% Progress + Accessible Skip */}
      <div
        className="absolute inset-x-0 bottom-6 sm:bottom-8 z-20 flex flex-col items-center gap-2.5 px-4"
        style={{
          opacity: hudOpacity,
          paddingBottom: 'env(safe-area-inset-bottom, 0px)',
        }}
      >
        <div className="flex items-center gap-3 rounded-full border border-[#F3F2EE]/25 bg-[#111111]/65 px-4 py-1.5 backdrop-blur-sm text-[#F3F2EE]">
          <span className="font-mono text-[10.5px] tracking-[0.14em] uppercase opacity-80">
            PROLOGUE · FILM FEST ’27
          </span>
          <span className="h-3 w-[1px] bg-[#F3F2EE]/25" aria-hidden="true" />
          <span
            aria-live="polite"
            className="font-mono text-[11.5px] font-medium tabular-nums min-w-[36px] text-center text-[#E9C68D]"
          >
            {String(displayPct).padStart(2, '0')}%
          </span>
          {showSkip && (
            <>
              <span className="h-3 w-[1px] bg-[#F3F2EE]/25" aria-hidden="true" />
              <button
                type="button"
                onClick={triggerSkip}
                className="inline-flex items-center gap-1 font-mono text-[10.5px] uppercase tracking-[0.1em] text-[#F3F2EE]/85 hover:text-white cursor-pointer"
              >
                <span>Skip</span>
                <ArrowRight className="h-3 w-3" />
              </button>
            </>
          )}
        </div>

        {/* Hairline loading bar */}
        <div className="h-[1px] w-[180px] bg-[#F3F2EE]/20 overflow-hidden">
          <div
            className="h-full bg-[#E9C68D]"
            style={{
              width: `${displayPct}%`,
              transition: 'width 120ms linear',
            }}
          />
        </div>
      </div>

      {/* Accessibility note for clearance debugging / screen readers */}
      <span className="sr-only">
        Opening credits sequence loading public festival showcase. Current clearance {Math.round(curClearance)}px.
      </span>
    </div>
  );
};
