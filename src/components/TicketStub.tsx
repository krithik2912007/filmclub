import React, { useEffect, useState } from 'react';
import QRCode from 'qrcode';
import { Printer, CheckCircle2, ShieldAlert } from 'lucide-react';
import type { BookingRecord, FestivalEvent, TicketStatus } from '../types/api';

export interface ConfirmedTicketPayload {
  bookingRef: string;
  ticketCode: string;
  ticketStatus: TicketStatus;
  event: FestivalEvent;
  entryMode: 'INDIVIDUAL' | 'TEAM';
  teamName?: string;
  leadName: string;
  college: string;
  members: string[];
  issuedAt: string;
  checkedInAt?: string | null;
  qrPayloadToken: string;
}

export function bookingToTicketPayload(booking: BookingRecord): ConfirmedTicketPayload | null {
  if (!booking.ticket) return null;
  const leader = booking.members.find((m) => m.is_leader) ?? booking.members[0];
  return {
    bookingRef: booking.booking_ref,
    ticketCode: booking.ticket.ticket_code,
    ticketStatus: booking.ticket.status,
    event: booking.event,
    entryMode: booking.booking_type,
    teamName: booking.team_name || undefined,
    leadName: leader?.full_name || 'Registrant',
    college: leader?.college || 'Rajalakshmi Engineering College',
    members: booking.members.map(
      (m) =>
        `${m.full_name}${m.is_leader ? ' [TEAM LEADER]' : ''}${m.year_of_study ? ` (${m.year_of_study})` : ''}`
    ),
    issuedAt: new Date(booking.ticket.issued_at).toLocaleString(),
    checkedInAt: booking.ticket.checked_in_at,
    qrPayloadToken: booking.ticket.qr_payload,
  };
}

interface TicketStubProps {
  ticket: ConfirmedTicketPayload;
}

