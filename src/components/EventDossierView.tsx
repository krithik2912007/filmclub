import React, { useEffect, useRef, useState } from 'react';
import { motion } from 'framer-motion';
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Clock,
  CreditCard,
  Edit3,
  Film,
  Lock,
  Plus,
  RefreshCw,
  RotateCw,
  Trash2,
} from 'lucide-react';
import type { AuthUser, BookingMemberInput, BookingRecord, FestivalEvent } from '../types/api';
import {
  createBooking,
  fetchMyBookings,
  fetchPublicEventDetail,
  resumeBooking,
  syncBookingPayment,
  updateBooking,
} from '../lib/api-client';
import { payForBooking } from '../lib/razorpay';
import {
  deriveBookingRecoveryState,
  formatMmSs,
  getLiveRemainingSeconds,
} from '../features/bookings/bookingRecovery';
import { BluRayDisc } from './BluRayDisc';
import { ConfirmDialog } from './ConfirmDialog';
import { ResponsiveBackdropPicture } from './ResponsiveBackdropPicture';
import { RichTextContent } from './RichTextContent';
import { bookingToTicketPayload, TicketStub } from './TicketStub';

const YEAR_OPTIONS = ['I Year', 'II Year', 'III Year', 'IV Year'] as const;

function isValidEmail(email: string): boolean {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim());
}

function normalizePhoneDigits(phone: string): string {
  const digits = phone.replace(/\D/g, '');
  if (digits.length > 10 && digits.startsWith('91')) return digits.slice(-10);
  return digits;
}

function isValidSubmissionUrl(urlStr: string): boolean {
  try {
    const parsed = new URL(urlStr.trim());
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return false;
    const host = parsed.hostname.toLowerCase();
    return [
      'youtube.com',
      'www.youtube.com',
      'm.youtube.com',
      'youtu.be',
      'drive.google.com',
      'docs.google.com',
    ].includes(host);
  } catch {
    return false;
  }
}

interface EventDossierViewProps {
  event: FestivalEvent;
  nextEvent: FestivalEvent | null;
  currentUser: AuthUser | null;
  onOpenAuth: () => void;
  onOpenMyBookings: () => void;
  onBackToStage: () => void;
  onJumpNextEvent: () => void;
  onOpenAdmin?: () => void;
}

interface CursorDrop {
  x: number;
  strength: number;
  bornAt: number;
}

const PUSH_WHEEL = 620;
const PUSH_TOUCH = 380;
const PUSH_SETTLE_MS = 350;
const PUSH_HOLD_MS = 180;
const PUSH_DRAIN_PER_SEC = 0.9;
const PUSH_GROW = 1.04;

