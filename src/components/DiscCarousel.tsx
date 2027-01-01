import React, { useEffect, useRef, useState } from 'react';
import { motion } from 'framer-motion';
import type { FestivalEvent } from '../types/api';
import { BluRayDisc } from './BluRayDisc';

interface DiscCarouselProps {
  events: FestivalEvent[];
  activeIndex: number;
  onSelectIndex: (index: number) => void;
  onOpenDossier: () => void;
  isOverlayOpen: boolean;
  isZoomingIntoDossier: boolean;
  onSettleChange?: (isSettling: boolean) => void;
}

const WHEEL_ENVELOPE_TAU = 550;
const WHEEL_NOISE_FLOOR = 0.3;
const WHEEL_EVENT_CAP = 24;
const WHEEL_STEP_THRESHOLD = 6;
const WHEEL_PAUSE_GAP = 130;
const WHEEL_IDLE_RESET = 150;
const WHEEL_SUSTAIN_DELAY = 480;

const DRAG_START_DISTANCE = 5;
const DRAG_SENSITIVITY = 0.95;
const DRAG_VELOCITY_SMOOTHING = 0.32;
const DRAG_MAX_VELOCITY = 0.5;
const FRICTION = 0.89;
const TOUCH_FLICK_VELOCITY = 0.035;
const SNAP_FREQ = 9.5;
const SNAP_DAMPING = 12;

const FLOW_LEAN = 0.055;
const FLOW_LEAN_MAX = 0.3;
const FLOW_BANK = 0.32;
const FLOW_DIP = 0.014;
const FLOW_DIP_MAX = 0.09;

function discGlideEase(t: number): number {
  return 1 - Math.pow(1 - t, 3.2);
}

function getCircularOffset(index: number, continuousPos: number, total: number): number {
  if (total <= 1) return 0;
  if (total === 2) {
    const modPos = ((continuousPos % 2) + 2) % 2;
    let diff = index - modPos;
    if (diff > 1) diff -= 2;
    if (diff < -1) diff += 2;
    return diff;
  }
  const modPos = ((continuousPos % total) + total) % total;
  let diff = index - modPos;
  while (diff > total / 2) diff -= total;
  while (diff < -total / 2) diff += total;
  return diff;
}

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