export const TicketStub: React.FC<TicketStubProps> = ({ ticket }) => {
  const {
    bookingRef,
    ticketCode,
    ticketStatus,
    event,
    entryMode,
    teamName,
    leadName,
    college,
    members,
    issuedAt,
    checkedInAt,
    qrPayloadToken,
  } = ticket;

  const [qrSvg, setQrSvg] = useState<string>('');
  const totalCrew = entryMode === 'INDIVIDUAL' ? 1 : Math.max(1, members.length);

  useEffect(() => {
    let active = true;
    QRCode.toString(qrPayloadToken, {
      type: 'svg',
      margin: 3,
      width: 156,
      errorCorrectionLevel: 'M',
      color: {
        dark: '#111111',
        light: '#FFFFFF',
      },
    })
      .then((svg) => {
        if (active) setQrSvg(svg);
      })
      .catch(() => {
        if (active) setQrSvg('');
      });
    return () => {
      active = false;
    };
  }, [qrPayloadToken]);

  const statusBadgeClass =
    ticketStatus === 'ACTIVE'
      ? 'bg-emerald-800 text-[#F3F2EE]'
      : ticketStatus === 'USED'
        ? 'bg-[#111111] text-[#F3F2EE]'
        : 'bg-[#891A20] text-[#F3F2EE]';

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[#111111]">
        <div className="flex items-center gap-2">
          {ticketStatus === 'REVOKED' ? (
            <ShieldAlert className="h-4 w-4 text-[#891A20]" />
          ) : (
            <CheckCircle2 className="h-4 w-4 text-[#891A20]" />
          )}
          <p className="font-eyebrow text-[#111111]">
            {ticketStatus === 'USED'
              ? `CHECKED IN AT GATE${checkedInAt ? ` · ${new Date(checkedInAt).toLocaleString()}` : ''}`
              : ticketStatus === 'REVOKED'
                ? 'PASS REVOKED BY ORGANIZER'
                : entryMode === 'TEAM'
                  ? 'ONE QR CODE — ADMITS THE ENTIRE REGISTERED TEAM'
                  : 'PAYMENT VERIFIED · OFFICIAL SINGLE-QR FESTIVAL PASS'}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className={`font-mono text-[10px] font-semibold px-2 py-0.5 uppercase ${statusBadgeClass}`}>
            STATUS: {ticketStatus}
          </span>
          <span className="font-mono text-[11px] font-semibold bg-[#111111] text-[#F3F2EE] px-2 py-0.5">
            {ticketCode}
          </span>
        </div>
      </div>

      <div
        id="printable-ticket-stub"
        className="relative flex flex-col sm:flex-row border border-[#111111] bg-[#F3F2EE] text-[#111111] overflow-hidden"
      >
        <div className="flex-1 p-5 flex flex-col justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#111111]/25 pb-2">
              <span className="font-eyebrow text-[#111111]/70">
                FILM FEST 2027 · FILM CLUB REC
              </span>
              <div className="flex items-center gap-1.5">
                <span className={`font-mono text-[10px] font-semibold px-1.5 py-0.5 uppercase ${statusBadgeClass}`}>
                  {ticketStatus}
                </span>
                <span className="font-mono text-[10px] font-medium bg-[#111111] text-[#F3F2EE] px-1.5 py-0.5">
                  {bookingRef}
                </span>
              </div>
            </div>

            <h3 className="mt-3 font-serif-display text-[32px] leading-none uppercase text-[#111111]">
              {event.official_name}
            </h3>
            <p className="mt-1 font-eyebrow text-[#891A20]">{event.category}</p>

            {entryMode === 'TEAM' && teamName && (
              <div className="mt-3 border border-[#111111] bg-white px-3 py-1.5 inline-flex flex-col">
                <span className="font-eyebrow text-[#891A20] text-[9px]">REGISTERED TEAM</span>
                <span className="font-serif-display text-[20px] uppercase leading-tight text-[#111111]">
                  {teamName}
                </span>
              </div>
            )}
          </div>

          <div className="grid grid-cols-2 gap-x-4 gap-y-2 border-t border-[#111111]/25 pt-3 text-[12px]">
            <div>
              <span className="block font-eyebrow text-[#111111]/55">
                {entryMode === 'TEAM' ? 'TEAM LEADER' : 'PARTICIPANT'}
              </span>
              <span className="font-medium">{leadName}</span>
            </div>
            <div>
              <span className="block font-eyebrow text-[#111111]/55">ADMISSION</span>
              <span className="font-medium uppercase">
                {entryMode} ({totalCrew} {totalCrew === 1 ? 'Delegate' : 'Members'})
              </span>
            </div>
            <div className="col-span-2">
              <span className="block font-eyebrow text-[#111111]/55">INSTITUTION</span>
              <span className="font-medium">{college}</span>
            </div>
            {entryMode === 'TEAM' && members.length > 0 && (
              <div className="col-span-2">
                <span className="block font-eyebrow text-[#111111]/55">
                  REGISTERED CREW · ONE QR ADMITS ALL {totalCrew}
                </span>
                <span className="text-[11.5px] text-[#111111]/85">{members.join(' · ')}</span>
              </div>
            )}
            <div>
              <span className="block font-eyebrow text-[#111111]/55">SCHEDULE</span>
              <span className="font-medium">{event.schedule_display}</span>
            </div>
            <div>
              <span className="block font-eyebrow text-[#111111]/55">ISSUED</span>
              <span className="font-medium">{issuedAt}</span>
            </div>
          </div>
        </div>

        <div className="relative flex sm:flex-col items-center justify-between border-t sm:border-t-0 sm:border-l border-dashed border-[#111111]/60">
          <span className="hidden sm:block -mt-2.5 -ml-[9px] h-4 w-4 rounded-full border border-[#111111] bg-white" />
          <span className="hidden sm:block -mb-2.5 -ml-[9px] h-4 w-4 rounded-full border border-[#111111] bg-white" />
        </div>

        <div className="sm:w-[202px] p-4 flex flex-col justify-between items-center text-center bg-[#EAE8E1] gap-2.5">
          <div className="w-full space-y-1">
            <p className="font-eyebrow text-[#891A20]">
              {entryMode === 'TEAM' ? 'ONE QR · ENTIRE TEAM' : 'ENTRY PASS QR'}
            </p>
            <p className="font-mono text-[10.5px] font-semibold tracking-tight">{ticketCode}</p>
            {entryMode === 'TEAM' && (
              <p className="text-[10px] leading-tight text-[#111111]/75 font-medium">
                ONE QR CODE — ADMITS THE ENTIRE REGISTERED TEAM.
              </p>
            )}
          </div>

          <div
            className="border border-[#111111]/45 bg-white p-1.5"
            dangerouslySetInnerHTML={{ __html: qrSvg }}
            aria-label={`QR Code for ${ticketCode}`}
          />

          <div className="w-full border-t border-[#111111]/25 pt-2">
            <span className="inline-block bg-[#111111] px-2 py-0.5 font-mono text-[10px] tracking-wider text-[#F3F2EE]">
              ADMIT {totalCrew} · {event.code || event.short_name}
            </span>
          </div>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2.5 pt-1">
        <button
          type="button"
          onClick={() => window.print()}
          className="inline-flex items-center gap-1.5 bg-[#111111] px-3.5 py-2 text-[12px] font-medium text-[#F3F2EE] hover:bg-[#891A20] transition-colors cursor-pointer"
        >
          <Printer className="h-3.5 w-3.5" />
          <span>Print / Save PDF Stub</span>
        </button>
      </div>
    </div>
  );
};