export const EventDossierView: React.FC<EventDossierViewProps> = ({
  event,
  nextEvent,
  currentUser,
  onOpenAuth,
  onOpenMyBookings,
  onBackToStage,
  onJumpNextEvent,
}) => {
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const rulesSectionRef = useRef<HTMLElement>(null);
  const registerSectionRef = useRef<HTMLElement>(null);

  const [tornPathD, setTornPathD] = useState<string>('M 0,46 L 1440,46 L 1440,0 L 0,0 Z');
  const [spotX, setSpotX] = useState(0.5);
  const [nextHovered, setNextHovered] = useState(false);
  const hasInlineDossier =
    event.description !== undefined ||
    event.content_sections !== undefined ||
    event.rules !== undefined;
  const [detailEvent, setDetailEvent] = useState<FestivalEvent>(event);
  const [detailLoading, setDetailLoading] = useState<boolean>(!hasInlineDossier);
  const [detailError, setDetailError] = useState<string>('');
  const [detailRetryTick, setDetailRetryTick] = useState<number>(0);

  useEffect(() => {
    const inlineAvailable =
      event.description !== undefined ||
      event.content_sections !== undefined ||
      event.rules !== undefined;
    setDetailEvent(event);
    if (inlineAvailable) {
      setDetailLoading(false);
      setDetailError('');
      return;
    }

    let cancelled = false;
    setDetailLoading(true);
    setDetailError('');
    fetchPublicEventDetail(event.slug)
      .then((full) => {
        if (!cancelled) {
          setDetailEvent(full);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setDetailError(
            err instanceof Error
              ? err.message
              : 'Unable to load full event dossier details.'
          );
        }
      })
      .finally(() => {
        if (!cancelled) {
          setDetailLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [event, detailRetryTick]);

  const dossierEvent = detailEvent.slug === event.slug ? detailEvent : event;

  const [spoolRender, setSpoolRender] = useState<{
    charge: number;
    spinDeg: number;
    liftPx: number;
    scale: number;
    leanDeg: number;
  }>({ charge: 0, spinDeg: -14, liftPx: 0, scale: 1, leanDeg: 0 });
  const [isCollapsingNext, setIsCollapsingNext] = useState(false);

  // Booking form state
  const [teamName, setTeamName] = useState('');
  const [submissionLink, setSubmissionLink] = useState('');
  const [leaderCollege, setLeaderCollege] = useState('');
  const [leaderDept, setLeaderDept] = useState('');
  const [leaderYear, setLeaderYear] = useState('');
  const [leaderPhone, setLeaderPhone] = useState(currentUser?.phone || '');
  const [coMembers, setCoMembers] = useState<BookingMemberInput[]>([]);
  const [submittingBooking, setSubmittingBooking] = useState(false);
  const [payingBooking, setPayingBooking] = useState(false);
  const [bookingError, setBookingError] = useState('');
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [showBookingSummary, setShowBookingSummary] = useState(false);
  const [memberToRemoveIdx, setMemberToRemoveIdx] = useState<number | null>(null);
  const [paymentError, setPaymentError] = useState('');
  const [syncNotice, setSyncNotice] = useState('');
  const [createdBooking, setCreatedBooking] = useState<BookingRecord | null>(null);
  const [bookingFetchedAtMs, setBookingFetchedAtMs] = useState<number>(() => Date.now());
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [resumingBooking, setResumingBooking] = useState(false);
  const [syncingBooking, setSyncingBooking] = useState(false);
  const [isEditingCreatedBooking, setIsEditingCreatedBooking] = useState(false);

  const targetScrollRef = useRef(0);
  const smoothScrollActiveRef = useRef(false);
  const scrollVelRef = useRef(0);
  const dropsRef = useRef<CursorDrop[]>([]);
  const lastDropAtRef = useRef(0);

  const targetChargeRef = useRef(0);
  const smoothChargeRef = useRef(0);
  const spinDegRef = useRef(-14);
  const lastPushAtRef = useRef(0);
  const settledAtBottomRef = useRef(false);
  const arrivedBottomAtRef = useRef(0);
  const lastWheelAtRef = useRef(0);
  const triggeredRef = useRef(false);
  const touchStartYRef = useRef<number | null>(null);

  useEffect(() => {
    setLeaderPhone(currentUser?.phone || '');
  }, [currentUser?.phone]);

  useEffect(() => {
    targetChargeRef.current = 0;
    smoothChargeRef.current = 0;
    spinDegRef.current = -14;
    settledAtBottomRef.current = false;
    arrivedBottomAtRef.current = 0;
    triggeredRef.current = false;
    targetScrollRef.current = 0;
    smoothScrollActiveRef.current = false;
    setSpoolRender({ charge: 0, spinDeg: -14, liftPx: 0, scale: 1, leanDeg: 0 });
    setIsCollapsingNext(false);
    setCreatedBooking(null);
    setIsEditingCreatedBooking(false);
    setResumingBooking(false);
    setSyncingBooking(false);
    setBookingError('');
    setFieldErrors({});
    setShowBookingSummary(false);
    setMemberToRemoveIdx(null);
    setPaymentError('');
    setSyncNotice('');
    setSubmissionLink('');
    setTeamName('');
    setLeaderYear('');
    if (currentUser) {
      fetchMyBookings()
        .then((list) => {
          const existing = list.find(
            (b) =>
              b.event.slug === event.slug &&
              (b.status === 'CONFIRMED' ||
                b.status === 'PENDING_PAYMENT' ||
                b.status === 'PAYMENT_UNCERTAIN' ||
                b.status === 'MANUAL_REVIEW_REQUIRED' ||
                b.status === 'PAYMENT_FAILED' ||
                b.status === 'EXPIRED')
          );
          if (existing) {
            setCreatedBooking(existing);
            const ts = Date.now();
            setBookingFetchedAtMs(ts);
            setNowMs(ts);
          }
        })
        .catch(() => {
          // Non-fatal pre-check fallback
        });
    }
    if (event.registration_mode === 'INDIVIDUAL') {
      setCoMembers([]);
    } else {
      const initialExtra = Math.max(0, (event.min_team_size ?? 1) - 1);
      setCoMembers(
        Array.from({ length: initialExtra }, () => ({
          full_name: '',
          email: '',
          phone: '',
          college: '',
          department: '',
          year_of_study: '',
          role_in_team: '',
        }))
      );
    }
    scrollContainerRef.current?.scrollTo({ top: 0 });
  }, [event.slug, event.registration_mode, event.min_team_size, currentUser?.id]);

  useEffect(() => {
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onBackToStage();
    };
    window.addEventListener('keydown', onEsc);
    return () => window.removeEventListener('keydown', onEsc);
  }, [onBackToStage]);

  useEffect(() => {
    const el = scrollContainerRef.current;
    if (!el) return;

    const triggerAdvance = () => {
      if (!nextEvent || triggeredRef.current) return;
      triggeredRef.current = true;
      setIsCollapsingNext(true);
      window.setTimeout(() => {
        onJumpNextEvent();
      }, 280);
    };

    let rafId = 0;
    let lastTime = performance.now();
    let prevScrollTop = el.scrollTop;

    const tick = (now: number) => {
      const dt = Math.min(0.05, Math.max(0.001, (now - lastTime) / 1000));
      lastTime = now;

      if (smoothScrollActiveRef.current) {
        const diff = targetScrollRef.current - el.scrollTop;
        if (Math.abs(diff) < 0.6) {
          el.scrollTop = targetScrollRef.current;
          smoothScrollActiveRef.current = false;
        } else {
          el.scrollTop += diff * Math.min(1, dt * 10);
        }
      }

      const instScrollVel = (el.scrollTop - prevScrollTop) / dt;
      prevScrollTop = el.scrollTop;
      scrollVelRef.current += (instScrollVel - scrollVelRef.current) * Math.min(1, dt * 8);

      const tSec = now * 0.001;
      const surge = Math.min(18, Math.abs(scrollVelRef.current) * 0.008);
      dropsRef.current = dropsRef.current.filter((d) => now - d.bornAt < 850);

      const pts: string[] = [];
      const steps = 48;
      for (let i = 0; i <= steps; i++) {
        const u = i / steps;
        const x = (u * 1440).toFixed(1);
        const warp = Math.sin(u * 11 + tSec * 0.45) * 0.45;
        const n1 = Math.sin((u + warp * 0.12) * 18 + tSec * 0.65) * 14;
        const n2 = Math.cos(u * 37 - tSec * 0.9) * (6 + surge * 0.4);
        const n3 = Math.sin(u * 71 + tSec * 1.4) * 3.2;

        let wake = 0;
        for (const drop of dropsRef.current) {
          const age = (now - drop.bornAt) / 850;
          const dist = Math.abs(u - drop.x);
          if (dist < 0.16) {
            const env = (1 - age) * Math.exp(-dist * 24);
            wake += Math.sin(dist * 75 - age * 14) * 19 * drop.strength * env;
          }
        }

        const y = Math.max(4, Math.min(68, 34 + n1 + n2 + n3 + wake)).toFixed(1);
        pts.push(`${x},${y}`);
      }
      setTornPathD(`M 0,0 L 1440,0 L ${pts.reverse().join(' L ')} Z`);

      if (nextEvent) {
        const maxScroll = Math.max(0, el.scrollHeight - el.clientHeight);
        const atBottom = maxScroll > 0 && el.scrollTop >= maxScroll - 4;
        const distFromBottom = Math.max(0, maxScroll - el.scrollTop);
        const arrivalProgress = Math.max(0, Math.min(1, 1 - distFromBottom / 420));
        const arrivalSpin = -18 + arrivalProgress * 18;

        if (!atBottom) {
          settledAtBottomRef.current = false;
          arrivedBottomAtRef.current = 0;
          targetChargeRef.current = 0;
        } else {
          if (arrivedBottomAtRef.current === 0) arrivedBottomAtRef.current = now;
          const wheelIdleMs = now - lastWheelAtRef.current;
          if (
            !settledAtBottomRef.current &&
            (wheelIdleMs > 140 || now - arrivedBottomAtRef.current > PUSH_SETTLE_MS)
          ) {
            settledAtBottomRef.current = true;
          }
        }

        if (
          !triggeredRef.current &&
          now - lastPushAtRef.current > PUSH_HOLD_MS &&
          targetChargeRef.current > 0
        ) {
          targetChargeRef.current = Math.max(0, targetChargeRef.current - dt * PUSH_DRAIN_PER_SEC);
        }

        const prevCharge = smoothChargeRef.current;
        const nextCharge =
          prevCharge + (targetChargeRef.current - prevCharge) * Math.min(1, dt * 11);
        smoothChargeRef.current =
          Math.abs(nextCharge) < 0.002 && targetChargeRef.current === 0 ? 0 : nextCharge;

        const targetSpin = -14 + arrivalSpin + smoothChargeRef.current * 185;
        const prevSpin = spinDegRef.current;
        spinDegRef.current = prevSpin + (targetSpin - prevSpin) * Math.min(1, dt * 12);

        const spinVel = (spinDegRef.current - prevSpin) / Math.max(dt, 0.008);
        const leanDeg = Math.max(-8, Math.min(8, spinVel * 0.036));
        const liftPx = smoothChargeRef.current * 28;
        const scale = 1 + smoothChargeRef.current * (PUSH_GROW - 1);

        setSpoolRender({
          charge: smoothChargeRef.current,
          spinDeg: spinDegRef.current,
          liftPx,
          scale,
          leanDeg,
        });

        if (!triggeredRef.current && smoothChargeRef.current >= 0.96 && targetChargeRef.current >= 0.99) {
          triggerAdvance();
        }
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);

    const handleWheel = (e: WheelEvent) => {
      if (triggeredRef.current) return;
      const now = performance.now();
      const maxScroll = Math.max(0, el.scrollHeight - el.clientHeight);
      const atBottom = maxScroll > 0 && el.scrollTop >= maxScroll - 4;

      if (!atBottom || !nextEvent) {
        lastWheelAtRef.current = now;
        e.preventDefault();
        if (!smoothScrollActiveRef.current) {
          targetScrollRef.current = el.scrollTop;
        }
        let dy = e.deltaY;
        if (e.deltaMode === 1) dy *= 16;
        else if (e.deltaMode === 2) dy *= el.clientHeight;
        targetScrollRef.current = Math.max(0, Math.min(maxScroll, targetScrollRef.current + dy * 1.15));
        smoothScrollActiveRef.current = true;
        return;
      }

      if (!settledAtBottomRef.current) {
        lastWheelAtRef.current = now;
        if (e.deltaY > 0) e.preventDefault();
        return;
      }

      lastWheelAtRef.current = now;

      if (e.deltaY > 0) {
        e.preventDefault();
        lastPushAtRef.current = now;
        const clampedDelta = Math.min(e.deltaY, 42);
        targetChargeRef.current = Math.min(1, targetChargeRef.current + clampedDelta / PUSH_WHEEL);
      } else if (e.deltaY < 0) {
        if (targetChargeRef.current > 0) {
          e.preventDefault();
          const clampedUp = Math.min(Math.abs(e.deltaY), 55);
          targetChargeRef.current = Math.max(0, targetChargeRef.current - clampedUp / 380);
        } else {
          e.preventDefault();
          targetScrollRef.current = Math.max(0, el.scrollTop + e.deltaY * 1.15);
          smoothScrollActiveRef.current = true;
        }
      }
    };

    const handleTouchStart = (e: TouchEvent) => {
      touchStartYRef.current = e.touches[0]?.clientY ?? null;
      smoothScrollActiveRef.current = false;
    };

    const handleTouchMove = (e: TouchEvent) => {
      if (!nextEvent || triggeredRef.current || touchStartYRef.current === null) return;
      const now = performance.now();
      const maxScroll = Math.max(0, el.scrollHeight - el.clientHeight);
      const atBottom = maxScroll > 0 && el.scrollTop >= maxScroll - 4;
      const curY = e.touches[0]?.clientY ?? touchStartYRef.current;
      const dy = touchStartYRef.current - curY;
      touchStartYRef.current = curY;

      if (atBottom && settledAtBottomRef.current && dy > 0) {
        lastWheelAtRef.current = now;
        lastPushAtRef.current = now;
        const clampedDy = Math.min(dy, 28);
        targetChargeRef.current = Math.min(1, targetChargeRef.current + clampedDy / PUSH_TOUCH);
      }
    };

    el.addEventListener('wheel', handleWheel, { passive: false });
    el.addEventListener('touchstart', handleTouchStart, { passive: true });
    el.addEventListener('touchmove', handleTouchMove, { passive: true });

    return () => {
      window.cancelAnimationFrame(rafId);
      el.removeEventListener('wheel', handleWheel);
      el.removeEventListener('touchstart', handleTouchStart);
      el.removeEventListener('touchmove', handleTouchMove);
    };
  }, [nextEvent, onJumpNextEvent]);

  const smoothScrollToSection = (target: HTMLElement | null) => {
    const el = scrollContainerRef.current;
    if (!el || !target) return;
    const offset = target.offsetTop - 56;
    targetScrollRef.current = Math.max(0, Math.min(el.scrollHeight - el.clientHeight, offset));
    smoothScrollActiveRef.current = true;
  };

  const totalParticipants =
    event.registration_mode === 'INDIVIDUAL' ? 1 : 1 + coMembers.length;

  const validateBookingForm = (): boolean => {
    const errs: Record<string, string> = {};
    if (event.registration_mode === 'TEAM' && teamName.trim().length < 2) {
      errs.team_name = 'Enter a team name (at least 2 characters).';
    }
    const leaderPhoneDigits = normalizePhoneDigits(leaderPhone);
    if (leaderPhoneDigits.length < 10 || leaderPhoneDigits.length > 15) {
      errs.leader_phone = 'Enter a valid 10–15 digit phone number.';
    }
    if (leaderCollege.trim().length < 2) {
      errs.leader_college = 'Enter your college or institution name.';
    }
    if (!YEAR_OPTIONS.includes(leaderYear as (typeof YEAR_OPTIONS)[number])) {
      errs.leader_year = 'Select Year of Study (I Year – IV Year).';
    }

    if (event.requires_submission_link) {
      if (!submissionLink.trim()) {
        errs.submission_link = 'Submission URL is required for this event.';
      } else if (!isValidSubmissionUrl(submissionLink)) {
        errs.submission_link =
          'Enter a valid YouTube (youtube.com / youtu.be) or Google Drive (drive.google.com) link.';
      }
    }

    const seenEmails = new Set<string>(currentUser ? [currentUser.email.trim().toLowerCase()] : []);
    const seenPhones = new Set<string>(leaderPhoneDigits ? [leaderPhoneDigits] : []);

    if (event.registration_mode === 'TEAM') {
      if (event.min_team_size !== null && totalParticipants < event.min_team_size) {
        errs.members = `At least ${event.min_team_size} team members are required.`;
      }
      if (event.max_team_size !== null && totalParticipants > event.max_team_size) {
        errs.members = `Maximum ${event.max_team_size} team members are allowed.`;
      }

      coMembers.forEach((m, idx) => {
        const prefix = `m_${idx}`;
        if (m.full_name.trim().length < 2) {
          errs[`${prefix}_name`] = 'Full name is required.';
        }
        const mEmail = m.email.trim().toLowerCase();
        if (!isValidEmail(mEmail)) {
          errs[`${prefix}_email`] = 'Valid email address is required.';
        } else if (seenEmails.has(mEmail)) {
          errs[`${prefix}_email`] = 'Duplicate email within team.';
        } else {
          seenEmails.add(mEmail);
        }
        const mPhone = normalizePhoneDigits(m.phone);
        if (mPhone.length < 10 || mPhone.length > 15) {
          errs[`${prefix}_phone`] = 'Valid 10–15 digit phone is required.';
        } else if (seenPhones.has(mPhone)) {
          errs[`${prefix}_phone`] = 'Duplicate phone number within team.';
        } else {
          seenPhones.add(mPhone);
        }
        if (m.college.trim().length < 2) {
          errs[`${prefix}_college`] = 'College name is required.';
        }
        if (!YEAR_OPTIONS.includes((m.year_of_study || '') as (typeof YEAR_OPTIONS)[number])) {
          errs[`${prefix}_year`] = 'Select Year of Study.';
        }
      });
    }

    setFieldErrors(errs);
    if (Object.keys(errs).length > 0) {
      setBookingError(errs.members || 'Please fix the highlighted fields before continuing.');
      return false;
    }
    setBookingError('');
    return true;
  };

  const handleReviewSummary = (e: React.FormEvent) => {
    e.preventDefault();
    if (!currentUser) {
      onOpenAuth();
      return;
    }
    if (validateBookingForm()) {
      setShowBookingSummary(true);
    }
  };

  const handleBookingSubmit = async () => {
    if (!currentUser) {
      onOpenAuth();
      return;
    }
    if (!validateBookingForm()) {
      setShowBookingSummary(false);
      return;
    }

    setBookingError('');
    setSubmittingBooking(true);

    const leaderMember: BookingMemberInput = {
      full_name: currentUser.full_name || currentUser.email.split('@')[0],
      email: currentUser.email,
      phone: leaderPhone.trim(),
      college: leaderCollege.trim(),
      department: leaderDept.trim(),
      year_of_study: leaderYear.trim(),
      role_in_team: event.registration_mode === 'TEAM' ? 'Team Leader' : 'Participant',
      is_leader: true,
    };

    const allMembers =
      event.registration_mode === 'INDIVIDUAL' ? [leaderMember] : [leaderMember, ...coMembers];

    try {
      let booking: BookingRecord;
      if (isEditingCreatedBooking && createdBooking) {
        const updatePayload = {
          team_name: event.registration_mode === 'TEAM' ? teamName.trim() : '',
          submission_link: submissionLink.trim(),
          members: allMembers,
        };
        const liveRemaining = getLiveRemainingSeconds(
          createdBooking,
          bookingFetchedAtMs,
          Date.now()
        );
        const needsFreshHold =
          createdBooking.status === 'EXPIRED' ||
          createdBooking.status === 'PAYMENT_FAILED' ||
          (createdBooking.status === 'PENDING_PAYMENT' && liveRemaining <= 0);
        booking = needsFreshHold
          ? await resumeBooking(createdBooking.id, updatePayload)
          : await updateBooking(createdBooking.id, updatePayload);
        setIsEditingCreatedBooking(false);
      } else {
        booking = await createBooking({
          event_slug: event.slug,
          team_name: event.registration_mode === 'TEAM' ? teamName.trim() : '',
          submission_link: submissionLink.trim(),
          members: allMembers,
        });
      }
      setPaymentError('');
      setShowBookingSummary(false);
      setCreatedBooking(booking);
      const ts = Date.now();
      setBookingFetchedAtMs(ts);
      setNowMs(ts);
    } catch (err) {
      setBookingError(err instanceof Error ? err.message : 'Booking submission failed.');
      setShowBookingSummary(false);
    } finally {
      setSubmittingBooking(false);
    }
  };

  useEffect(() => {
    if (createdBooking?.status !== 'PENDING_PAYMENT') return;
    const timerId = window.setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    return () => window.clearInterval(timerId);
  }, [createdBooking?.id, createdBooking?.status]);

  const refreshCreatedBooking = async () => {
    if (!currentUser) return;
    try {
      const list = await fetchMyBookings();
      const latest = list.find(
        (b) =>
          (createdBooking && b.id === createdBooking.id) || b.event.slug === event.slug
      );
      if (latest) {
        setCreatedBooking(latest);
        const ts = Date.now();
        setBookingFetchedAtMs(ts);
        setNowMs(ts);
      }
    } catch {
      // Non-fatal refresh error
    }
  };

  const startEditingCreatedBooking = () => {
    if (!createdBooking) return;
    const leader =
      createdBooking.members.find((m) => m.is_leader) || createdBooking.members[0];
    const extras = createdBooking.members.filter((m) => m !== leader);
    setTeamName(createdBooking.team_name || '');
    setSubmissionLink(createdBooking.submission_link || '');
    setLeaderPhone(leader?.phone || '');
    setLeaderCollege(leader?.college || '');
    setLeaderDept(leader?.department || '');
    setLeaderYear(leader?.year_of_study || '');
    setCoMembers(
      extras.map((m) => ({
        full_name: m.full_name,
        email: m.email,
        phone: m.phone || '',
        college: m.college || '',
        department: m.department || '',
        year_of_study: m.year_of_study || '',
        role_in_team: m.role_in_team || 'Member',
      }))
    );
    setBookingError('');
    setFieldErrors({});
    setShowBookingSummary(false);
    setIsEditingCreatedBooking(true);
  };

  const handleResumeBooking = async () => {
    if (!createdBooking || resumingBooking || syncingBooking) return;
    setPaymentError('');
    setSyncNotice('');
    setResumingBooking(true);
    try {
      const resumed = await resumeBooking(createdBooking.id);
      setCreatedBooking(resumed);
      const ts = Date.now();
      setBookingFetchedAtMs(ts);
      setNowMs(ts);
    } catch (err) {
      setPaymentError(err instanceof Error ? err.message : 'Could not re-reserve seat.');
      await refreshCreatedBooking();
    } finally {
      setResumingBooking(false);
    }
  };

  const handleSyncBookingPayment = async () => {
    if (!createdBooking || syncingBooking || payingBooking || resumingBooking) return;
    setPaymentError('');
    setSyncNotice('');
    setSyncingBooking(true);
    try {
      const res = await syncBookingPayment(createdBooking.id);
      setCreatedBooking(res.booking);
      const ts = Date.now();
      setBookingFetchedAtMs(ts);
      setNowMs(ts);
      setSyncNotice(res.message);
    } catch (err) {
      setPaymentError(
        err instanceof Error
          ? err.message
          : 'Could not check payment status right now. Do not attempt payment again until status refreshes.'
      );
      await refreshCreatedBooking();
    } finally {
      setSyncingBooking(false);
    }
  };

  const handlePayNow = async () => {
    if (!createdBooking || payingBooking || syncingBooking) return;
    setPaymentError('');
    setSyncNotice('');
    setPayingBooking(true);
    try {
      const updated = await payForBooking(createdBooking);
      setCreatedBooking(updated);
      const ts = Date.now();
      setBookingFetchedAtMs(ts);
      setNowMs(ts);
    } catch (err) {
      setPaymentError(
        err instanceof Error
          ? err.message
          : 'Could not confirm payment status right now. Do not pay again — click Check Payment Status to verify.'
      );
      await refreshCreatedBooking();
    } finally {
      setPayingBooking(false);
    }
  };

  const feeUnit = event.registration_mode === 'INDIVIDUAL' ? 'per participant' : 'per team';
  const feeDisplay = event.fee_paise > 0 ? `₹${event.fee_rupees} ${feeUnit}` : 'Free';
  const capUnitLabel =
    event.capacity_unit === 'PARTICIPANTS' ? 'Participant Seats' : 'Bookings / Teams';
  const remainingLabel =
    event.remaining_capacity !== null && event.remaining_capacity !== undefined
      ? ` (${event.remaining_capacity > 0 ? `${event.remaining_capacity} remaining` : 'Full'})`
      : '';
  const seatsDisplay =
    event.capacity !== null
      ? `${event.capacity} ${capUnitLabel}${remainingLabel}`
      : 'No Hard Cap Set (Pending Confirmation)';
  const maxExtraMembers =
    event.registration_mode === 'INDIVIDUAL'
      ? 0
      : event.max_team_size !== null
        ? Math.max(0, event.max_team_size - 1)
        : 12;

  const trimmedTagline = (event.tagline || '').trim();
  const taglineWords = trimmedTagline
    ? trimmedTagline.replace(/[“”"]/g, '').split(/\s+/).filter(Boolean)
    : [];
  const splitA = taglineWords.slice(0, Math.ceil(taglineWords.length / 3)).join(' ').toUpperCase();
  const splitB = taglineWords
    .slice(Math.ceil(taglineWords.length / 3), Math.ceil((taglineWords.length * 2) / 3))
    .join(' ')
    .toUpperCase();
  const splitC = taglineWords.slice(Math.ceil((taglineWords.length * 2) / 3)).join(' ').toUpperCase();

  return (
    <motion.div
      ref={scrollContainerRef}
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: 0.38, ease: [0.32, 0.72, 0, 1] }}
      className="fixed inset-0 z-40 overflow-y-auto overflow-x-hidden bg-[#F3F2EE] text-[#111111] swiss-scroll pt-6 md:pt-14 pb-24 md:pb-0"
    >
      <div className="mx-auto flex max-w-[1440px] items-center justify-between px-4 sm:px-8 pt-2">
        <button
          type="button"
          onClick={onBackToStage}
          className="inline-flex items-center gap-1.5 text-[12px] font-medium text-[#111111]/75 hover:text-[#111111] transition-colors cursor-pointer"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          <span className="a24-hover-link">
            <span className="a24-hover-primary">Back to Discs</span>
            <span className="a24-hover-secondary" aria-hidden="true">
              Back to Discs
            </span>
          </span>
        </button>
        <span className="font-eyebrow text-[#111111]/55">
          {event.code} · {event.registration_mode}
        </span>
      </div>

      {/* 1. CENTERED SWISS HEADER & FULL-WIDTH HAIRLINE SPECS */}
      <section className="relative pt-6 sm:pt-10 pb-8">
        <div className="mx-auto max-w-3xl px-4 text-center">
          <p className="font-eyebrow text-[#891A20] mb-3">{event.category}</p>
          <div className="overflow-hidden">
            <motion.h1
              initial={{ y: '105%' }}
              animate={{ y: '0%' }}
              transition={{ duration: 0.52, ease: [0.32, 0.72, 0, 1] }}
              className="font-serif-display text-[44px] sm:text-[74px] leading-[0.95] uppercase tracking-[-0.03em]"
            >
              {event.official_name}
            </motion.h1>
          </div>

          <div className="mt-5 flex flex-wrap items-center justify-center gap-x-6 gap-y-2 text-[12px]">
            {event.format_label && (
              <div>
                <span className="font-eyebrow text-[#111111]/55 mr-2">FORMAT</span>
                <span className="font-medium">{event.format_label}</span>
              </div>
            )}
            <div>
              <span className="font-eyebrow text-[#111111]/55 mr-2">COORDINATORS</span>
              <span className="font-medium">
                {event.coordinators.length ? event.coordinators.join(' · ') : 'Film Club REC'}
              </span>
            </div>
          </div>
        </div>

        <div className="mt-8 border-t border-[#111111]/65 text-[12.5px]">
          {[
            { k: 'REGISTRATION MODE', v: `${event.registration_mode} (${event.team_label})` },
            { k: 'FEE (SERVER-AUTHORITATIVE)', v: feeDisplay },
            { k: 'SEATS / CAPACITY', v: seatsDisplay },
            { k: 'SCHEDULE & VENUE', v: event.schedule_display },
            ...(event.prize_pool ? [{ k: 'PRIZE / RECOGNITION', v: event.prize_pool }] : []),
          ].map((row, idx) => (
            <div key={row.k} className="relative flex items-center justify-between px-4 sm:px-8 py-2">
              <motion.div
                initial={{ scaleX: 0 }}
                animate={{ scaleX: 1 }}
                transition={{ duration: 0.48, delay: idx * 0.04, ease: [0.32, 0.72, 0, 1] }}
                style={{ transformOrigin: 'left' }}
                className="absolute bottom-0 inset-x-0 h-[0.5px] bg-[#111111]/35"
              />
              <span className="font-eyebrow text-[#111111]/70">{row.k}</span>
              <span className="font-medium text-right break-words min-w-0">
                {row.k === 'PRIZE / RECOGNITION' ? (
                  <RichTextContent text={row.v} />
                ) : (
                  row.v
                )}
              </span>
            </div>
          ))}
        </div>

        <div className="flex items-center justify-between px-3 sm:px-6 pt-8 text-[#111111]/75 font-mono text-[14px] select-none">
          <span>+</span>
          <span>+</span>
        </div>

        <div className="mt-4 flex justify-center px-4">
          <div className="inline-flex items-stretch divide-x divide-[#111111]/55">
            <button
              type="button"
              onClick={() => smoothScrollToSection(rulesSectionRef.current)}
              className="a24-btn px-5 sm:px-7 py-3 font-serif-display text-[20px] sm:text-[24px] uppercase tracking-[-0.02em] text-[#111111] cursor-pointer"
            >
              <span className="a24-btn-label">VIEW RULES</span>
            </button>
            {event.is_registration_open && (
              <button
                type="button"
                onClick={() => smoothScrollToSection(registerSectionRef.current)}
                className="a24-btn px-5 sm:px-7 py-3 font-serif-display text-[20px] sm:text-[24px] uppercase tracking-[-0.02em] text-[#111111] hover:text-[#891A20] cursor-pointer"
              >
                <span className="a24-btn-label">REGISTER CREW</span>
              </button>
            )}
          </div>
        </div>
      </section>

      {/* 2. ORGANIC TORN-PAPER WAVE HERO BAND */}
      <section
        onMouseMove={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          const u = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
          setSpotX(u);
          const now = performance.now();
          if (now - lastDropAtRef.current > 40) {
            lastDropAtRef.current = now;
            const nearBtn = e.clientY - rect.top > rect.height * 0.35 && u > 0.72;
            if (!nearBtn) {
              dropsRef.current.push({ x: u, strength: 1, bornAt: now });
              if (dropsRef.current.length > 24) dropsRef.current.shift();
            }
          }
        }}
        className="relative mt-4 w-full overflow-hidden py-16 sm:py-24 lg:py-28 [@media(orientation:landscape)_and_(max-height:560px)]:py-12 text-[#F3F2EE]"
        style={{
          background: `radial-gradient(circle at ${22 + spotX * 56}% 45%, ${event.disc_bg_secondary || '#C83B28'} 0%, ${event.disc_bg_primary || '#160D0E'} 78%)`,
        }}
      >
        {(event.hero_bg_desktop_resolved || event.hero_bg_mobile_resolved) && (
          <div className="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
            <ResponsiveBackdropPicture
              desktopUrl={event.hero_bg_desktop_resolved}
              mobileUrl={event.hero_bg_mobile_resolved}
              className="block h-full w-full"
              imgClassName="h-full w-full object-cover object-center select-none"
            />
            <div
              className="absolute inset-0"
              style={{
                background:
                  'linear-gradient(180deg, rgba(17,17,17,0.34) 0%, rgba(17,17,17,0.44) 55%, rgba(17,17,17,0.58) 100%)',
              }}
            />
          </div>
        )}

        <svg
          viewBox="0 0 1440 72"
          preserveAspectRatio="none"
          className="pointer-events-none absolute top-0 left-0 z-10 w-full h-[44px] sm:h-[64px] lg:h-[72px]"
        >
          <path d={tornPathD} fill="#F3F2EE" />
        </svg>

        <div className="relative z-20 flex flex-col gap-6 sm:gap-10 lg:gap-14 [@media(orientation:landscape)_and_(max-height:560px)]:gap-5">
          {splitA && (
            <div className="border-b border-white/25 px-5 sm:px-14 pb-2 flex justify-end">
              <span className="font-serif-display text-[26px] sm:text-[44px] lg:text-[54px] [@media(orientation:landscape)_and_(max-height:560px)]:text-[28px] tracking-[0.04em] opacity-95 text-right break-words">
                {splitA}
              </span>
            </div>
          )}
          {(splitB || event.is_registration_open) && (
            <div className={`border-b border-white/25 px-5 sm:px-14 pb-2 flex flex-wrap items-center gap-3 sm:gap-4 ${splitB ? 'justify-between' : 'justify-center sm:justify-end'}`}>
              {splitB && (
                <span className="font-serif-display text-[26px] sm:text-[44px] lg:text-[54px] [@media(orientation:landscape)_and_(max-height:560px)]:text-[28px] tracking-[0.04em] opacity-95 break-words">
                  {splitB}
                </span>
              )}
              {event.is_registration_open && (
                <button
                  type="button"
                  onClick={() => smoothScrollToSection(registerSectionRef.current)}
                  className="a24-btn px-4 py-2 font-eyebrow text-white cursor-pointer shrink-0"
                >
                  <span className="a24-btn-label">REGISTER CREW</span>
                </button>
              )}
            </div>
          )}
          {splitC && (
            <div className="border-b border-white/25 px-5 sm:px-14 pb-2 flex justify-center sm:justify-between">
              <span className="font-serif-display text-[26px] sm:text-[44px] lg:text-[54px] [@media(orientation:landscape)_and_(max-height:560px)]:text-[28px] tracking-[0.04em] opacity-95 text-center sm:text-left break-words">
                {splitC}
              </span>
            </div>
          )}
        </div>
      </section>

      {/* 3. OVERVIEW, RULES & DYNAMIC STRUCTURED CONTENT */}
      <section ref={rulesSectionRef} className="mx-auto max-w-5xl px-4 sm:px-8 py-10 sm:py-14">
        {detailLoading ? (
          <div
            role="status"
            aria-live="polite"
            className="border-y border-[#111111]/25 py-10 text-center font-mono text-[11px] uppercase tracking-[0.14em] text-[#111111]/60"
          >
            Loading event dossier details...
          </div>
        ) : detailError ? (
          <div className="border border-[#891A20]/45 bg-[#891A20]/5 p-5 flex flex-wrap items-center justify-between gap-3 text-[13px] text-[#891A20]">
            <span>{detailError}</span>
            <button
              type="button"
              onClick={() => setDetailRetryTick((t) => t + 1)}
              className="inline-flex items-center gap-1.5 border border-[#891A20] px-3 py-1 font-mono text-[10.5px] uppercase tracking-wider hover:bg-[#891A20] hover:text-white cursor-pointer"
            >
              <RefreshCw className="h-3 w-3" />
              <span>Retry</span>
            </button>
          </div>
        ) : dossierEvent.content_sections && dossierEvent.content_sections.length > 0 ? (
          <div className="divide-y divide-[#111111]/20 border-y border-[#111111]/25">
            {dossierEvent.content_sections.map((section, idx) => {
              const sectionCards = section.cards ?? [];
              const sectionCriteria = section.criteria ?? [];
              return (
                <div
                  key={section.id || `${section.type}-${idx}`}
                  className="py-7 sm:py-9 grid grid-cols-1 lg:grid-cols-12 gap-4 sm:gap-6 lg:gap-10 items-start [@media(orientation:landscape)_and_(max-height:560px)]:grid-cols-1 [@media(orientation:landscape)_and_(max-height:560px)]:gap-4"
                >
                  <div className="lg:col-span-4 [@media(orientation:landscape)_and_(max-height:560px)]:col-span-1 lg:sticky lg:top-20 [@media(orientation:landscape)_and_(max-height:560px)]:static min-w-0">
                    <p className="font-eyebrow uppercase text-[#891A20] leading-relaxed break-words">
                      {String(idx + 1).padStart(2, '0')} /{' '}
                      <RichTextContent text={section.heading} />
                    </p>
                  </div>

                  <div className="lg:col-span-8 [@media(orientation:landscape)_and_(max-height:560px)]:col-span-1 min-w-0 space-y-5">
                    {section.body && (
                      <p className="max-w-[68ch] text-[14.5px] sm:text-[15px] leading-relaxed text-[#111111]/90 whitespace-pre-line break-words">
                        <RichTextContent text={section.body} preserveLineBreaks />
                      </p>
                    )}

                    {section.items && section.items.length > 0 && (
                      <ol className="divide-y divide-[#111111]/20 border-y border-[#111111]/35">
                        {section.items.map((item, iIdx) => (
                          <li
                            key={iIdx}
                            className="flex items-start gap-3.5 sm:gap-4 py-3 text-[13.5px] leading-relaxed min-w-0"
                          >
                            <span className="font-mono text-[11px] text-[#891A20] pt-0.5 shrink-0">
                              {String(iIdx + 1).padStart(2, '0')}
                            </span>
                            <span className="max-w-[68ch] text-[#111111]/90 break-words min-w-0">
                              <RichTextContent text={item} preserveLineBreaks />
                            </span>
                          </li>
                        ))}
                      </ol>
                    )}

                    {(sectionCards.length > 0 || sectionCriteria.length > 0) && (
                      <div className="pt-1 grid grid-cols-1 sm:grid-cols-2 gap-3">
                        {sectionCards.map((card, cardIdx) => (
                          <div
                            key={card.id || `card-${cardIdx}`}
                            className="border border-[#111111]/25 bg-white/45 px-4 py-3.5 flex flex-col justify-between gap-1.5 min-w-0"
                          >
                            <span className="text-[13.5px] font-medium leading-snug text-[#111111] break-words">
                              <RichTextContent text={card.title} />
                            </span>
                            {card.value && (
                              <span className="font-mono text-[11.5px] leading-snug text-[#891A20] break-words">
                                <RichTextContent text={card.value} />
                              </span>
                            )}
                          </div>
                        ))}

                        {sectionCriteria.map((c, cIdx) => (
                          <div
                            key={`${c.label}-${cIdx}`}
                            className="border border-[#111111]/25 bg-white/45 px-4 py-3.5 flex flex-col justify-between gap-1.5 min-w-0"
                          >
                            <span className="text-[13.5px] font-medium leading-snug text-[#111111] break-words">
                              <RichTextContent text={c.label} />
                            </span>
                            <span className="font-mono text-[11.5px] leading-snug text-[#891A20] break-words">
                              <RichTextContent text={c.weight} />
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          <div className="divide-y divide-[#111111]/20 border-y border-[#111111]/25">
            <div className="py-7 sm:py-9 grid grid-cols-1 lg:grid-cols-12 gap-4 sm:gap-6 lg:gap-10 items-start [@media(orientation:landscape)_and_(max-height:560px)]:grid-cols-1">
              <div className="lg:col-span-4 [@media(orientation:landscape)_and_(max-height:560px)]:col-span-1">
                <p className="font-eyebrow text-[#891A20]">01 / EVENT BRIEF</p>
              </div>
              <div className="lg:col-span-8 [@media(orientation:landscape)_and_(max-height:560px)]:col-span-1 min-w-0 space-y-5">
                <p className="max-w-[68ch] text-[15px] leading-relaxed text-[#111111]/90 whitespace-pre-line break-words">
                  <RichTextContent
                    text={dossierEvent.description || 'Official Film Club REC event for FILM FEST 2027.'}
                    preserveLineBreaks
                  />
                </p>
                {dossierEvent.eligibility && (
                  <div className="border-t border-[#111111]/20 pt-4 space-y-1.5">
                    <p className="font-eyebrow text-[#111111]/65">ELIGIBILITY</p>
                    <p className="max-w-[68ch] text-[13.5px] leading-relaxed text-[#111111]/85 break-words">
                      <RichTextContent text={dossierEvent.eligibility} preserveLineBreaks />
                    </p>
                  </div>
                )}
                {dossierEvent.judging_criteria && dossierEvent.judging_criteria.length > 0 && (
                  <div className="pt-1 grid grid-cols-1 sm:grid-cols-2 gap-3">
                    {dossierEvent.judging_criteria.map((c, idx) => (
                      <div
                        key={`${c.label}-${idx}`}
                        className="border border-[#111111]/25 bg-white/45 px-4 py-3.5 flex flex-col justify-between gap-1.5 min-w-0"
                      >
                        <span className="text-[13.5px] font-medium leading-snug text-[#111111] break-words">
                          <RichTextContent text={c.label} />
                        </span>
                        <span className="font-mono text-[11.5px] leading-snug text-[#891A20] break-words">
                          <RichTextContent text={c.weight} />
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            <div className="py-7 sm:py-9 grid grid-cols-1 lg:grid-cols-12 gap-4 sm:gap-6 lg:gap-10 items-start [@media(orientation:landscape)_and_(max-height:560px)]:grid-cols-1">
              <div className="lg:col-span-4 [@media(orientation:landscape)_and_(max-height:560px)]:col-span-1">
                <p className="font-eyebrow text-[#111111]">02 / RULES & REGULATIONS</p>
              </div>
              <div className="lg:col-span-8 [@media(orientation:landscape)_and_(max-height:560px)]:col-span-1 min-w-0">
                {dossierEvent.rules && dossierEvent.rules.length > 0 ? (
                  <ol className="divide-y divide-[#111111]/20 border-y border-[#111111]/35">
                    {dossierEvent.rules.map((rule, i) => (
                      <li key={i} className="flex items-start gap-3.5 sm:gap-4 py-3 text-[13.5px] leading-relaxed min-w-0">
                        <span className="font-mono text-[11px] text-[#891A20] pt-0.5 shrink-0">
                          {String(i + 1).padStart(2, '0')}
                        </span>
                        <span className="max-w-[68ch] text-[#111111]/90 break-words min-w-0">
                          <RichTextContent text={rule} preserveLineBreaks />
                        </span>
                      </li>
                    ))}
                  </ol>
                ) : (
                  <p className="border-y border-[#111111]/25 py-4 text-[13px] text-[#111111]/65">
                    Detailed competition rules are being finalized by the Film Club REC organizers.
                  </p>
                )}
              </div>
            </div>
          </div>
        )}
      </section>

      {/* 4. REAL BACKEND BOOKING & TEAM MEMBER VALIDATION */}
      <section ref={registerSectionRef} className="mx-auto max-w-3xl px-4 sm:px-8 pb-16">
        <div className="border border-[#111111] bg-white/60 p-5 sm:p-8 space-y-5">
          <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-[#111111]/30 pb-4">
            <div>
              <p className="font-eyebrow text-[#891A20]">
                {String(
                  (dossierEvent.content_sections && dossierEvent.content_sections.length > 0
                    ? dossierEvent.content_sections.length
                    : 2) + 1
                ).padStart(2, '0')}{' '}
                / OFFICIAL BOOKING
              </p>
              <h2 className="mt-1 font-serif-display text-[28px] sm:text-[32px] uppercase">
                {event.is_registration_open
                  ? event.registration_mode === 'INDIVIDUAL'
                    ? 'INDIVIDUAL BOOKING'
                    : 'TEAM LEADER BOOKING'
                  : 'REGISTRATIONS CURRENTLY CLOSED'}
              </h2>
            </div>
            <span className="font-mono text-[11px] bg-[#111111] text-[#F3F2EE] px-2 py-1">
              {feeDisplay}
            </span>
          </div>

          {!event.is_registration_open ? (
            <div className="flex items-start gap-3 border border-[#111111]/25 bg-[#F3F2EE] p-4 text-[13px]">
              <Lock className="h-4 w-4 text-[#111111]/65 shrink-0 mt-0.5" />
              <div className="space-y-1">
                <p className="font-medium">
                  Registrations are currently closed for {event.official_name}.
                </p>
                <p className="text-[12px] text-[#111111]/70 leading-relaxed">
                  Please check back later or contact the Film Club REC organizers for updates.
                </p>
              </div>
            </div>
          ) : !currentUser ? (
            <div className="border border-[#111111]/30 bg-[#F3F2EE] p-5 space-y-3">
              <p className="text-[13.5px] leading-relaxed">
                {event.registration_mode === 'INDIVIDUAL'
                  ? 'Sign in with a verified email account to reserve your individual slot.'
                  : 'Only the Team Leader creates the booking, adds all team members, and pays once for the whole team.'}
              </p>
              <button
                type="button"
                onClick={onOpenAuth}
                className="bg-[#111111] px-5 py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] transition-colors cursor-pointer"
              >
                Sign In / Verify Email OTP to Book →
              </button>
            </div>
          ) : createdBooking && !isEditingCreatedBooking ? (
            (() => {
              const ticketPayload = bookingToTicketPayload(createdBooking);
              const remainingSec = getLiveRemainingSeconds(
                createdBooking,
                bookingFetchedAtMs,
                nowMs
              );
              const recovery = deriveBookingRecoveryState(createdBooking, remainingSec);

              return (
                <div className="space-y-4 border border-[#111111] bg-[#F3F2EE] p-5">
                  {createdBooking.status === 'CONFIRMED' && ticketPayload ? (
                    <>
                      <div className="flex items-center gap-2 text-[#111111]">
                        <CheckCircle2 className="h-4 w-4 text-[#891A20]" />
                        <p className="font-eyebrow">{recovery.heading}</p>
                      </div>
                      <TicketStub ticket={ticketPayload} />
                    </>
                  ) : (
                    <>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          {recovery.uiState === 'VERIFICATION_IN_PROGRESS' ||
                          recovery.uiState === 'MANUAL_REVIEW_REQUIRED' ||
                          recovery.uiState === 'NEW_RESERVATION_REQUIRED' ? (
                            <AlertTriangle className="h-4 w-4 text-[#891A20]" />
                          ) : (
                            <CheckCircle2 className="h-4 w-4 text-[#891A20]" />
                          )}
                          <p className="font-eyebrow text-[#111111]">{recovery.heading}</p>
                        </div>
                        {recovery.uiState === 'ACTIVE_HOLD' && (
                          <span className="inline-flex items-center gap-1 border border-[#891A20]/40 bg-white px-2.5 py-0.5 font-mono text-[11px] font-semibold text-[#891A20]">
                            <Clock className="h-3 w-3" />
                            <span>{formatMmSs(remainingSec)}</span>
                          </span>
                        )}
                      </div>
                      <div className="flex flex-wrap items-baseline justify-between gap-2 border-y border-[#111111]/25 py-3">
                        <div>
                          <span className="font-mono text-[12px] bg-[#111111] text-[#F3F2EE] px-2 py-0.5">
                            {createdBooking.booking_ref}
                          </span>
                          {createdBooking.team_name && (
                            <span className="ml-2.5 text-[13px] font-medium">
                              {createdBooking.team_name}
                            </span>
                          )}
                        </div>
                        <span className="font-mono text-[14px] font-semibold">
                          Authoritative Fee: ₹{createdBooking.amount_rupees}
                        </span>
                      </div>
                      <div className="border border-[#111111]/30 bg-white p-4 space-y-2 text-[12px]">
                        <p className="font-eyebrow text-[#891A20]">BOOKING &amp; PAYMENT SUMMARY</p>
                        <div className="grid grid-cols-2 gap-2">
                          <div>
                            <span className="font-eyebrow text-[#111111]/55 block">EVENT NAME</span>
                            <span className="font-medium">{createdBooking.event.official_name}</span>
                          </div>
                          <div>
                            <span className="font-eyebrow text-[#111111]/55 block">TEAM NAME</span>
                            <span className="font-medium">
                              {createdBooking.team_name || 'Individual Entry'}
                            </span>
                          </div>
                          <div>
                            <span className="font-eyebrow text-[#111111]/55 block">TEAM LEADER</span>
                            <span className="font-medium">
                              {createdBooking.members.find((m) => m.is_leader)?.full_name ||
                                currentUser.full_name}{' '}
                              <span className="font-mono text-[10px] text-[#891A20]">
                                (TEAM LEADER)
                              </span>
                            </span>
                          </div>
                          <div>
                            <span className="font-eyebrow text-[#111111]/55 block">PARTICIPANTS</span>
                            <span className="font-medium">{createdBooking.members.length}</span>
                          </div>
                          <div>
                            <span className="font-eyebrow text-[#111111]/55 block">EVENT FEE</span>
                            <span className="font-medium">
                              ₹{createdBooking.amount_rupees}{' '}
                              {createdBooking.booking_type === 'TEAM' ? 'per team' : 'per participant'}
                            </span>
                          </div>
                          <div>
                            <span className="font-eyebrow text-[#111111]/55 block">TOTAL PAYABLE</span>
                            <span className="font-mono font-semibold text-[#891A20]">
                              ₹{createdBooking.amount_rupees}
                            </span>
                          </div>
                        </div>
                        {createdBooking.booking_type === 'TEAM' && (
                          <p className="border-t border-[#111111]/15 pt-2 text-[11.5px] text-[#111111]/75">
                            Team fee covers the entire registered team (fee is per team, not per
                            participant).
                          </p>
                        )}
                      </div>
                      <p
                        className={`text-[12.5px] ${
                          recovery.uiState === 'VERIFICATION_IN_PROGRESS'
                            ? 'border border-[#891A20]/35 bg-[#891A20]/5 p-3 font-medium text-[#111111]'
                            : 'text-[#111111]/75'
                        }`}
                      >
                        {recovery.guidance}
                      </p>
                    </>
                  )}

                  {syncNotice && (
                    <p className="border border-[#111111]/35 bg-white px-3 py-2 text-[12px] text-[#111111]">
                      {syncNotice}
                    </p>
                  )}

                  {paymentError && (
                    <p className="border border-[#891A20] bg-[#891A20]/10 px-3 py-2 text-[12px] text-[#891A20]">
                      {paymentError}
                    </p>
                  )}

                  <div className="flex flex-wrap items-center gap-3">
                    {recovery.showPayButton && (
                      <button
                        type="button"
                        disabled={payingBooking || resumingBooking || syncingBooking}
                        onClick={handlePayNow}
                        className="inline-flex items-center gap-2 bg-[#891A20] px-5 py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#111111] transition-colors cursor-pointer disabled:opacity-50"
                      >
                        <CreditCard className="h-3.5 w-3.5" />
                        <span>
                          {payingBooking
                            ? 'Verifying Payment...'
                            : createdBooking.amount_paise === 0
                              ? 'Confirm Free Slot →'
                              : `Pay ₹${createdBooking.amount_rupees} Now →`}
                        </span>
                      </button>
                    )}

                    {recovery.showCheckStatusButton && (
                      <button
                        type="button"
                        disabled={syncingBooking || payingBooking || resumingBooking}
                        onClick={handleSyncBookingPayment}
                        className={`inline-flex items-center gap-1.5 px-4 py-2.5 text-[12px] font-medium uppercase tracking-wider transition-colors cursor-pointer disabled:opacity-50 ${
                          recovery.uiState === 'VERIFICATION_IN_PROGRESS'
                            ? 'bg-[#111111] text-[#F3F2EE] hover:bg-[#891A20]'
                            : 'border border-[#111111] text-[#111111] hover:bg-[#111111]/5'
                        }`}
                      >
                        <RefreshCw className={`h-3.5 w-3.5 ${syncingBooking ? 'animate-spin' : ''}`} />
                        <span>{syncingBooking ? 'Checking Status...' : 'Check Payment Status'}</span>
                      </button>
                    )}

                    {recovery.showResumeButton && (
                      <button
                        type="button"
                        disabled={resumingBooking || payingBooking || syncingBooking}
                        onClick={handleResumeBooking}
                        className="inline-flex items-center gap-2 bg-[#891A20] px-5 py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#111111] transition-colors cursor-pointer disabled:opacity-50"
                      >
                        <RotateCw className="h-3.5 w-3.5" />
                        <span>
                          {resumingBooking
                            ? 'Reserving Seat...'
                            : 'Resume & Reserve Seat (7m 30s) →'}
                        </span>
                      </button>
                    )}

                    {recovery.canEditDetails && (
                      <button
                        type="button"
                        disabled={payingBooking || resumingBooking || syncingBooking}
                        onClick={startEditingCreatedBooking}
                        className="inline-flex items-center gap-1.5 border border-[#111111] px-4 py-2.5 text-[12px] font-medium uppercase tracking-wider hover:bg-[#111111]/5 cursor-pointer disabled:opacity-50"
                      >
                        <Edit3 className="h-3.5 w-3.5" />
                        <span>Edit Details</span>
                      </button>
                    )}

                    <button
                      type="button"
                      onClick={onOpenMyBookings}
                      className="bg-[#111111] px-4 py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
                    >
                      View in My Bookings →
                    </button>
                  </div>
                </div>
              );
            })()
          ) : showBookingSummary ? (
            <div className="border border-[#111111] bg-[#F3F2EE] p-5 space-y-4">
              <div className="border-b border-[#111111]/25 pb-3">
                <p className="font-eyebrow text-[#891A20]">PRE-CHECKOUT BOOKING SUMMARY</p>
                <h3 className="font-serif-display text-[26px] uppercase leading-none mt-1">
                  REVIEW BEFORE PAYMENT ORDER
                </h3>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-[12.5px] bg-white border border-[#111111]/25 p-4">
                <div>
                  <span className="block font-eyebrow text-[#111111]/55">EVENT NAME</span>
                  <span className="font-medium">{event.official_name}</span>
                </div>
                <div>
                  <span className="block font-eyebrow text-[#111111]/55">
                    {event.registration_mode === 'TEAM' ? 'TEAM NAME' : 'ENTRY TYPE'}
                  </span>
                  <span className="font-medium">
                    {event.registration_mode === 'TEAM' ? teamName.trim() : 'Individual Entry'}
                  </span>
                </div>
                <div>
                  <span className="block font-eyebrow text-[#111111]/55">
                    {event.registration_mode === 'TEAM' ? 'TEAM LEADER' : 'PARTICIPANT'}
                  </span>
                  <span className="font-medium">
                    {currentUser.full_name || currentUser.email}{' '}
                    <span className="font-mono text-[10px] text-[#891A20]">
                      ({leaderYear})
                    </span>
                  </span>
                </div>
                <div>
                  <span className="block font-eyebrow text-[#111111]/55">NUMBER OF PARTICIPANTS</span>
                  <span className="font-medium">
                    {totalParticipants} {totalParticipants === 1 ? 'Member' : 'Members'}
                  </span>
                </div>
                <div>
                  <span className="block font-eyebrow text-[#111111]/55">EVENT FEE</span>
                  <span className="font-medium">{feeDisplay}</span>
                </div>
                <div>
                  <span className="block font-eyebrow text-[#111111]/55">TOTAL PAYABLE AMOUNT</span>
                  <span className="font-mono text-[16px] font-semibold text-[#891A20]">
                    ₹{event.fee_rupees}
                  </span>
                </div>
              </div>

              {event.registration_mode === 'TEAM' && (
                <p className="border border-[#111111]/25 bg-white/80 px-3 py-2 text-[12px] text-[#111111]/85">
                  <strong>Fee Policy:</strong> This fee is <strong>per team</strong>, not per
                  participant. One booking issues one QR pass admitting all {totalParticipants}{' '}
                  registered team members.
                </p>
              )}

              <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                <button
                  type="button"
                  disabled={submittingBooking}
                  onClick={() => setShowBookingSummary(false)}
                  className="border border-[#111111] px-4 py-2.5 text-[12px] font-medium uppercase tracking-wider hover:bg-[#111111]/5 cursor-pointer"
                >
                  ← Edit Crew Details
                </button>
                <button
                  type="button"
                  disabled={submittingBooking}
                  onClick={handleBookingSubmit}
                  className="bg-[#891A20] px-6 py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#111111] transition-colors cursor-pointer disabled:opacity-50"
                >
                  {submittingBooking
                    ? isEditingCreatedBooking
                      ? 'Saving Changes...'
                      : 'Creating Booking...'
                    : isEditingCreatedBooking
                      ? 'Save Updated Details →'
                      : `Confirm & Proceed to Payment (₹${event.fee_rupees}) →`}
                </button>
              </div>
            </div>
          ) : (
            <form onSubmit={handleReviewSummary} noValidate className="space-y-5">
              {isEditingCreatedBooking && createdBooking && (
                <div className="flex flex-wrap items-center justify-between gap-2 border border-[#891A20] bg-[#891A20]/10 px-3 py-2 text-[12px]">
                  <span className="font-mono font-medium text-[#891A20]">
                    EDITING SAVED BOOKING · {createdBooking.booking_ref}
                  </span>
                  <button
                    type="button"
                    onClick={() => setIsEditingCreatedBooking(false)}
                    className="underline text-[#111111] cursor-pointer"
                  >
                    Back to Booking Summary
                  </button>
                </div>
              )}
              {event.registration_mode === 'TEAM' && (
                <div>
                  <label className="block font-eyebrow text-[#111111]/70 mb-1.5">
                    TEAM NAME *
                  </label>
                  <input
                    type="text"
                    required
                    value={teamName}
                    onChange={(e) => setTeamName(e.target.value)}
                    placeholder="e.g., Celluloid Collective"
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
                  />
                  {fieldErrors.team_name && (
                    <p className="mt-1 text-[11px] text-[#891A20]">{fieldErrors.team_name}</p>
                  )}
                </div>
              )}

              <div className="border border-[#111111]/25 bg-[#F3F2EE]/80 p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="font-eyebrow text-[#111111]">
                    {event.registration_mode === 'TEAM'
                      ? `TEAM LEADER (${currentUser.email})`
                      : `PARTICIPANT (${currentUser.email})`}
                  </p>
                  {event.registration_mode === 'TEAM' && (
                    <span className="bg-[#891A20] px-2 py-0.5 font-mono text-[10px] font-semibold text-[#F3F2EE]">
                      TEAM LEADER
                    </span>
                  )}
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block font-eyebrow text-[#111111]/65 mb-1">PHONE *</label>
                    <input
                      type="tel"
                      required
                      value={leaderPhone}
                      onChange={(e) => setLeaderPhone(e.target.value)}
                      placeholder="98XXXXXXXX"
                      className="w-full border border-[#111111]/35 bg-white px-3 py-2 text-[12.5px]"
                    />
                    {fieldErrors.leader_phone && (
                      <p className="mt-1 text-[11px] text-[#891A20]">{fieldErrors.leader_phone}</p>
                    )}
                  </div>
                  <div>
                    <label className="block font-eyebrow text-[#111111]/65 mb-1">COLLEGE / INSTITUTION *</label>
                    <input
                      type="text"
                      required
                      value={leaderCollege}
                      onChange={(e) => setLeaderCollege(e.target.value)}
                      placeholder="e.g., Rajalakshmi Engineering College"
                      className="w-full border border-[#111111]/35 bg-white px-3 py-2 text-[12.5px]"
                    />
                    {fieldErrors.leader_college && (
                      <p className="mt-1 text-[11px] text-[#891A20]">{fieldErrors.leader_college}</p>
                    )}
                  </div>
                  <div>
                    <label className="block font-eyebrow text-[#111111]/65 mb-1">DEPARTMENT</label>
                    <input
                      type="text"
                      value={leaderDept}
                      onChange={(e) => setLeaderDept(e.target.value)}
                      placeholder="Optional"
                      className="w-full border border-[#111111]/35 bg-white px-3 py-2 text-[12.5px]"
                    />
                  </div>
                  <div>
                    <label className="block font-eyebrow text-[#111111]/65 mb-1">YEAR OF STUDY *</label>
                    <select
                      required
                      value={leaderYear}
                      onChange={(e) => setLeaderYear(e.target.value)}
                      className="w-full border border-[#111111]/35 bg-white px-3 py-2 text-[12.5px]"
                    >
                      <option value="">Select Year...</option>
                      {YEAR_OPTIONS.map((yr) => (
                        <option key={yr} value={yr}>
                          {yr}
                        </option>
                      ))}
                    </select>
                    {fieldErrors.leader_year && (
                      <p className="mt-1 text-[11px] text-[#891A20]">{fieldErrors.leader_year}</p>
                    )}
                  </div>
                </div>
              </div>

              {event.registration_mode === 'TEAM' && (
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-eyebrow text-[#111111]/75">
                        TEAM ROSTER ({event.team_label})
                      </span>
                      <span className="font-mono text-[10.5px] bg-[#111111] text-[#F3F2EE] px-2 py-0.5">
                        {totalParticipants} {totalParticipants === 1 ? 'MEMBER' : 'MEMBERS'} ADDED
                      </span>
                    </div>
                    {coMembers.length < maxExtraMembers && (
                      <button
                        type="button"
                        onClick={() =>
                          setCoMembers([
                            ...coMembers,
                            {
                              full_name: '',
                              email: '',
                              phone: '',
                              college: leaderCollege,
                              year_of_study: '',
                            },
                          ])
                        }
                        className="inline-flex items-center gap-1 text-[11.5px] font-medium hover:text-[#891A20] cursor-pointer"
                      >
                        <Plus className="h-3.5 w-3.5" />
                        <span>Add Member</span>
                      </button>
                    )}
                  </div>

                  {coMembers.map((m, idx) => (
                    <div key={idx} className="border border-[#111111]/25 bg-white/80 p-3 space-y-2.5">
                      <div className="flex items-center justify-between">
                        <span className="font-mono text-[10px] text-[#891A20]">
                          MEMBER {idx + 2}
                        </span>
                        {coMembers.length > Math.max(0, (event.min_team_size ?? 1) - 1) && (
                          <button
                            type="button"
                            onClick={() => setMemberToRemoveIdx(idx)}
                            aria-label={`Remove Member ${idx + 2}`}
                            className="text-[#111111]/45 hover:text-[#891A20] cursor-pointer"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                        <div>
                          <input
                            type="text"
                            required
                            value={m.full_name}
                            onChange={(e) => {
                              const next = [...coMembers];
                              next[idx] = { ...next[idx], full_name: e.target.value };
                              setCoMembers(next);
                            }}
                            placeholder="Full name *"
                            className="w-full border border-[#111111]/35 px-2.5 py-1.5 text-[12px]"
                          />
                          {fieldErrors[`m_${idx}_name`] && (
                            <p className="mt-0.5 text-[10.5px] text-[#891A20]">
                              {fieldErrors[`m_${idx}_name`]}
                            </p>
                          )}
                        </div>
                        <div>
                          <input
                            type="email"
                            required
                            value={m.email}
                            onChange={(e) => {
                              const next = [...coMembers];
                              next[idx] = { ...next[idx], email: e.target.value };
                              setCoMembers(next);
                            }}
                            placeholder="Email *"
                            className="w-full border border-[#111111]/35 px-2.5 py-1.5 text-[12px]"
                          />
                          {fieldErrors[`m_${idx}_email`] && (
                            <p className="mt-0.5 text-[10.5px] text-[#891A20]">
                              {fieldErrors[`m_${idx}_email`]}
                            </p>
                          )}
                        </div>
                        <div>
                          <input
                            type="tel"
                            required
                            value={m.phone}
                            onChange={(e) => {
                              const next = [...coMembers];
                              next[idx] = { ...next[idx], phone: e.target.value };
                              setCoMembers(next);
                            }}
                            placeholder="Phone *"
                            className="w-full border border-[#111111]/35 px-2.5 py-1.5 text-[12px]"
                          />
                          {fieldErrors[`m_${idx}_phone`] && (
                            <p className="mt-0.5 text-[10.5px] text-[#891A20]">
                              {fieldErrors[`m_${idx}_phone`]}
                            </p>
                          )}
                        </div>
                        <div>
                          <input
                            type="text"
                            required
                            value={m.college}
                            onChange={(e) => {
                              const next = [...coMembers];
                              next[idx] = { ...next[idx], college: e.target.value };
                              setCoMembers(next);
                            }}
                            placeholder="College *"
                            className="w-full border border-[#111111]/35 px-2.5 py-1.5 text-[12px]"
                          />
                          {fieldErrors[`m_${idx}_college`] && (
                            <p className="mt-0.5 text-[10.5px] text-[#891A20]">
                              {fieldErrors[`m_${idx}_college`]}
                            </p>
                          )}
                        </div>
                        <div className="sm:col-span-2">
                          <select
                            required
                            value={m.year_of_study || ''}
                            onChange={(e) => {
                              const next = [...coMembers];
                              next[idx] = { ...next[idx], year_of_study: e.target.value };
                              setCoMembers(next);
                            }}
                            className="w-full border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[12px]"
                          >
                            <option value="">Year of Study *</option>
                            {YEAR_OPTIONS.map((yr) => (
                              <option key={yr} value={yr}>
                                {yr}
                              </option>
                            ))}
                          </select>
                          {fieldErrors[`m_${idx}_year`] && (
                            <p className="mt-0.5 text-[10.5px] text-[#891A20]">
                              {fieldErrors[`m_${idx}_year`]}
                            </p>
                          )}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {event.requires_submission_link && (
                <div>
                  <label className="flex items-center gap-1.5 font-eyebrow text-[#111111]/70 mb-1">
                    <Film className="h-3 w-3 text-[#891A20]" />
                    <span>{event.submission_link_label || 'SUBMISSION URL'} *</span>
                  </label>
                  <input
                    type="url"
                    required
                    value={submissionLink}
                    onChange={(e) => setSubmissionLink(e.target.value)}
                    placeholder={
                      event.submission_link_placeholder ||
                      'https://youtu.be/... or https://drive.google.com/...'
                    }
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 font-mono text-[12px]"
                  />
                  {fieldErrors.submission_link && (
                    <p className="mt-1 text-[11px] text-[#891A20]">{fieldErrors.submission_link}</p>
                  )}
                </div>
              )}

              {bookingError && (
                <p className="border border-[#891A20] bg-[#891A20]/10 px-3 py-2 text-[12px] text-[#891A20]">
                  {bookingError}
                </p>
              )}

              <button
                type="submit"
                disabled={submittingBooking}
                className="w-full bg-[#111111] py-3 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] transition-colors cursor-pointer disabled:opacity-50"
              >
                {submittingBooking
                  ? 'Validating & Reserving...'
                  : `Review Summary (${feeDisplay}) →`}
              </button>
            </form>
          )}
        </div>
      </section>

      {/* 5. LIVELY 3D SUSPENDED PEEKING "NEXT EVENT" DISC FOOTER */}
      {nextEvent && (
        <section className="relative overflow-hidden pt-12">
          <motion.div
            animate={{ scaleX: isCollapsingNext ? 0 : 1, opacity: isCollapsingNext ? 0 : 1 }}
            transition={{ duration: 0.26, ease: [0.32, 0.72, 0, 1] }}
            className="h-[0.5px] w-full bg-[#111111]/45"
          />
          <div className="relative px-4 sm:px-12 py-3 flex items-center justify-between">
            <span className="font-eyebrow text-[#111111]/55">
              {spoolRender.charge > 0.04
                ? `KEEP SCROLLING · ${Math.round(spoolRender.charge * 100)}%`
                : 'NEXT EVENT DISC'}
            </span>
            <motion.span
              animate={{ opacity: isCollapsingNext ? 0 : 1 }}
              className="font-serif-display text-[30px] sm:text-[54px] uppercase leading-none"
            >
              {nextEvent.disc_title_main || nextEvent.official_name}
            </motion.span>
            <motion.div
              animate={{ scaleX: isCollapsingNext ? 0 : 1 }}
              transition={{ duration: 0.26, ease: [0.32, 0.72, 0, 1] }}
              className="absolute bottom-0 inset-x-0 h-[0.5px] bg-[#111111]/45"
            />
          </div>
          <div className="relative px-4 sm:px-12 py-3 flex items-center justify-between">
            <motion.span
              animate={{ opacity: isCollapsingNext ? 0 : 1 }}
              className="font-serif-display text-[30px] sm:text-[54px] uppercase leading-none"
            >
              {nextEvent.disc_title_sub || nextEvent.category}
            </motion.span>
            <span className="font-eyebrow text-[#111111]/55 hidden sm:inline">
              KEEP SCROLLING TO SPOOL · OR CLICK DISC →
            </span>
            <motion.div
              animate={{ scaleX: isCollapsingNext ? 0 : 1 }}
              transition={{ duration: 0.26, ease: [0.32, 0.72, 0, 1] }}
              className="absolute bottom-0 inset-x-0 h-[0.5px] bg-[#111111]/45"
            />
          </div>

          <div
            className="relative flex justify-center h-[215px] sm:h-[265px] overflow-hidden pt-8"
            style={{ perspective: '1050px' }}
          >
            <button
              type="button"
              onClick={onJumpNextEvent}
              onMouseEnter={() => setNextHovered(true)}
              onMouseLeave={() => setNextHovered(false)}
              aria-label={`Jump to next event: ${nextEvent.official_name}`}
              className="cursor-pointer transition-transform duration-300 ease-out"
              style={{
                transform: `translateY(${-spoolRender.liftPx - (nextHovered ? 12 : 0)}px) scale(${spoolRender.scale})`,
              }}
            >
              <BluRayDisc
                event={nextEvent}
                isActive={true}
                isFlipped={false}
                isHovered={nextHovered}
                labelSpinDeg={spoolRender.spinDeg}
                scrollChargeProgress={spoolRender.charge}
                baseTilt3D={{
                  x: 18 - spoolRender.charge * 4,
                  y: -6 + spoolRender.leanDeg,
                  z: 0,
                }}
                sizePx={410}
              />
            </button>
          </div>
        </section>
      )}
      <ConfirmDialog
        isOpen={memberToRemoveIdx !== null}
        title="Remove Team Member?"
        description={
          memberToRemoveIdx !== null
            ? `Remove ${coMembers[memberToRemoveIdx]?.full_name?.trim() || `Member ${memberToRemoveIdx + 2}`} from the ${teamName.trim() || 'team'} registration roster?`
            : ''
        }
        confirmLabel="Remove Member"
        variant="danger"
        onConfirm={() => {
          if (memberToRemoveIdx !== null) {
            setCoMembers((prev) => prev.filter((_, i) => i !== memberToRemoveIdx));
            setMemberToRemoveIdx(null);
            setFieldErrors({});
          }
        }}
        onCancel={() => setMemberToRemoveIdx(null)}
      />
    </motion.div>
  );
};
