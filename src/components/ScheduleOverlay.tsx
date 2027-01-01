import React from 'react';
import { motion } from 'framer-motion';
import { ArrowUpRight, Clock, X } from 'lucide-react';
import type { FestivalEvent, ScheduleResponse } from '../types/api';

interface ScheduleOverlayProps {
  events: FestivalEvent[];
  schedule: ScheduleResponse | null;
  onClose: () => void;
  onJumpToEvent: (index: number) => void;
}

export const ScheduleOverlay: React.FC<ScheduleOverlayProps> = ({
  events,
  schedule,
  onClose,
  onJumpToEvent,
}) => {
  const scheduled = schedule?.scheduled || events.filter((e) => e.is_schedule_published && e.day !== 'UNSCHEDULED');
  const pending = schedule?.pending_confirmation || events.filter((e) => !e.is_schedule_published || e.day === 'UNSCHEDULED');

  const days: Array<{ key: 'DAY_1' | 'DAY_2'; label: string }> = [
    { key: 'DAY_1', label: 'Day 01 · Jan 22, 2027' },
    { key: 'DAY_2', label: 'Day 02 · Jan 23, 2027' },
  ];

  const findIndexBySlug = (slug: string) => events.findIndex((e) => e.slug === slug);

  return (
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: 0.3, ease: [0.32, 0.72, 0, 1] }}
      className="fixed inset-0 z-40 overflow-y-auto bg-[#F3F2EE]/96 backdrop-blur-sm pt-14 pb-24 px-4 sm:px-8 swiss-scroll"
    >
      <div className="mx-auto max-w-4xl pt-4">
        <div className="flex items-end justify-between gap-3 border-b border-[#111111] pb-4">
          <div className="min-w-0">
            <p className="font-eyebrow text-[#111111]/65 mb-1">
              FILM CLUB REC · RAJALAKSHMI ENGINEERING COLLEGE
            </p>
            <h2 className="font-serif-display text-[36px] sm:text-[46px] uppercase text-[#111111]">
              FESTIVAL SCHEDULE ’27
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="inline-flex shrink-0 whitespace-nowrap items-center gap-1.5 border border-[#111111] px-3 py-1.5 text-[11px] font-medium text-[#111111] hover:bg-[#111111] hover:text-[#F3F2EE] transition-colors cursor-pointer"
          >
            <X className="h-3.5 w-3.5" />
            <span>Back to Stage</span>
          </button>
        </div>

        <div className="mt-8 grid gap-10">
          {days.map((day) => {
            const dayEvents = scheduled.filter((ev) => ev.day === day.key);
            if (dayEvents.length === 0) return null;

            return (
              <section key={day.key}>
                <div className="flex items-center justify-between border-b border-[#111111]/40 pb-2 mb-1">
                  <h3 className="font-eyebrow text-[#111111]">{day.label}</h3>
                  <span className="font-eyebrow text-[#111111]/55">
                    {dayEvents.length} CONFIRMED SESSIONS
                  </span>
                </div>

                <div className="divide-y divide-[#111111]/20 border-b border-[#111111]/40">
                  {dayEvents.map((ev) => {
                    const idx = findIndexBySlug(ev.slug);
                    const feeUnit = ev.registration_mode === 'INDIVIDUAL' ? 'participant' : 'team';
                    return (
                      <div
                        key={ev.id}
                        className="group flex flex-col sm:flex-row sm:items-center justify-between gap-3 py-4 transition-colors hover:bg-[#111111]/[0.03] px-2 -mx-2"
                      >
                        <div className="flex items-start gap-4">
                          <span className="font-mono text-[11px] text-[#111111]/50 pt-1">
                            {String(idx + 1).padStart(2, '0')}
                          </span>
                          <div>
                            <div className="flex flex-wrap items-baseline gap-2.5">
                              <h4 className="font-serif-display text-[26px] uppercase text-[#111111]">
                                {ev.official_name}
                              </h4>
                              <span className="font-eyebrow text-[#891A20]">{ev.category}</span>
                            </div>
                            <p className="mt-0.5 text-[12px] text-[#111111]/70">
                              {ev.time_slot_label || 'Time TBA'} ·{' '}
                              <span className="font-medium text-[#111111]">{ev.venue || 'Venue TBA'}</span> ·{' '}
                              ₹{ev.fee_rupees}/{feeUnit}
                            </p>
                          </div>
                        </div>

                        <div className="flex items-center gap-2 pl-7 sm:pl-0 shrink-0">
                          {idx >= 0 && (
                            <button
                              type="button"
                              onClick={() => onJumpToEvent(idx)}
                              className="inline-flex items-center gap-1 border border-[#111111] bg-[#111111] px-2.5 py-1 text-[11px] font-medium text-[#F3F2EE] hover:bg-[#891A20] hover:border-[#891A20] transition-colors cursor-pointer"
                            >
                              <span>Inspect Disc</span>
                              <ArrowUpRight className="h-3 w-3" />
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </section>
            );
          })}

          {pending.length > 0 && (
            <section>
              <div className="flex items-center justify-between border-b border-[#111111]/40 pb-2 mb-1">
                <h3 className="font-eyebrow text-[#891A20] flex items-center gap-1.5">
                  <Clock className="h-3 w-3" />
                  <span>PENDING ORGANIZER CONFIRMATION</span>
                </h3>
                <span className="font-eyebrow text-[#111111]/55">
                  {pending.length} UNPUBLISHED SLOTS
                </span>
              </div>
              <div className="divide-y divide-[#111111]/20 border-b border-[#111111]/40">
                {pending.map((ev) => {
                  const idx = findIndexBySlug(ev.slug);
                  return (
                    <div
                      key={ev.id}
                      className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 py-3.5 px-2 -mx-2"
                    >
                      <div>
                        <span className="font-serif-display text-[22px] uppercase text-[#111111]">
                          {ev.official_name}
                        </span>
                        <p className="text-[12px] text-[#111111]/65">
                          Time and venue pending final confirmation by Film Club REC organizers.
                        </p>
                      </div>
                      {idx >= 0 && (
                        <button
                          type="button"
                          onClick={() => onJumpToEvent(idx)}
                          className="border border-[#111111]/35 px-2.5 py-1 text-[11px] font-medium text-[#111111] hover:border-[#111111] transition-colors cursor-pointer self-start sm:self-center"
                        >
                          Inspect Disc
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
            </section>
          )}
        </div>
      </div>
    </motion.div>
  );
};
