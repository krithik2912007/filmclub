import React, { useCallback, useEffect, useRef, useState } from 'react';
import jsQR from 'jsqr';
import {
  Camera,
  CameraOff,
  CheckCircle2,
  LogOut,
  QrCode,
  RefreshCw,
  ShieldAlert,
  Users,
  X,
} from 'lucide-react';
import type {
  AuthUser,
  CheckInAdmitResponse,
  CheckInLookupResponse,
  CheckInStatsResponse,
  FestivalEvent,
} from '../../types/api';
import {
  admitTicketCheckIn,
  fetchAdminEvents,
  fetchCheckInStats,
  logoutUser,
  lookupTicketCheckIn,
} from '../../lib/api-client';

interface ScannerViewProps {
  currentUser: AuthUser;
  events: FestivalEvent[];
  initialEventSlug?: string;
  onOpenProfile?: () => void;
  onBackToAdmin?: () => void;
  onLogout: () => void;
  onClose: () => void;
}

export const ScannerView: React.FC<ScannerViewProps> = ({
  currentUser,
  events,
  initialEventSlug = '',
  onOpenProfile,
  onBackToAdmin,
  onLogout,
  onClose,
}) => {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const lastScannedRef = useRef<string>('');
  const scanHoldRef = useRef<boolean>(false);

  const formatOutcomeHeading = (outcome: string): string => {
    switch (outcome) {
      case 'ALREADY_USED':
        return 'ALREADY CHECKED IN';
      case 'REVOKED':
        return 'TICKET REVOKED';
      case 'INVALID_EVENT':
        return 'WRONG EVENT / GATE';
      case 'UNKNOWN_TOKEN':
        return 'INVALID OR UNKNOWN TICKET';
      case 'ADMITTED':
        return 'ADMITTED';
      default:
        return outcome.replace(/_/g, ' ');
    }
  };

  const isCoordinatorOnly =
    currentUser.role === 'EVENT_COORDINATOR' &&
    !currentUser.is_superuser &&
    !currentUser.is_staff;

  const [assignedEvents, setAssignedEvents] = useState<FestivalEvent[] | null>(
    isCoordinatorOnly ? null : events
  );
  const availableEvents = isCoordinatorOnly ? assignedEvents ?? [] : events;

  const [selectedEventSlug, setSelectedEventSlug] = useState<string>(initialEventSlug);
  const [cameraActive, setCameraActive] = useState<boolean>(false);
  const [cameraError, setCameraError] = useState<string>('');
  const [manualInput, setManualInput] = useState<string>('');
  const [pendingToken, setPendingToken] = useState<{ qr_payload?: string; ticket_code?: string } | null>(null);
  const [lookupResult, setLookupResult] = useState<CheckInLookupResponse | null>(null);
  const [admitResult, setAdmitResult] = useState<CheckInAdmitResponse | null>(null);
  const [busy, setBusy] = useState<boolean>(false);
  const [error, setError] = useState<string>('');
  const [stats, setStats] = useState<CheckInStatsResponse | null>(null);

  useEffect(() => {
    if (initialEventSlug) {
      setSelectedEventSlug(initialEventSlug);
    }
  }, [initialEventSlug]);

  useEffect(() => {
    if (!isCoordinatorOnly) {
      setAssignedEvents(events);
      return;
    }
    fetchAdminEvents()
      .then((list) => {
        setAssignedEvents(list);
        if (!initialEventSlug && list.length === 1) {
          setSelectedEventSlug(list[0].slug);
        }
      })
      .catch(() => setAssignedEvents([]));
  }, [isCoordinatorOnly, events, initialEventSlug]);

  const loadStats = useCallback(async () => {
    try {
      const data = await fetchCheckInStats();
      setStats(data);
    } catch {
      // Non-fatal stats refresh error
    }
  }, []);

  useEffect(() => {
    loadStats();
  }, [loadStats]);

  const stopCamera = useCallback(() => {
    if (streamRef.current) {
      for (const track of streamRef.current.getTracks()) {
        track.stop();
      }
      streamRef.current = null;
    }
    setCameraActive(false);
  }, []);

  useEffect(() => {
    return () => stopCamera();
  }, [stopCamera]);

  const runLookup = useCallback(
    async (rawText: string) => {
      const trimmed = rawText.trim();
      if (!trimmed) return;
      scanHoldRef.current = true;
      setBusy(true);
      setError('');
      setAdmitResult(null);

      const isQrPayload = trimmed.startsWith('FF27.');
      const payload = isQrPayload
        ? { qr_payload: trimmed, event_slug: selectedEventSlug || undefined }
        : { ticket_code: trimmed, event_slug: selectedEventSlug || undefined };

      setPendingToken(isQrPayload ? { qr_payload: trimmed } : { ticket_code: trimmed });

      try {
        const res = await lookupTicketCheckIn(payload);
        setLookupResult(res);
        await loadStats();
      } catch (err) {
        setLookupResult(null);
        setError(err instanceof Error ? err.message : 'Unable to look up ticket.');
      } finally {
        setBusy(false);
      }
    },
    [selectedEventSlug, loadStats]
  );

  useEffect(() => {
    if (!cameraActive) return;
    let cancelled = false;
    let rafId = 0;

    if (videoRef.current && streamRef.current) {
      videoRef.current.srcObject = streamRef.current;
      videoRef.current.play().catch(() => {
        // Ignore autoplay promise abort if camera stops mid-mount
      });
    }

    const scanLoop = () => {
      if (cancelled) return;
      const video = videoRef.current;
      const canvas = canvasRef.current;
      if (
        !scanHoldRef.current &&
        video &&
        canvas &&
        video.readyState === video.HAVE_ENOUGH_DATA
      ) {
        const width = video.videoWidth;
        const height = video.videoHeight;
        if (width > 0 && height > 0) {
          canvas.width = width;
          canvas.height = height;
          const ctx = canvas.getContext('2d', { willReadFrequently: true });
          if (ctx) {
            ctx.drawImage(video, 0, 0, width, height);
            const imgData = ctx.getImageData(0, 0, width, height);
            const code = jsQR(imgData.data, width, height, { inversionAttempts: 'dontInvert' });
            if (code && code.data && code.data !== lastScannedRef.current) {
              lastScannedRef.current = code.data;
              setManualInput(code.data);
              runLookup(code.data);
            }
          }
        }
      }
      rafId = window.requestAnimationFrame(scanLoop);
    };

    rafId = window.requestAnimationFrame(scanLoop);
    return () => {
      cancelled = true;
      window.cancelAnimationFrame(rafId);
    };
  }, [cameraActive, runLookup]);

  const startCamera = async () => {
    setCameraError('');
    lastScannedRef.current = '';
    scanHoldRef.current = false;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: 'environment' } },
        audio: false,
      });
      streamRef.current = stream;
      setCameraActive(true);
    } catch (err) {
      setCameraError(
        err instanceof Error
          ? `Camera unavailable (${err.message}). Use manual ticket code below.`
          : 'Camera unavailable. Use manual ticket code below.'
      );
      stopCamera();
    }
  };

  const handleManualLookup = (e: React.FormEvent) => {
    e.preventDefault();
    runLookup(manualInput);
  };

  const handleAdmit = async () => {
    if (!pendingToken) return;
    setBusy(true);
    setError('');
    try {
      const res = await admitTicketCheckIn({
        ...pendingToken,
        event_slug: selectedEventSlug || undefined,
      });
      setAdmitResult(res);
      lastScannedRef.current = '';
      await loadStats();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Check-in request failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleResetScan = () => {
    scanHoldRef.current = false;
    lastScannedRef.current = '';
    setManualInput('');
    setPendingToken(null);
    setLookupResult(null);
    setAdmitResult(null);
    setError('');
  };

  return (
    <div className="fixed inset-0 z-40 overflow-y-auto bg-[#F3F2EE] text-[#111111] swiss-scroll pt-10 md:pt-16 pb-24 px-4 sm:px-8">
      <div className="mx-auto max-w-4xl space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[#111111] pb-4">
          <div>
            <p className="font-eyebrow text-[#891A20]">
              {isCoordinatorOnly ? 'COORDINATOR CHECK-IN TERMINAL' : 'GATE CHECK-IN TERMINAL'} ·{' '}
              {onOpenProfile ? (
                <button
                  type="button"
                  onClick={() => {
                    stopCamera();
                    onOpenProfile();
                  }}
                  className="underline decoration-[#891A20]/40 hover:decoration-[#891A20] cursor-pointer"
                  title="Open Profile"
                >
                  {currentUser.full_name || currentUser.email}
                </button>
              ) : (
                currentUser.email
              )}
            </p>
            <h2 className="font-serif-display text-[34px] sm:text-[44px] uppercase leading-none">
              {isCoordinatorOnly ? 'ASSIGNED EVENT SCANNER' : 'VOLUNTEER QR SCANNER'}
            </h2>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            {onBackToAdmin && currentUser.is_operations_staff && (
              <button
                type="button"
                onClick={() => {
                  stopCamera();
                  onBackToAdmin();
                }}
                className="border border-[#111111] bg-[#111111] px-3 py-1.5 text-[11.5px] font-medium text-[#F3F2EE] hover:bg-[#891A20] hover:border-[#891A20] cursor-pointer"
              >
                Back to Admin
              </button>
            )}
            <button
              type="button"
              onClick={loadStats}
              className="border border-[#111111]/35 p-2 hover:border-[#111111] cursor-pointer"
              title="Refresh attendance stats"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={async () => {
                stopCamera();
                await logoutUser();
                onLogout();
                onClose();
              }}
              className="inline-flex items-center gap-1.5 border border-[#111111]/40 px-3 py-1.5 text-[11.5px] font-medium hover:border-[#111111] cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span>Sign Out</span>
            </button>
            <button
              type="button"
              onClick={() => {
                stopCamera();
                onClose();
              }}
              className="inline-flex items-center gap-1.5 border border-[#111111] px-3 py-1.5 text-[11.5px] font-medium hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
            >
              <X className="h-3.5 w-3.5" />
              <span>Back to Stage</span>
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
          <div className="lg:col-span-7 space-y-4">
            <div className="border border-[#111111] bg-white/75 p-4 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex-1 min-w-[200px]">
                  <label className="block font-eyebrow text-[#111111]/65 mb-1">
                    GATE EVENT FILTER
                  </label>
                  <select
                    value={selectedEventSlug}
                    onChange={(e) => {
                      lastScannedRef.current = '';
                      setSelectedEventSlug(e.target.value);
                      setLookupResult(null);
                      setAdmitResult(null);
                    }}
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[12.5px]"
                  >
                    {isCoordinatorOnly ? (
                      availableEvents.length === 0 ? (
                        <option value="">No Assigned Events</option>
                      ) : availableEvents.length > 1 ? (
                        <option value="">All Assigned Events</option>
                      ) : null
                    ) : (
                      <option value="">All Festival Events</option>
                    )}
                    {availableEvents.map((ev) => (
                      <option key={ev.slug} value={ev.slug}>
                        {ev.official_name} ({ev.code || ev.short_name})
                      </option>
                    ))}
                  </select>
                </div>

                <div className="pt-4">
                  <button
                    type="button"
                    disabled={isCoordinatorOnly && assignedEvents !== null && availableEvents.length === 0}
                    onClick={cameraActive ? stopCamera : startCamera}
                    className={`inline-flex items-center gap-1.5 px-4 py-2 text-[12px] font-medium uppercase tracking-wider cursor-pointer disabled:opacity-45 ${
                      cameraActive
                        ? 'bg-[#891A20] text-[#F3F2EE]'
                        : 'bg-[#111111] text-[#F3F2EE] hover:bg-[#891A20]'
                    }`}
                  >
                    {cameraActive ? (
                      <>
                        <CameraOff className="h-3.5 w-3.5" />
                        <span>Stop Camera</span>
                      </>
                    ) : (
                      <>
                        <Camera className="h-3.5 w-3.5" />
                        <span>Start Camera Scan</span>
                      </>
                    )}
                  </button>
                </div>
              </div>

              {cameraError && (
                <p className="border border-[#891A20] bg-[#891A20]/10 px-3 py-2 text-[12px] text-[#891A20]">
                  {cameraError}
                </p>
              )}

              {cameraActive && (
                <div className="relative border border-[#111111] bg-black overflow-hidden">
                  <video ref={videoRef} playsInline muted className="w-full max-h-[280px] object-cover" />
                  <canvas ref={canvasRef} className="hidden" />
                  <div className="pointer-events-none absolute inset-0 border-2 border-dashed border-[#F3F2EE]/45 m-6" />
                </div>
              )}

              <form onSubmit={handleManualLookup} className="flex flex-wrap gap-2">
                <div className="flex-1 min-w-[200px]">
                  <input
                    type="text"
                    value={manualInput}
                    onChange={(e) => setManualInput(e.target.value)}
                    placeholder="Scan QR or enter Ticket Code (FF27-TKT-...) / Ref (FF27-...)"
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 font-mono text-[12px]"
                  />
                </div>
                <button
                  type="submit"
                  disabled={busy || !manualInput.trim()}
                  className="inline-flex items-center gap-1.5 bg-[#111111] px-4 py-2 text-[12px] font-medium text-[#F3F2EE] hover:bg-[#891A20] disabled:opacity-50 cursor-pointer"
                >
                  <QrCode className="h-3.5 w-3.5" />
                  <span>{busy ? 'Checking...' : 'Lookup Pass'}</span>
                </button>
              </form>
            </div>

            {error && (
              <div className="border border-[#891A20] bg-[#891A20]/10 p-4 flex flex-wrap items-center justify-between gap-3 text-[13px] text-[#891A20]">
                <span>{error}</span>
                <button
                  type="button"
                  onClick={handleResetScan}
                  className="border border-[#891A20] px-3 py-1 text-[11px] font-medium uppercase tracking-wider hover:bg-[#891A20] hover:text-[#F3F2EE] cursor-pointer"
                >
                  DISMISS / SCAN NEXT
                </button>
              </div>
            )}

            {admitResult && (
              <div
                className={`border p-5 space-y-3 ${
                  admitResult.admitted
                    ? 'border-[#111111] bg-[#EAE8E1]'
                    : 'border-[#891A20] bg-[#891A20]/10'
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    {admitResult.admitted ? (
                      <CheckCircle2 className="h-5 w-5 text-[#111111]" />
                    ) : (
                      <ShieldAlert className="h-5 w-5 text-[#891A20]" />
                    )}
                    <span className="font-serif-display text-[24px] uppercase leading-none">
                      {formatOutcomeHeading(admitResult.admitted ? 'ADMITTED' : admitResult.outcome)}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={handleResetScan}
                    className="bg-[#111111] px-3.5 py-1.5 text-[11px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
                  >
                    DISMISS / SCAN NEXT
                  </button>
                </div>
                <p className="text-[13px] font-medium">{admitResult.message}</p>
              </div>
            )}

            {lookupResult && (
              <div className="border border-[#111111] bg-white p-5 space-y-4">
                {!lookupResult.found || !lookupResult.ticket ? (
                  <div className="flex flex-wrap items-center justify-between gap-3 text-[#891A20]">
                    <div className="flex items-center gap-2">
                      <ShieldAlert className="h-5 w-5 shrink-0" />
                      <div>
                        <p className="font-serif-display text-[22px] uppercase leading-none">
                          {formatOutcomeHeading(lookupResult.outcome)}
                        </p>
                        <p className="mt-1 text-[13px] font-medium">{lookupResult.message}</p>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={handleResetScan}
                      className="bg-[#111111] px-3.5 py-1.5 text-[11px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
                    >
                      DISMISS / SCAN NEXT
                    </button>
                  </div>
                ) : (
                  <>
                    <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#111111]/20 pb-3">
                      <div>
                        <span className="font-mono text-[11px] bg-[#111111] text-[#F3F2EE] px-2 py-0.5">
                          {lookupResult.ticket.ticket_code} · {lookupResult.ticket.booking_ref}
                        </span>
                        <h3 className="mt-2 font-serif-display text-[28px] uppercase leading-none">
                          {lookupResult.ticket.event_name}
                        </h3>
                        <p className="mt-1 text-[12.5px] text-[#111111]/75">
                          {lookupResult.ticket.lead_name}
                          {lookupResult.ticket.team_name
                            ? ` · Team: ${lookupResult.ticket.team_name}`
                            : ''}
                        </p>
                      </div>
                      <div className="text-right">
                        <span className="inline-flex items-center gap-1 bg-[#891A20] text-[#F3F2EE] px-2.5 py-1 font-mono text-[11px] font-semibold">
                          <Users className="h-3.5 w-3.5" />
                          ADMIT {lookupResult.ticket.admit_count}
                        </span>
                        <p className="mt-1 font-eyebrow text-[#111111]/60">
                          STATUS: {lookupResult.ticket.status}
                        </p>
                      </div>
                    </div>

                    <div className="space-y-1.5">
                      <p className="font-eyebrow text-[#111111]/65">
                        VERIFIED ROSTER ({lookupResult.ticket.college})
                      </p>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                        {lookupResult.ticket.members.map((m, i) => (
                          <div key={i} className="border border-[#111111]/20 bg-[#F3F2EE]/70 px-3 py-2 text-[12px]">
                            <p className="font-medium">
                              {m.full_name} {m.is_leader && <span className="font-mono text-[10px] text-[#891A20]">(LEAD)</span>}
                            </p>
                            <p className="text-[#111111]/65 truncate">
                              {m.phone} · {m.college}
                            </p>
                          </div>
                        ))}
                      </div>
                    </div>

                    {!admitResult && (
                      <div className="border-t border-[#111111]/20 pt-3 space-y-3">
                        {lookupResult.outcome !== 'READY_TO_ADMIT' ? (
                          <div className="border border-[#891A20] bg-[#891A20]/10 p-3.5 flex flex-wrap items-center justify-between gap-3">
                            <div className="space-y-0.5 text-[#891A20]">
                              <div className="flex items-center gap-2">
                                <ShieldAlert className="h-4 w-4 shrink-0" />
                                <span className="font-serif-display text-[22px] uppercase leading-none">
                                  {formatOutcomeHeading(lookupResult.outcome)}
                                </span>
                              </div>
                              <p className="text-[12.5px] font-medium text-[#111111]">
                                {lookupResult.message}
                              </p>
                              {lookupResult.ticket.checked_in_at && (
                                <p className="font-mono text-[11px] text-[#111111]/70">
                                  Admitted at:{' '}
                                  {new Date(lookupResult.ticket.checked_in_at).toLocaleString()}
                                </p>
                              )}
                            </div>
                            <button
                              type="button"
                              onClick={handleResetScan}
                              className="bg-[#111111] px-4 py-2 text-[11.5px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
                            >
                              DISMISS / SCAN NEXT
                            </button>
                          </div>
                        ) : (
                          <div className="flex flex-wrap items-center justify-between gap-3">
                            <span className="text-[12.5px] font-medium text-[#111111]/80">
                              {lookupResult.message}
                            </span>
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                onClick={handleResetScan}
                                className="border border-[#111111]/40 px-3.5 py-2.5 text-[11.5px] font-medium uppercase tracking-wider hover:border-[#111111] cursor-pointer"
                              >
                                Dismiss
                              </button>
                              <button
                                type="button"
                                disabled={busy}
                                onClick={handleAdmit}
                                className="bg-[#891A20] px-5 py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#111111] disabled:opacity-40 cursor-pointer"
                              >
                                {busy
                                  ? 'Admitting...'
                                  : `Admit ${lookupResult.ticket.admit_count} Atomically →`}
                              </button>
                            </div>
                          </div>
                        )}
                      </div>
                    )}
                  </>
                )}
              </div>
            )}
          </div>

          <div className="lg:col-span-5 space-y-4">
            <div className="border border-[#111111] bg-white/65 p-4 space-y-3">
              <p className="font-eyebrow text-[#891A20]">LIVE GATE ATTENDANCE</p>
              {!stats ? (
                <p className="text-[12px] text-[#111111]/60">Loading live stats...</p>
              ) : (
                <div className="space-y-2 max-h-[260px] overflow-y-auto pr-1">
                  {stats.events.map((row) => (
                    <div
                      key={row.slug}
                      className="flex items-center justify-between border-b border-[#111111]/15 pb-1.5 text-[12px]"
                    >
                      <span className="font-medium truncate pr-2">{row.official_name}</span>
                      <span className="font-mono text-[11px] shrink-0">
                        {row.checked_in_tickets}/{row.confirmed_bookings} IN
                        {row.confirmed_participants !== undefined &&
                          ` · ${row.checked_in_participants ?? 0}/${row.confirmed_participants} PPL`}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {stats && stats.recent_logs.length > 0 && (
              <div className="border border-[#111111]/40 bg-white/50 p-4 space-y-2">
                <p className="font-eyebrow text-[#111111]/70">RECENT SCAN LOG</p>
                <div className="space-y-1.5 max-h-[220px] overflow-y-auto pr-1">
                  {stats.recent_logs.map((log) => (
                    <div key={log.id} className="border-b border-[#111111]/10 pb-1 text-[11px]">
                      <div className="flex items-center justify-between font-mono">
                        <span className={log.outcome === 'ADMITTED' ? 'text-[#111111]' : 'text-[#891A20]'}>
                          {log.outcome}
                        </span>
                        <span className="text-[#111111]/55">{log.scanned_ref}</span>
                      </div>
                      <p className="text-[#111111]/70 truncate">{log.details}</p>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};