export const DiscCarousel: React.FC<DiscCarouselProps> = ({
  events,
  activeIndex,
  onSelectIndex,
  onOpenDossier,
  isOverlayOpen,
  isZoomingIntoDossier,
  onSettleChange,
}) => {
  const stageRef = useRef<HTMLDivElement>(null);
  const [viewportSize, setViewportSize] = useState<{ width: number; height: number }>(() => ({
    width: typeof window !== 'undefined' ? window.innerWidth : 1440,
    height: typeof window !== 'undefined' ? window.innerHeight : 900,
  }));
  const viewportWidth = viewportSize.width;
  const viewportHeight = viewportSize.height;
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const [keyboardHalo, setKeyboardHalo] = useState<boolean>(false);
  const keyboardHaloTimerRef = useRef<number | null>(null);
  const [pointerTilt, setPointerTilt] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [pressedIdx, setPressedIdx] = useState<number | null>(null);

  const [simState, setSimState] = useState<{
    pos: number;
    flowRad: number;
    flowDip: number;
    centerSpinX: number;
    centerSpinY: number;
    wipes: Record<number, { push: number; spin: number }>;
  }>({
    pos: activeIndex,
    flowRad: 0,
    flowDip: 0,
    centerSpinX: 0,
    centerSpinY: 0,
    wipes: {},
  });

  const total = events.length;

  const posRef = useRef<number>(activeIndex);
  const targetIndexRef = useRef<number>(activeIndex);
  const tweenRef = useRef<{
    startPos: number;
    endPos: number;
    startTime: number;
    durationMs: number;
  } | null>(null);

  const dragRef = useRef<{
    active: boolean;
    started: boolean;
    mode: 'carousel' | 'spin-center';
    pointerType: string;
    startX: number;
    startY: number;
    lastX: number;
    lastY: number;
    lastTime: number;
    startPos: number;
    velocity: number;
  }>({
    active: false,
    started: false,
    mode: 'carousel',
    pointerType: 'mouse',
    startX: 0,
    startY: 0,
    lastX: 0,
    lastY: 0,
    lastTime: 0,
    startPos: activeIndex,
    velocity: 0,
  });

  const coastVelRef = useRef<number>(0);
  const springVelRef = useRef<number>(0);
  const flowVelRef = useRef<number>(0);
  const prevLoopPosRef = useRef<number>(activeIndex);
  const centerSpinRef = useRef<{ x: number; y: number }>({ x: 0, y: 0 });
  const discWipesRef = useRef<
    Record<number, { push: number; spin: number; lastX: number; lastY: number; lastT: number }>
  >({});
  const settlingRef = useRef<boolean>(false);
  const settleTimerRef = useRef<number | null>(null);

  const wheelEnvRef = useRef<{
    envelope: number;
    accum: number;
    locked: boolean;
    lockTime: number;
    lastEventTime: number;
    idleTimer: number | null;
  }>({
    envelope: 0,
    accum: 0,
    locked: false,
    lockTime: 0,
    lastEventTime: 0,
    idleTimer: null,
  });

  useEffect(() => {
    const onResize = () =>
      setViewportSize({ width: window.innerWidth, height: window.innerHeight });
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  useEffect(() => {
    if (total === 0) return;
    const clampedIdx = Math.max(0, Math.min(total - 1, activeIndex));
    const currentRounded = ((Math.round(posRef.current) % total) + total) % total;
    if (currentRounded !== clampedIdx && !dragRef.current.active) {
      let diff = clampedIdx - (((posRef.current % total) + total) % total);
      if (diff > total / 2) diff -= total;
      if (diff < -total / 2) diff += total;
      const endPos = posRef.current + diff;
      targetIndexRef.current = clampedIdx;
      tweenRef.current = {
        startPos: posRef.current,
        endPos,
        startTime: performance.now(),
        durationMs: 510,
      };
      coastVelRef.current = 0;
      springVelRef.current = 0;
    }
  }, [activeIndex, total]);

  const snapToIndex = (targetIdx: number, durationMs = 510) => {
    if (total === 0) return;
    if (total === 1) {
      targetIndexRef.current = 0;
      posRef.current = 0;
      onSelectIndex(0);
      return;
    }
    const wrapped = ((targetIdx % total) + total) % total;
    let diff = wrapped - (((posRef.current % total) + total) % total);
    if (diff > total / 2) diff -= total;
    if (diff < -total / 2) diff += total;

    targetIndexRef.current = wrapped;
    tweenRef.current = {
      startPos: posRef.current,
      endPos: posRef.current + diff,
      startTime: performance.now(),
      durationMs,
    };
    coastVelRef.current = 0;
    springVelRef.current = 0;
    onSelectIndex(wrapped);
  };

  useEffect(() => {
    if (total === 0) return;
    let rafId = 0;
    let lastTime = performance.now();

    const updateSettleFlag = (moving: boolean) => {
      if (moving) {
        if (settleTimerRef.current) {
          window.clearTimeout(settleTimerRef.current);
          settleTimerRef.current = null;
        }
        if (!settlingRef.current) {
          settlingRef.current = true;
          onSettleChange?.(true);
        }
      } else if (settlingRef.current && !settleTimerRef.current) {
        settleTimerRef.current = window.setTimeout(() => {
          settlingRef.current = false;
          settleTimerRef.current = null;
          onSettleChange?.(false);
        }, 100);
      }
    };

    const tick = (now: number) => {
      const dt = Math.min(0.05, Math.max(0.001, (now - lastTime) / 1000));
      lastTime = now;

      let pos = posRef.current;
      let isMoving = false;

      if (total <= 1) {
        pos = 0;
      } else if (
        dragRef.current.active &&
        dragRef.current.started &&
        dragRef.current.mode === 'carousel'
      ) {
        isMoving = true;
      } else if (tweenRef.current) {
        isMoving = true;
        const elapsed = now - tweenRef.current.startTime;
        const t = Math.min(1, elapsed / tweenRef.current.durationMs);
        pos = lerp(tweenRef.current.startPos, tweenRef.current.endPos, discGlideEase(t));
        if (t >= 1) {
          pos = tweenRef.current.endPos;
          tweenRef.current = null;
        }
      } else if (Math.abs(coastVelRef.current) > 4e-4) {
        isMoving = true;
        const r = Math.min(3, dt * 60);
        pos += coastVelRef.current * r;
        coastVelRef.current *= Math.pow(FRICTION, r);
        if (Math.abs(coastVelRef.current) <= 4e-4) {
          coastVelRef.current = 0;
          const rounded = ((Math.round(pos) % total) + total) % total;
          if (rounded !== targetIndexRef.current) {
            targetIndexRef.current = rounded;
            onSelectIndex(rounded);
          }
        }
      } else {
        const nearest = Math.round(pos);
        const diff = nearest - pos;
        if (Math.abs(diff) > 8e-4 || Math.abs(springVelRef.current) > 0.004) {
          isMoving = Math.abs(diff) > 0.035;
          springVelRef.current += diff * SNAP_FREQ * SNAP_FREQ * dt;
          springVelRef.current *= Math.exp(-SNAP_DAMPING * dt);
          pos += springVelRef.current * dt;
        } else {
          pos = nearest;
          springVelRef.current = 0;
          const wrapped = ((nearest % total) + total) % total;
          if (wrapped !== targetIndexRef.current) {
            targetIndexRef.current = wrapped;
            onSelectIndex(wrapped);
          }
        }
      }

      posRef.current = pos;

      const rawInstVel = Math.max(-40, Math.min(40, (pos - prevLoopPosRef.current) / dt));
      prevLoopPosRef.current = pos;
      const flowRate = Math.abs(rawInstVel) > Math.abs(flowVelRef.current) ? 14 : 6;
      flowVelRef.current += (rawInstVel - flowVelRef.current) * Math.min(1, dt * flowRate);

      const ce = flowVelRef.current;
      const flowRad =
        Math.abs(ce) > 0.005
          ? Math.max(-FLOW_LEAN_MAX, Math.min(FLOW_LEAN_MAX, Math.sign(ce) * Math.sqrt(Math.abs(ce)) * FLOW_LEAN))
          : 0;
      const flowDip = Math.min(FLOW_DIP_MAX, Math.abs(ce) * FLOW_DIP);

      wipeRef_decay: {
        for (const keyStr of Object.keys(discWipesRef.current)) {
          const key = Number(keyStr);
          const entry = discWipesRef.current[key];
          entry.push *= Math.exp(-4.5 * dt);
          entry.spin *= Math.exp(-3.4 * dt);
          if (Math.abs(entry.push) < 0.001 && Math.abs(entry.spin) < 0.001 && (!dragRef.current.active)) {
            entry.push = 0;
            entry.spin = 0;
          }
        }
        break wipeRef_decay;
      }

      const spinningCenter =
        dragRef.current.active && dragRef.current.mode === 'spin-center';
      if (!spinningCenter) {
        const decay = Math.exp(-5.4 * dt);
        centerSpinRef.current.x =
          Math.abs(centerSpinRef.current.x) < 0.08 ? 0 : centerSpinRef.current.x * decay;
        centerSpinRef.current.y =
          Math.abs(centerSpinRef.current.y) < 0.08 ? 0 : centerSpinRef.current.y * decay;
      }

      updateSettleFlag(isMoving);

      const nextWipes: Record<number, { push: number; spin: number }> = {};
      let wipeChanged = false;
      for (const [kStr, w] of Object.entries(discWipesRef.current)) {
        if (Math.abs(w.push) >= 0.001 || Math.abs(w.spin) >= 0.001) {
          nextWipes[Number(kStr)] = { push: w.push, spin: w.spin };
          wipeChanged = true;
        }
      }

      setSimState((prev) => {
        const hadPrevWipes = Object.keys(prev.wipes).length > 0;
        if (
          !wipeChanged &&
          !hadPrevWipes &&
          Math.abs(prev.pos - pos) < 0.0005 &&
          Math.abs(prev.flowRad - flowRad) < 0.0005 &&
          Math.abs(prev.flowDip - flowDip) < 0.0005 &&
          Math.abs(prev.centerSpinX - centerSpinRef.current.x) < 0.05 &&
          Math.abs(prev.centerSpinY - centerSpinRef.current.y) < 0.05
        ) {
          return prev;
        }
        return {
          pos,
          flowRad,
          flowDip,
          centerSpinX: centerSpinRef.current.x,
          centerSpinY: centerSpinRef.current.y,
          wipes: nextWipes,
        };
      });

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => {
      window.cancelAnimationFrame(rafId);
      if (settleTimerRef.current) window.clearTimeout(settleTimerRef.current);
      if (keyboardHaloTimerRef.current) window.clearTimeout(keyboardHaloTimerRef.current);
    };
  }, [onSelectIndex, onSettleChange, total]);

  const pulseKeyboardHalo = () => {
    setKeyboardHalo(true);
    if (keyboardHaloTimerRef.current) window.clearTimeout(keyboardHaloTimerRef.current);
    keyboardHaloTimerRef.current = window.setTimeout(() => {
      setKeyboardHalo(false);
    }, 1250);
  };

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (isOverlayOpen || isZoomingIntoDossier || total === 0) return;
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT')
      ) {
        return;
      }

      if (e.key === 'ArrowRight' && total > 1) {
        e.preventDefault();
        pulseKeyboardHalo();
        snapToIndex(targetIndexRef.current + 1, 460);
      } else if (e.key === 'ArrowLeft' && total > 1) {
        e.preventDefault();
        pulseKeyboardHalo();
        snapToIndex(targetIndexRef.current - 1, 460);
      } else if (e.key === 'Enter') {
        e.preventDefault();
        onOpenDossier();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  });

  useEffect(() => {
    const el = stageRef.current;
    if (!el || total <= 1) return;

    const handleWheel = (e: WheelEvent) => {
      if (isOverlayOpen || isZoomingIntoDossier) return;
      e.preventDefault();

      let dx = e.deltaX;
      let dy = e.deltaY;
      if (e.deltaMode === 1) {
        dx *= 16;
        dy *= 16;
      } else if (e.deltaMode === 2) {
        dx *= window.innerWidth;
        dy *= window.innerHeight;
      }

      const raw = Math.abs(dx) > Math.abs(dy) * 1.25 ? dx : dy;
      const mag = Math.abs(raw);
      if (mag < WHEEL_NOISE_FLOOR) return;

      const now = performance.now();
      const env = wheelEnvRef.current;
      const dtMs = env.lastEventTime ? now - env.lastEventTime : 999;
      env.lastEventTime = now;

      if (env.idleTimer) window.clearTimeout(env.idleTimer);
      env.idleTimer = window.setTimeout(() => {
        env.locked = false;
        env.accum = 0;
        env.envelope = 0;
      }, WHEEL_IDLE_RESET);

      const decayed = env.envelope * Math.exp(-dtMs / WHEEL_ENVELOPE_TAU);
      const stepMag = Math.min(mag, WHEEL_EVENT_CAP);
      env.envelope = Math.max(decayed, stepMag);

      if (env.locked) {
        const elapsed = now - env.lockTime;
        const canRelease =
          dtMs >= WHEEL_PAUSE_GAP ||
          (mag > decayed * 1.2 && elapsed >= 190) ||
          elapsed >= WHEEL_SUSTAIN_DELAY;
        if (!canRelease) return;
        env.locked = false;
        env.accum = 0;
      }

      env.accum += stepMag;
      if (env.accum >= WHEEL_STEP_THRESHOLD) {
        const dir = raw > 0 ? 1 : -1;
        env.locked = true;
        env.lockTime = now;
        env.accum = 0;
        snapToIndex(targetIndexRef.current + dir, 510);
      }
    };

    el.addEventListener('wheel', handleWheel, { passive: false });
    return () => {
      el.removeEventListener('wheel', handleWheel);
      if (wheelEnvRef.current.idleTimer) window.clearTimeout(wheelEnvRef.current.idleTimer);
    };
  });

  const handlePointerDown = (e: React.PointerEvent) => {
    if (isOverlayOpen || isZoomingIntoDossier || total === 0) return;
    const hitActiveDisc =
      e.pointerType === 'mouse' &&
      viewportWidth >= 768 &&
      Boolean((e.target as HTMLElement | null)?.closest('[data-active="true"]'));

    if (!hitActiveDisc && total <= 1) return;

    dragRef.current = {
      active: true,
      started: false,
      mode: hitActiveDisc ? 'spin-center' : 'carousel',
      pointerType: e.pointerType,
      startX: e.clientX,
      startY: e.clientY,
      lastX: e.clientX,
      lastY: e.clientY,
      lastTime: performance.now(),
      startPos: posRef.current,
      velocity: 0,
    };
    if (!hitActiveDisc) {
      tweenRef.current = null;
      coastVelRef.current = 0;
      springVelRef.current = 0;
    }
  };

  const handlePointerMove = (e: React.PointerEvent) => {
    const d = dragRef.current;
    if (!d.active) return;

    const dxTotal = e.clientX - d.startX;
    const dyTotal = e.clientY - d.startY;
    if (!d.started && Math.hypot(dxTotal, dyTotal) >= DRAG_START_DISTANCE) {
      d.started = true;
      setPressedIdx(null);
    }

    if (d.started) {
      const now = performance.now();
      const dtMs = Math.max(4, now - d.lastTime);
      const dxStep = e.clientX - d.lastX;
      const dyStep = e.clientY - d.lastY;

      if (d.mode === 'spin-center') {
        // Rubber-banded direct 3D spin of active center disc (just like A24)
        const nextY = centerSpinRef.current.y + dxStep * 0.55;
        const nextX = centerSpinRef.current.x - dyStep * 0.45;
        centerSpinRef.current.y = Math.max(-185, Math.min(185, nextY));
        centerSpinRef.current.x = Math.max(-75, Math.min(75, nextX));
      } else {
        const stageW = stageRef.current?.clientWidth || window.innerWidth;
        const span = d.pointerType !== 'mouse' ? 2.0 : 6 * DRAG_SENSITIVITY;
        const stepPos = -(dxStep / stageW) * span;

        posRef.current += stepPos;
        const instVel = Math.max(
          -DRAG_MAX_VELOCITY,
          Math.min(DRAG_MAX_VELOCITY, (16.667 / dtMs) * stepPos)
        );
        d.velocity += (instVel - d.velocity) * DRAG_VELOCITY_SMOOTHING;
      }

      d.lastX = e.clientX;
      d.lastY = e.clientY;
      d.lastTime = now;
    }
  };

  const handlePointerUp = () => {
    const d = dragRef.current;
    setPressedIdx(null);
    if (!d.active) return;
    d.active = false;

    if (d.started && d.mode === 'carousel') {
      if (d.pointerType !== 'mouse') {
        let target = Math.round(posRef.current);
        if (d.velocity > TOUCH_FLICK_VELOCITY) target = Math.floor(posRef.current) + 1;
        else if (d.velocity < -TOUCH_FLICK_VELOCITY) target = Math.ceil(posRef.current) - 1;
        snapToIndex(target, 560);
      } else {
        coastVelRef.current = d.velocity;
      }
    }
  };

  const isShortLandscape = viewportHeight <= 560 && viewportWidth > viewportHeight;
  const isMobile = !isShortLandscape && viewportWidth < 768;
  const isTablet = !isShortLandscape && viewportWidth >= 768 && viewportWidth < 1100;

  const discSize = isShortLandscape
    ? Math.min(198, Math.max(148, viewportHeight * 0.48))
    : isMobile
      ? Math.min(268, Math.max(222, viewportWidth * 0.62))
      : isTablet
        ? 370
        : Math.min(525, Math.max(410, viewportWidth * 0.36));

  const flowLeanDeg = (simState.flowRad * 180) / Math.PI;
  const flowDipPx = simState.flowDip * 340;

  return (
    <div
      ref={stageRef}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerUp}
      onPointerCancel={handlePointerUp}
      className="relative flex h-full w-full touch-pan-y select-none items-center justify-center overflow-x-clip overflow-y-visible md:overflow-hidden cursor-grab active:cursor-grabbing"
      style={{ perspective: '1200px' }}
    >
      <div className="relative flex items-center justify-center" style={{ width: discSize, height: discSize }}>
        {events.map((event, idx) => {
          const m = getCircularOffset(idx, simState.pos, total);
          const absM = Math.abs(m);
          const isActive = absM < 0.35;
          const isPressed = pressedIdx === idx;
          const wipe = simState.wipes[idx] || { push: 0, spin: 0 };

          let translateX = 0;
          let translateY = 0;
          let translateZ = 0;
          let scale = 1;
          let rotateX = 24;
          let rotateY = -28;
          let rotateZ = -6;
          let opacity = 1;

          if (isMobile) {
            // Symmetrical inverted-V chevron arch matching A24 touch layout (~50px round peeks on left & right)
            translateX = m * (viewportWidth * 0.48) + wipe.push * 16;
            translateY = absM * 86 - (isActive ? 14 : 0) + flowDipPx * 0.3;
            translateZ = -absM * 48;
            scale = isActive ? 1.0 : Math.max(0.45, 1 - absM * 0.51);
            rotateX = 18 - absM * 4;
            rotateY = -m * 28 + flowLeanDeg * 0.45 + wipe.spin * 16;
            rotateZ = flowLeanDeg * 0.1;
            opacity =
              total <= 2
                ? 1
                : absM > 1.38
                  ? 0
                  : absM > 1.05
                    ? Math.max(0, 1 - (absM - 1.05) / 0.33)
                    : 1;
          } else if (isShortLandscape) {
            // Compact landscape perspective arc: hero center disc + right next peek, keeping left metadata rail completely clear
            const hSpan = Math.max(205, Math.min(255, viewportWidth * 0.27));
            const centerShiftX = Math.min(118, Math.max(76, viewportWidth * 0.13));
            const centerLiftY = -12;

            translateX =
              centerShiftX +
              (m >= 0
                ? m * hSpan * 1.02
                : m * hSpan * 0.96) +
              wipe.push * 16;
            translateY =
              centerLiftY +
              (-m * 18 - m * absM * 6) +
              flowDipPx * 0.25;
            translateZ = m * 55 - absM * 22;

            scale =
              m >= 0
                ? 1 + Math.min(m, 1.2) * 0.06
                : Math.max(0.68, 1 + m * 0.22);

            rotateX = 18 - m * 2.5;
            rotateY = -24 + m * 6 + flowLeanDeg * 0.5 + wipe.spin * 16;
            rotateZ = -4 + m * 2 - flowLeanDeg * FLOW_BANK * 0.5;
            opacity =
              m < -0.58 || m > 1.35
                ? 0
                : m < -0.25
                  ? Math.max(0, (m + 0.58) / 0.33)
                  : m > 1.05
                    ? Math.max(0, 1 - (m - 1.05) / 0.3)
                    : 1;
          } else {
            // Desktop curved 4-disc perspective arc (m = -2 peeking left, +1 projecting larger top-right edge)
            const hSpan = isTablet
              ? Math.max(275, viewportWidth * 0.39)
              : Math.min(540, Math.max(390, viewportWidth * 0.375));
            const yScale = isTablet ? 0.72 : 1;

            translateX =
              (m >= 0
                ? m * hSpan * (1 + Math.min(m, 1.5) * 0.08)
                : m * hSpan * (0.84 - Math.min(absM, 2) * 0.04)) +
              wipe.push * 26;
            translateY =
              (-m * 150 - m * absM * 45 + (1 - Math.cos(m * 0.45)) * 90) * yScale +
              flowDipPx;
            translateZ = m * 85 - absM * 24;

            scale =
              m >= 0
                ? 1 + Math.min(m, 1.35) * 0.24
                : Math.max(0.68, 1 + m * 0.155);

            rotateX = 24 - m * 3.5;
            rotateY = -28 + m * 5 + flowLeanDeg + wipe.spin * 22;
            rotateZ = -6 + m * 2.5 - flowLeanDeg * FLOW_BANK;
            opacity =
              total <= 3
                ? absM > 1.55
                  ? 0
                  : absM > 1.2
                    ? Math.max(0, 1 - (absM - 1.2) / 0.35)
                    : 1
                : m < -2.35 || m > 1.55
                  ? 0
                  : m < -1.95
                    ? Math.max(0, 1 - (-1.95 - m) / 0.4)
                    : m > 1.22
                      ? Math.max(0, 1 - (m - 1.22) / 0.33)
                      : 1;
          }

          if (isPressed && !isZoomingIntoDossier) {
            scale *= 0.945;
            rotateX += 4;
            rotateY -= 2.5;
          }

          if (isZoomingIntoDossier) {
            if (isActive) {
              translateX = 0;
              translateY = -8;
              translateZ = 40;
              scale = 0.06;
              rotateX = 6;
              rotateY = 92;
              rotateZ = 0;
              opacity = 0;
            } else {
              translateZ = -220;
              scale = 0.42;
              opacity = 0;
            }
          }

          const zIndex = isActive
            ? 45
            : m > 0
              ? 36
              : absM <= 1.25
                ? 28
                : 18;

          return (
            <motion.div
              key={event.id}
              data-disc-index={idx}
              data-active={isActive ? 'true' : 'false'}
              aria-label={`${event.official_name} — ${event.category}`}
              role="button"
              tabIndex={isActive ? 0 : -1}
              onMouseEnter={() => setHoveredIdx(idx)}
              onMouseMove={(e) => {
                if (isZoomingIntoDossier) return;
                if (isActive && !dragRef.current.active) {
                  const rect = e.currentTarget.getBoundingClientRect();
                  const nx = ((e.clientX - rect.left) / rect.width) * 2 - 1;
                  const ny = ((e.clientY - rect.top) / rect.height) * 2 - 1;
                  setPointerTilt({
                    x: Math.max(-1, Math.min(1, nx)),
                    y: Math.max(-1, Math.min(1, ny)),
                  });
                }

                // Rapid cursor wipe physics works across ALL visible discs
                const now = performance.now();
                const entry = discWipesRef.current[idx] || {
                  push: 0,
                  spin: 0,
                  lastX: e.clientX,
                  lastY: e.clientY,
                  lastT: 0,
                };
                if (entry.lastT) {
                  const speed = Math.hypot(e.clientX - entry.lastX, e.clientY - entry.lastY);
                  if (speed >= 9) {
                    const dx = e.clientX - entry.lastX;
                    entry.push = Math.max(-0.5, Math.min(0.5, entry.push + dx * 0.012));
                    entry.spin = Math.max(-0.45, Math.min(0.45, entry.spin + dx * 0.01));
                  }
                }
                entry.lastX = e.clientX;
                entry.lastY = e.clientY;
                entry.lastT = now;
                discWipesRef.current[idx] = entry;
              }}
              onMouseLeave={() => {
                setHoveredIdx(null);
                setPressedIdx(null);
                setPointerTilt({ x: 0, y: 0 });
              }}
              onPointerDown={() => {
                if (!isZoomingIntoDossier && absM <= 1.25) setPressedIdx(idx);
              }}
              onClick={(e) => {
                e.stopPropagation();
                if (dragRef.current.started || isZoomingIntoDossier) return;
                if (isActive) {
                  onOpenDossier();
                } else {
                  snapToIndex(idx, Math.min(1050, Math.max(460, 450 + absM * 110)));
                }
              }}
              style={{
                position: 'absolute',
                zIndex,
                opacity,
                transform: `translate3d(${translateX}px, ${translateY}px, ${translateZ}px) scale(${scale}) rotateX(${rotateX}deg) rotateY(${rotateY}deg) rotateZ(${rotateZ}deg)`,
                transition: isZoomingIntoDossier
                  ? 'transform 410ms cubic-bezier(0.32, 0, 0.78, 0.35), opacity 340ms ease'
                  : isPressed
                    ? 'transform 120ms ease-out'
                    : undefined,
                pointerEvents: absM <= 1.35 && !isZoomingIntoDossier ? 'auto' : 'none',
                transformStyle: 'preserve-3d',
                cursor: dragRef.current.active && dragRef.current.started ? 'grabbing' : 'pointer',
              }}
            >
              <BluRayDisc
                event={event}
                isActive={isActive}
                isFlipped={false}
                isHovered={hoveredIdx === idx && !isZoomingIntoDossier}
                showInkRing={isActive && keyboardHalo}
                pointerTilt={isActive && hoveredIdx === idx ? pointerTilt : { x: 0, y: 0 }}
                dragSpin={
                  isActive ? { x: simState.centerSpinX, y: simState.centerSpinY } : { x: 0, y: 0 }
                }
                sizePx={discSize}
              />
            </motion.div>
          );
        })}
      </div>
    </div>
  );
};
