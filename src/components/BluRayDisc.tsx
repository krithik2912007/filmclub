import React, { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import type { FestivalEvent, TitleFont } from '../types/api';

interface BluRayDiscProps {
  event: FestivalEvent;
  isActive: boolean;
  isFlipped: boolean;
  isHovered: boolean;
  showInkRing?: boolean;
  pointerTilt?: { x: number; y: number };
  dragSpin?: { x: number; y: number };
  sizePx?: number;
  labelSpinDeg?: number;
  scrollChargeProgress?: number;
  baseTilt3D?: { x: number; y: number; z?: number };
  /** Optional local blob URL preview while admin selects a new disc image before saving */
  previewImageUrl?: string | null;
}

const FONT_MAP: Record<TitleFont, string> = {
  condensed: '"Bebas Neue", Impact, sans-serif',
  bodoni: '"Bodoni Moda", Georgia, serif',
  syne: '"Syne", sans-serif',
  serif: '"Instrument Serif", Georgia, serif',
  grotesque: '"Plus Jakarta Sans", sans-serif',
  stencil: '"Bebas Neue", "Syne", sans-serif',
};

const SCRIBBLE_FRAMES: Array<[string, string]> = [
  [
    'M 94,484 C 30,378 30,202 138,98 C 250,-4 440,10 528,124 C 612,234 604,420 494,514 C 394,598 224,590 144,534',
    'M 82,442 C 42,312 68,146 184,66 C 308,-14 488,36 560,164 C 626,288 582,468 450,544 C 358,596 226,578 170,542',
  ],
  [
    'M 88,478 C 24,368 36,194 146,92 C 258,-10 448,16 534,132 C 616,242 598,428 486,520 C 386,602 216,584 138,528',
    'M 88,450 C 38,318 62,152 176,60 C 302,-18 482,30 554,158 C 630,280 588,462 458,550 C 364,600 232,582 164,536',
  ],
  [
    'M 100,490 C 36,384 22,208 132,104 C 244,2 434,4 522,118 C 608,228 608,414 500,508 C 400,594 230,596 150,540',
    'M 78,436 C 46,304 74,140 190,72 C 314,-8 494,42 566,170 C 620,294 576,474 444,538 C 352,590 220,572 176,548',
  ],
  [
    'M 91,481 C 27,374 33,198 142,95 C 254,-7 444,13 531,128 C 614,238 601,424 490,517 C 390,600 220,588 141,531',
    'M 85,446 C 40,315 65,149 180,63 C 305,-16 485,33 557,161 C 628,284 585,465 454,547 C 361,598 229,580 167,539',
  ],
];

const PROGRESS_SCRIBBLE_FRAMES: Array<[string, string]> = [
  [
    'M 18,340 C 12,188 118,24 316,12 C 492,2 622,148 624,335',
    'M 28,325 C 24,180 128,32 322,20 C 484,10 612,154 614,320',
  ],
  [
    'M 16,336 C 18,182 124,28 320,16 C 496,6 618,154 622,338',
    'M 30,330 C 20,176 122,26 316,16 C 488,14 616,148 610,324',
  ],
  [
    'M 20,344 C 10,192 114,20 312,10 C 488,0 624,144 626,332',
    'M 25,322 C 26,184 132,36 324,22 C 480,8 608,158 616,318',
  ],
  [
    'M 17,338 C 14,186 120,25 318,14 C 494,4 620,150 623,336',
    'M 29,327 C 22,179 125,29 319,18 C 486,12 614,151 612,322',
  ],
];

function DiscArtwork({ event, uid }: { event: FestivalEvent; uid: string }) {
  const accent = event.disc_accent || '#E9C68D';
  const bgSecondary = event.disc_bg_secondary || '#C83B28';

  switch (event.disc_motif) {
    case 'nalaiya':
      return (
        <g>
          <rect x="0" y="0" width="600" height="600" fill={`url(#base-grad-${uid})`} />
          <path d="M 0,322 L 600,322 L 600,600 L 0,600 Z" fill="#171D2B" opacity="0.78" />
          <circle cx="300" cy="235" r="185" fill={`url(#beam-${uid})`} opacity="0.76" />
          <path
            d="M 125,130 L 165,130 M 125,130 L 125,170 M 475,130 L 435,130 M 475,130 L 475,170"
            stroke={accent}
            strokeWidth="1.3"
            fill="none"
            opacity="0.45"
          />
          <line x1="0" y1="322" x2="600" y2="322" stroke={bgSecondary} strokeWidth="1.6" opacity="0.75" />
        </g>
      );

    case 'script':
      return (
        <g>
          <rect x="0" y="0" width="600" height="316" fill={`url(#base-grad-${uid})`} />
          <rect x="0" y="316" width="600" height="284" fill={bgSecondary} />
          <g stroke={bgSecondary} strokeWidth="0.6" opacity="0.14">
            {[110, 150, 190, 230, 270].map((y) => (
              <line key={`h-${y}`} x1="40" y1={y} x2="560" y2={y} />
            ))}
            {[140, 200, 260, 340, 400, 460].map((x) => (
              <line key={`v-${x}`} x1={x} y1="70" x2={x} y2="316" />
            ))}
          </g>
          <g opacity="0.92">
            <rect x="0" y="302" width="600" height="16" fill="#171B16" />
            {Array.from({ length: 12 }).map((_, i) => (
              <polygon
                key={i}
                points={`${i * 56 - 20},318 ${i * 56 + 12},302 ${i * 56 + 34},302 ${i * 56 + 2},318`}
                fill={bgSecondary}
              />
            ))}
          </g>
        </g>
      );

    case 'lens':
      return (
        <g>
          <rect x="0" y="0" width="600" height="600" fill={`url(#base-grad-${uid})`} />
          <circle cx="300" cy="240" r="240" fill={`url(#beam-${uid})`} opacity="0.58" />
          <g opacity="0.92">
            <rect x="78" y="138" width="136" height="92" fill="#18323A" stroke={accent} strokeWidth="1" strokeOpacity="0.45" />
            <circle cx="132" cy="182" r="26" fill={bgSecondary} opacity="0.4" />
            <rect x="232" y="138" width="136" height="92" fill="#1F3E47" stroke={accent} strokeWidth="1" strokeOpacity="0.6" />
            <polygon points="248,225 300,158 352,225" fill={accent} opacity="0.28" />
            <rect x="386" y="138" width="136" height="92" fill="#2A4F59" stroke={accent} strokeWidth="1" strokeOpacity="0.45" />
            <rect x="424" y="160" width="60" height="48" fill={accent} opacity="0.35" />
          </g>
          <rect x="20" y="305" width="560" height="2.2" fill={bgSecondary} opacity="0.7" />
        </g>
      );

    case 'maven':
      return (
        <g>
          <rect x="0" y="0" width="600" height="600" fill={`url(#base-grad-${uid})`} />
          <polygon points="300,300 45,50 185,20" fill={bgSecondary} opacity="0.12" />
          <polygon points="300,300 415,20 555,50" fill={bgSecondary} opacity="0.12" />
          <circle cx="300" cy="200" r="118" fill="none" stroke={bgSecondary} strokeWidth="1.2" opacity="0.32" />
          <circle cx="300" cy="200" r="88" fill="none" stroke={bgSecondary} strokeWidth="0.8" strokeDasharray="4 5" opacity="0.48" />
          <line x1="80" y1="318" x2="520" y2="318" stroke={bgSecondary} strokeWidth="1.5" opacity="0.65" />
        </g>
      );

    case 'spoof':
      return (
        <g>
          <rect x="0" y="0" width="600" height="600" fill={`url(#base-grad-${uid})`} />
          <circle cx="360" cy="210" r="240" fill={`url(#beam-${uid})`} opacity="0.52" />
          <g fill={bgSecondary} opacity="0.82">
            <polygon points="235,152 241,168 258,168 244,178 249,194 235,184 221,194 226,178 212,168 229,168" />
            <polygon points="365,152 371,168 388,168 374,178 379,194 365,184 351,194 356,178 342,168 359,168" />
          </g>
          <circle cx="300" cy="300" r="246" fill="none" stroke={bgSecondary} strokeWidth="1" strokeDasharray="8 6" opacity="0.22" />
        </g>
      );

    case 'cinewars':
    default:
      return (
        <g>
          <rect x="0" y="0" width="600" height="600" fill={`url(#base-grad-${uid})`} />
          <polygon points="90,0 590,210 590,410 20,250" fill={`url(#beam-${uid})`} opacity="0.72" />
          <path
            d="M 0,318 Q 190,288 330,312 T 600,298 L 600,600 L 0,600 Z"
            fill={`url(#lower-grad-${uid})`}
            opacity="0.92"
          />
          <circle cx="395" cy="188" r="82" fill="none" stroke={accent} strokeWidth="0.9" opacity="0.28" />
          <line x1="0" y1="312" x2="600" y2="312" stroke={accent} strokeWidth="0.8" opacity="0.38" />
        </g>
      );
  }
}

export const BluRayDisc: React.FC<BluRayDiscProps> = ({
  event,
  isActive,
  isFlipped,
  isHovered,
  showInkRing = false,
  pointerTilt = { x: 0, y: 0 },
  dragSpin = { x: 0, y: 0 },
  sizePx = 440,
  labelSpinDeg = 0,
  scrollChargeProgress = 0,
  baseTilt3D,
  previewImageUrl = null,
}) => {
  const uid = `${event.id || 'draft'}-${event.slug || 'new'}`.replace(/[^a-z0-9]/gi, '');
  const titleFont = FONT_MAP[event.disc_title_font] || FONT_MAP.condensed;
  const [scribbleFrame, setScribbleFrame] = useState(0);

  const resolvedImage = previewImageUrl || event.disc_image_resolved || null;
  const isSpooling = scrollChargeProgress > 0.015;
  const isHaloVisible = (isActive && (isHovered || showInkRing)) && !isSpooling;
  const shouldAnimateInk = isHaloVisible || isSpooling;
  const isDraggingCenter = Math.abs(dragSpin.x) > 0.5 || Math.abs(dragSpin.y) > 0.5;

  useEffect(() => {
    if (!shouldAnimateInk) {
      setScribbleFrame(0);
      return;
    }
    const timer = window.setInterval(() => {
      setScribbleFrame((prev) => (prev + 1) % SCRIBBLE_FRAMES.length);
    }, 100);
    return () => window.clearInterval(timer);
  }, [shouldAnimateInk]);

  const [outerLoop, innerLoop] = SCRIBBLE_FRAMES[scribbleFrame];
  const [progOuter, progInner] = PROGRESS_SCRIBBLE_FRAMES[scribbleFrame];
  const clampedProgress = Math.max(0, Math.min(1, scrollChargeProgress));

  const mainTitle = event.disc_title_main || event.official_name.toUpperCase();
  const rimCredits =
    event.rim_credits ||
    `FILM FEST 2027 · FILM CLUB REC · ${event.official_name.toUpperCase()} · ₹${event.fee_rupees}`;
  const rimFooter = event.rim_footer || 'FILM CLUB REC · JAN 22–23, 2027';

  return (
    <div
      className="relative select-none"
      style={{
        width: sizePx,
        height: sizePx,
        transformStyle: 'preserve-3d',
      }}
    >
      {/* Progressive Hand-Drawn Double Ink Scribble Arc for Bottom Scroll-to-Advance */}
      {isSpooling && (
        <svg
          viewBox="0 0 640 640"
          className="pointer-events-none absolute -inset-[5%] h-[110%] w-[110%] z-30"
          style={
            baseTilt3D
              ? {
                  transform: `translateZ(24px) rotateX(${baseTilt3D.x}deg) rotateY(${baseTilt3D.y}deg) rotateZ(${baseTilt3D.z ?? 0}deg)`,
                }
              : { transform: 'translateZ(24px)' }
          }
        >
          <path
            d={progOuter}
            pathLength={1}
            fill="none"
            stroke="#111111"
            strokeWidth="2.4"
            strokeLinecap="round"
            strokeDasharray="1"
            strokeDashoffset={1 - clampedProgress}
          />
          <path
            d={progInner}
            pathLength={1}
            fill="none"
            stroke="#111111"
            strokeWidth="1.3"
            strokeLinecap="round"
            opacity="0.72"
            strokeDasharray="1"
            strokeDashoffset={1 - Math.max(0, clampedProgress - 0.06)}
          />
        </svg>
      )}

      {/* 3D Tilting, Center-Spinning & Flipping Physical Disc Body */}
      <motion.div
        className="relative h-full w-full"
        style={{ transformStyle: 'preserve-3d' }}
        animate={{
          rotateY:
            (baseTilt3D?.y ?? 0) +
            (isFlipped ? 180 : 0) +
            dragSpin.y +
            (isActive && isHovered && !isDraggingCenter ? pointerTilt.x * 12 : 0),
          rotateX:
            (baseTilt3D?.x ?? 0) +
            dragSpin.x +
            (isActive && isHovered && !isDraggingCenter ? -pointerTilt.y * 10 : 0),
          rotateZ: baseTilt3D?.z ?? 0,
        }}
        transition={
          isDraggingCenter
            ? { duration: 0.02, ease: 'linear' }
            : {
                rotateY: {
                  duration: isFlipped ? 0.75 : 0.24,
                  ease: [0.32, 0.72, 0, 1],
                },
                rotateX: { duration: 0.22, ease: 'easeOut' },
                rotateZ: { duration: 0.22, ease: 'easeOut' },
              }
        }
      >
        {/* Soft Perspective Ambient Drop Shadow Behind Disc */}
        <div
          className="pointer-events-none absolute inset-[2%] rounded-full"
          style={{
            transform: 'translateZ(-18px) translateY(14px)',
            background:
              'radial-gradient(circle, rgba(17,17,17,0.22) 48%, rgba(17,17,17,0.08) 68%, rgba(17,17,17,0) 76%)',
            filter: 'blur(12px)',
          }}
        />
        {/* ================= FRONT PRINTED LABEL SIDE ================= */}
        <div
          className="absolute inset-0 h-full w-full"
          style={{
            backfaceVisibility: 'hidden',
            WebkitBackfaceVisibility: 'hidden',
          }}
        >
          <svg viewBox="0 0 600 600" className="h-full w-full overflow-visible">
            <defs>
              <mask id={`disc-mask-${uid}`}>
                <rect x="0" y="0" width="600" height="600" fill="black" />
                <circle cx="300" cy="300" r="298" fill="white" />
                <circle cx="300" cy="300" r="50" fill="black" />
              </mask>

              <linearGradient id={`base-grad-${uid}`} x1="85%" y1="10%" x2="10%" y2="95%">
                <stop offset="0%" stopColor={event.disc_bg_primary || '#160D0E'} stopOpacity="0.92" />
                <stop offset="52%" stopColor={event.disc_bg_primary || '#160D0E'} />
                <stop offset="100%" stopColor="#070709" />
              </linearGradient>

              <linearGradient id={`lower-grad-${uid}`} x1="85%" y1="15%" x2="10%" y2="95%">
                <stop offset="0%" stopColor={event.disc_bg_secondary || '#C83B28'} />
                <stop offset="65%" stopColor={event.disc_bg_secondary || '#C83B28'} />
                <stop offset="100%" stopColor="#2A120E" />
              </linearGradient>

              <linearGradient id={`photo-scrim-${uid}`} x1="0%" y1="0%" x2="0%" y2="100%">
                <stop offset="0%" stopColor="#000000" stopOpacity="0.45" />
                <stop offset="45%" stopColor="#000000" stopOpacity="0.1" />
                <stop offset="100%" stopColor="#000000" stopOpacity="0.65" />
              </linearGradient>

              <linearGradient id={`rim-grad-${uid}`} x1="0%" y1="0%" x2="100%" y2="100%">
                <stop offset="0%" stopColor="#D6D8DE" stopOpacity="0.88" />
                <stop offset="28%" stopColor="#FFFFFF" stopOpacity="0.98" />
                <stop offset="52%" stopColor="#90949E" stopOpacity="0.72" />
                <stop offset="76%" stopColor="#FFFFFF" stopOpacity="0.98" />
                <stop offset="100%" stopColor="#C4C7CF" stopOpacity="0.85" />
              </linearGradient>

              <linearGradient
                id={`studio-sweep-${uid}`}
                x1={`${68 + pointerTilt.x * 18 + (dragSpin.y * 0.25)}%`}
                y1={`${4 + pointerTilt.y * 16 + (dragSpin.x * 0.25)}%`}
                x2="16%"
                y2="92%"
              >
                <stop offset="0%" stopColor="#FFF9E8" stopOpacity="0.38" />
                <stop offset="22%" stopColor="#FFFFFF" stopOpacity="0.16" />
                <stop offset="46%" stopColor="#FFFFFF" stopOpacity="0.02" />
                <stop offset="68%" stopColor="#000000" stopOpacity="0.08" />
                <stop offset="100%" stopColor="#000000" stopOpacity="0.30" />
              </linearGradient>

              <linearGradient
                id={`softbox-bar-${uid}`}
                x1={`${pointerTilt.x * 18}%`}
                y1={`${pointerTilt.y * 14}%`}
                x2="100%"
                y2="100%"
              >
                <stop offset="0%" stopColor="#499FF5" stopOpacity="0.16" />
                <stop offset="28%" stopColor="#FFFFFF" stopOpacity="0" />
                <stop offset="45%" stopColor="#FFFFFF" stopOpacity="0" />
                <stop offset="50%" stopColor="#FFFFFF" stopOpacity="0.22" />
                <stop offset="55%" stopColor="#FFFFFF" stopOpacity="0" />
                <stop offset="100%" stopColor="#499FF5" stopOpacity="0.10" />
              </linearGradient>

              <radialGradient id={`beam-${uid}`} cx="58%" cy="32%" r="58%">
                <stop offset="0%" stopColor={event.disc_accent || '#E9C68D'} stopOpacity="0.54" />
                <stop offset="58%" stopColor={event.disc_bg_secondary || '#C83B28'} stopOpacity="0.24" />
                <stop offset="100%" stopColor={event.disc_bg_primary || '#160D0E'} stopOpacity="0" />
              </radialGradient>

              <radialGradient id={`hub-frost-${uid}`} cx="38%" cy="32%" r="62%">
                <stop offset="54%" stopColor="#F5F7FA" stopOpacity="0.72" />
                <stop offset="72%" stopColor="#D8DCE4" stopOpacity="0.88" />
                <stop offset="86%" stopColor="#FFFFFF" stopOpacity="0.56" />
                <stop offset="100%" stopColor="#B8BDC7" stopOpacity="0.76" />
              </radialGradient>

              <path id={`rim-top-${uid}`} d="M 24,300 A 276,276 0 1,1 576,300" />
              <path id={`rim-bottom-${uid}`} d="M 24,300 A 276,276 0 0,0 576,300" />
            </defs>

            <g mask={`url(#disc-mask-${uid})`}>
              {/* ROTATING PRINT LAYER (uploaded disc image OR bespoke motif) */}
              <g transform={`rotate(${labelSpinDeg} 300 300)`}>
                {resolvedImage ? (
                  <g>
                    <rect x="0" y="0" width="600" height="600" fill={event.disc_bg_primary || '#111111'} />
                    <image
                      href={resolvedImage}
                      x="0"
                      y="0"
                      width="600"
                      height="600"
                      preserveAspectRatio="xMidYMid slice"
                    />
                    <rect x="0" y="0" width="600" height="600" fill={`url(#photo-scrim-${uid})`} />
                  </g>
                ) : (
                  <DiscArtwork event={event} uid={uid} />
                )}

                {[130, 175, 220, 260].map((r) => (
                  <circle
                    key={r}
                    cx="300"
                    cy="300"
                    r={r}
                    fill="none"
                    stroke="#FFFFFF"
                    strokeOpacity="0.045"
                    strokeWidth="0.6"
                    pointerEvents="none"
                  />
                ))}

                <text
                  fill={resolvedImage ? '#F3F2EE' : event.disc_rim_text_color || '#E9C68D'}
                  fontSize="7.4"
                  fontFamily="IBM Plex Mono, monospace"
                  fontWeight="500"
                  letterSpacing="2.4"
                  opacity="0.78"
                >
                  <textPath href={`#rim-top-${uid}`} startOffset="50%" textAnchor="middle">
                    {rimCredits}
                  </textPath>
                </text>

                <text
                  fill={resolvedImage ? '#F3F2EE' : event.disc_rim_text_color || '#E9C68D'}
                  fontSize="6.8"
                  fontFamily="IBM Plex Mono, monospace"
                  letterSpacing="2.4"
                  opacity="0.62"
                >
                  <textPath href={`#rim-bottom-${uid}`} startOffset="50%" textAnchor="middle">
                    {rimFooter}
                  </textPath>
                </text>

                <g>
                  {event.disc_title_top && (
                    <text
                      x="300"
                      y="404"
                      textAnchor="middle"
                      fill={resolvedImage ? '#F3F2EE' : event.disc_title_color || '#F3F2EE'}
                      fontSize="8.5"
                      fontFamily="IBM Plex Mono, monospace"
                      letterSpacing="3.4"
                      opacity="0.78"
                    >
                      {event.disc_title_top}
                    </text>
                  )}

                  <text
                    x="300"
                    y={event.disc_title_sub ? '450' : '462'}
                    textAnchor="middle"
                    fill={resolvedImage ? '#F3F2EE' : event.disc_title_color || '#F3F2EE'}
                    fontFamily={titleFont}
                    fontSize={
                      event.disc_title_font === 'condensed' || event.disc_title_font === 'stencil'
                        ? mainTitle.length > 12
                          ? '44'
                          : '56'
                        : mainTitle.length > 12
                          ? '34'
                          : '42'
                    }
                    fontWeight={event.disc_title_font === 'grotesque' ? '700' : '600'}
                    letterSpacing={event.disc_title_font === 'condensed' ? '2.5' : '-1'}
                  >
                    {mainTitle}
                  </text>

                  {event.disc_title_sub && (
                    <text
                      x="300"
                      y="490"
                      textAnchor="middle"
                      fill={resolvedImage ? '#F3F2EE' : event.disc_title_color || '#F3F2EE'}
                      fontFamily={titleFont}
                      fontSize={
                        event.disc_title_font === 'condensed' || event.disc_title_font === 'stencil'
                          ? '36'
                          : '30'
                      }
                      fontWeight="600"
                      letterSpacing="2.5"
                    >
                      {event.disc_title_sub}
                    </text>
                  )}

                  <text
                    x="300"
                    y="526"
                    textAnchor="middle"
                    fill={resolvedImage ? '#F3F2EE' : event.disc_title_color || '#F3F2EE'}
                    fontFamily="Cormorant Garamond, Georgia, serif"
                    fontSize="13.5"
                    fontWeight="600"
                    letterSpacing="2.4"
                    opacity="0.9"
                  >
                    FILM FEST 2027 · REC
                  </text>
                </g>
              </g>

              {/* FIXED ROOM STUDIO GLARE & BEVELS */}
              <circle cx="300" cy="300" r="293" fill={`url(#studio-sweep-${uid})`} pointerEvents="none" />
              <circle cx="300" cy="300" r="293" fill={`url(#softbox-bar-${uid})`} pointerEvents="none" />

              <circle cx="300" cy="300" r="295.5" fill="none" stroke={`url(#rim-grad-${uid})`} strokeWidth="5.2" />
              <circle cx="300" cy="300" r="292.4" fill="none" stroke="rgba(0,0,0,0.28)" strokeWidth="0.9" />
              <circle cx="300" cy="300" r="297.8" fill="none" stroke="rgba(255,255,255,0.9)" strokeWidth="0.8" />

              <circle cx="300" cy="300" r="82" fill="none" stroke="rgba(245,247,250,0.48)" strokeWidth="20" />
              <circle cx="300" cy="300" r="92" fill="none" stroke="rgba(255,255,255,0.78)" strokeWidth="1.2" />
              <circle cx="300" cy="300" r="84" fill="none" stroke="rgba(17,17,17,0.18)" strokeWidth="0.9" />

              <circle cx="300" cy="300" r="66" fill="none" stroke={`url(#hub-frost-${uid})`} strokeWidth="12" />
              <circle cx="300" cy="300" r="71.5" fill="none" stroke="rgba(255,255,255,0.9)" strokeWidth="0.8" />
              <circle cx="300" cy="300" r="68.5" fill="none" stroke="rgba(17,17,17,0.2)" strokeWidth="0.6" />
              <circle cx="300" cy="300" r="65.5" fill="none" stroke="rgba(255,255,255,0.78)" strokeWidth="0.6" />
              <circle cx="300" cy="300" r="62.5" fill="none" stroke="rgba(17,17,17,0.18)" strokeWidth="0.6" />

              <circle cx="300" cy="300" r="55" fill="none" stroke="rgba(238,240,245,0.78)" strokeWidth="10" />
              <circle cx="300" cy="300" r="50.4" fill="none" stroke="rgba(17,17,17,0.34)" strokeWidth="1.1" />
            </g>
          </svg>
        </div>

        {/* 10fps Stop-Motion 3D Ink Scribble Halo Orbiting Clearly Outside Disc Rim */}
        <motion.svg
          viewBox="0 0 640 640"
          className="pointer-events-none absolute -inset-[11%] h-[122%] w-[122%] z-30 overflow-visible"
          style={{ transform: 'translateZ(28px)' }}
          initial={false}
          animate={{
            opacity: isHaloVisible ? 0.96 : 0,
            scale: isHaloVisible ? 1.015 : 0.97,
          }}
          transition={{
            opacity: { duration: 0.16 },
            scale: { duration: 0.26, ease: [0.32, 0.72, 0, 1] },
          }}
        >
          <path d={outerLoop} fill="none" stroke="#111111" strokeWidth="2.2" strokeLinecap="round" />
          <path d={innerLoop} fill="none" stroke="#111111" strokeWidth="1.45" strokeLinecap="round" opacity="0.88" />
        </motion.svg>

        {/* ================= BACK IRIDESCENT OPTICAL DATA SIDE ================= */}
        <div
          className="absolute inset-0 h-full w-full"
          style={{
            transform: 'rotateY(180deg)',
            backfaceVisibility: 'hidden',
            WebkitBackfaceVisibility: 'hidden',
          }}
        >
          <svg viewBox="0 0 600 600" className="h-full w-full overflow-visible">
            <defs>
              <mask id={`disc-back-mask-${uid}`}>
                <rect x="0" y="0" width="600" height="600" fill="black" />
                <circle cx="300" cy="300" r="298" fill="white" />
                <circle cx="300" cy="300" r="50" fill="black" />
              </mask>
              <linearGradient id={`iridescent-${uid}`} x1="0%" y1="15%" x2="100%" y2="85%">
                <stop offset="0%" stopColor="#1B342E" />
                <stop offset="22%" stopColor="#262B38" />
                <stop offset="48%" stopColor="#1A1E2A" />
                <stop offset="72%" stopColor="#3B252E" />
                <stop offset="100%" stopColor="#212D3C" />
              </linearGradient>
              <radialGradient id={`irid-flare-${uid}`} cx="36%" cy="32%" r="65%">
                <stop offset="0%" stopColor="#5BE6C4" stopOpacity="0.24" />
                <stop offset="45%" stopColor="#7A94FF" stopOpacity="0.14" />
                <stop offset="75%" stopColor="#E488A2" stopOpacity="0.18" />
                <stop offset="100%" stopColor="#1A1E2A" stopOpacity="0" />
              </radialGradient>
            </defs>

            <g mask={`url(#disc-back-mask-${uid})`}>
              <circle cx="300" cy="300" r="298" fill={`url(#iridescent-${uid})`} />
              <circle cx="300" cy="300" r="298" fill={`url(#irid-flare-${uid})`} />

              {[120, 155, 192, 228, 264, 286].map((r) => (
                <circle
                  key={r}
                  cx="300"
                  cy="300"
                  r={r}
                  fill="none"
                  stroke="rgba(255,255,255,0.08)"
                  strokeWidth="0.7"
                />
              ))}

              <text
                x="300"
                y="188"
                textAnchor="middle"
                fill="rgba(255,255,255,0.34)"
                fontSize="8"
                fontFamily="IBM Plex Mono, monospace"
                letterSpacing="2.4"
              >
                BD-ROM · FF27-{event.code || 'EV'} · REC FILM ARCHIVE
              </text>

              <circle cx="300" cy="300" r="295.5" fill="none" stroke={`url(#rim-grad-${uid})`} strokeWidth="5.2" />
              <circle cx="300" cy="300" r="82" fill="none" stroke="rgba(245,247,250,0.36)" strokeWidth="20" />
              <circle cx="300" cy="300" r="66" fill="none" stroke="rgba(223,226,233,0.7)" strokeWidth="12" />
              <circle cx="300" cy="300" r="55" fill="none" stroke="rgba(238,240,245,0.65)" strokeWidth="10" />
              <circle cx="300" cy="300" r="50.4" fill="none" stroke="rgba(255,255,255,0.45)" strokeWidth="1" />
            </g>
          </svg>
        </div>
      </motion.div>
    </div>
  );
};
