import React from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { ArrowUpRight } from 'lucide-react';
import type { FestivalEvent, PullQuote } from '../types/api';

interface EditorialChromeProps {
  event: FestivalEvent;
  activeIndex: number;
  totalCount: number;
  onOpenDossier: () => void;
  isSettling?: boolean;
  isZoomingIntoDossier?: boolean;
  isPrimaryHeading?: boolean;
}

const StarRow: React.FC<{ rating: number }> = ({ rating }) => (
  <div className="flex items-center justify-center gap-[3px]" aria-label={`${rating} out of 5 stars`}>
    {[1, 2, 3, 4, 5].map((n) => {
      const isHalf = rating >= n - 0.5 && rating < n;
      const isEmpty = rating < n - 0.5;
      if (isEmpty) return null;
      return (
        <svg
          key={n}
          viewBox="0 0 11 10"
          className="h-[11px] w-[11px] text-[#111111]"
          style={isHalf ? { clipPath: 'inset(0 50% 0 0)', marginRight: '-5px' } : undefined}
        >
          <path
            fill="currentColor"
            d="M5.5 0L6.79 3.63L10.65 3.74L7.59 6.08L8.68 9.76L5.5 7.59L2.32 9.76L3.41 6.08L0.35 3.74L4.21 3.63L5.5 0Z"
          />
        </svg>
      );
    })}
  </div>
);

const QuoteColumn: React.FC<{ quote: PullQuote; delayBase: number; className?: string }> = ({
  quote,
  delayBase,
  className = '',
}) => (
  <div
    className={`flex flex-col items-center text-center gap-2 sm:gap-2.5 max-w-[min(92vw,560px)] bg-[#F3F2EE]/82 backdrop-blur-[6px] border border-[#111111]/10 px-4 py-2 sm:px-6 sm:py-2.5 shadow-[0_6px_24px_rgba(0,0,0,0.06)] [@media(orientation:landscape)_and_(max-height:560px)]:px-3 [@media(orientation:landscape)_and_(max-height:560px)]:py-1.5 ${className}`}
  >
    <motion.div
      initial={{ opacity: 0, scale: 0.88 }}
      animate={{ opacity: 1, scale: 1 }}
      transition={{ duration: 0.28, delay: delayBase, ease: [0.32, 0.72, 0, 1] }}
    >
      <StarRow rating={quote.stars || 5} />
    </motion.div>
    <div className="flex flex-col items-center gap-1">
      <div className="overflow-hidden">
        <motion.p
          initial={{ y: '115%' }}
          animate={{ y: '0%' }}
          transition={{ duration: 0.36, delay: delayBase + 0.04, ease: [0.32, 0.72, 0, 1] }}
          className="font-eyebrow text-[#111111]/85"
        >
          {quote.publication}
        </motion.p>
      </div>
      <div className="font-pullquote text-[14.5px] sm:text-[18px] md:text-[20px] leading-snug text-[#111111] text-balance break-words">
        <span className="block overflow-hidden">
          <motion.span
            initial={{ y: '115%' }}
            animate={{ y: '0%' }}
            transition={{ duration: 0.42, delay: delayBase + 0.08, ease: [0.32, 0.72, 0, 1] }}
            className="block"
          >
            {quote.quoteLine1}
          </motion.span>
        </span>
        {quote.quoteLine2 && (
          <span className="block overflow-hidden">
            <motion.span
              initial={{ y: '115%' }}
              animate={{ y: '0%' }}
              transition={{ duration: 0.42, delay: delayBase + 0.14, ease: [0.32, 0.72, 0, 1] }}
              className="block"
            >
              {quote.quoteLine2}
            </motion.span>
          </span>
        )}
      </div>
    </div>
  </div>
);

export const EditorialChrome: React.FC<EditorialChromeProps> = ({
  event,
  activeIndex,
  totalCount,
  onOpenDossier,
  isSettling = false,
  isZoomingIntoDossier = false,
  isPrimaryHeading = true,
}) => {
  const feeUnit = event.registration_mode === 'INDIVIDUAL' ? 'per participant' : 'per team';
  const feeText = event.fee_paise > 0 ? `₹${event.fee_rupees} ${feeUnit}` : 'Free Entry';
  const unitPlural = event.capacity_unit === 'PARTICIPANTS' ? 'Seats' : 'Bookings';
  const remainingSuffix =
    event.remaining_capacity !== null && event.remaining_capacity !== undefined
      ? ` · ${event.remaining_capacity > 0 ? `${event.remaining_capacity} left` : 'Full'}`
      : '';
  const seatsText =
    event.capacity !== null
      ? `${event.capacity} ${unitPlural}${remainingSuffix}`
      : 'Open / Organiser Cap TBD';

  const rows = [
    { label: 'CATEGORY', value: event.category },
    { label: 'ENTRY & FEE', value: `${event.team_label}\n${feeText}` },
    { label: 'SEATS', value: seatsText },
    {
      label: 'COORDINATORS',
      value: event.coordinators.length ? event.coordinators.join('\n') : 'Film Club REC',
    },
  ];

  const trimmedTagline = (event.tagline || '').trim();
  const quotes: PullQuote[] = trimmedTagline
    ? [
        {
          publication: 'FILM FEST 2027 · REC',
          quoteLine1: `“${trimmedTagline}”`,
          quoteLine2: event.is_registration_open ? 'REGISTRATIONS OPEN' : 'REGISTRATIONS CLOSED',
          stars: 5,
        },
      ]
    : [];

  return (
    <>
      {/* TOP-LEFT STACKED HAIRLINE METADATA ROWS */}
      <motion.aside
        animate={{ opacity: isZoomingIntoDossier ? 0 : 1 }}
        transition={{ duration: 0.22 }}
        className="order-1 pointer-events-auto z-40 w-full md:max-w-[275px] lg:max-w-[300px] px-3 pt-1 sm:px-5 sm:pt-1 [@media(orientation:landscape)_and_(max-height:560px)]:max-w-[248px] [@media(orientation:landscape)_and_(max-height:560px)]:pt-2 [@media(orientation:landscape)_and_(max-height:560px)]:pb-2 [@media(orientation:landscape)_and_(max-height:560px)]:bg-[#F3F2EE]/80 [@media(orientation:landscape)_and_(max-height:560px)]:backdrop-blur-[2px] [@media(orientation:landscape)_and_(max-height:560px)]:rounded-br-md"
      >
        <AnimatePresence mode="popLayout" initial={false}>
          <motion.div
            key={event.slug}
            initial={{ opacity: 1 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0, transition: { duration: 0.14 } }}
            className="flex flex-col gap-2 [@media(orientation:landscape)_and_(max-height:560px)]:gap-1"
          >
            <div className="overflow-hidden">
              {isPrimaryHeading ? (
                <motion.h1
                  initial={{ y: '110%' }}
                  animate={{ y: '0%' }}
                  transition={{ duration: 0.44, ease: [0.32, 0.72, 0, 1] }}
                  className="font-serif-display text-[28px] lg:text-[31px] [@media(orientation:landscape)_and_(max-height:560px)]:text-[20px] [@media(orientation:landscape)_and_(max-height:560px)]:leading-[1.05] uppercase text-[#111111]"
                >
                  {event.official_name}
                </motion.h1>
              ) : (
                <motion.p
                  aria-hidden="true"
                  initial={{ y: '110%' }}
                  animate={{ y: '0%' }}
                  transition={{ duration: 0.44, ease: [0.32, 0.72, 0, 1] }}
                  className="font-serif-display text-[28px] lg:text-[31px] [@media(orientation:landscape)_and_(max-height:560px)]:text-[20px] [@media(orientation:landscape)_and_(max-height:560px)]:leading-[1.05] uppercase text-[#111111]"
                >
                  {event.official_name}
                </motion.p>
              )}
            </div>

            <div className="flex flex-col">
              {rows.map((row, idx) => (
                <div
                  key={row.label}
                  className="relative flex items-start justify-between gap-4 py-[6px] [@media(orientation:landscape)_and_(max-height:560px)]:gap-2 [@media(orientation:landscape)_and_(max-height:560px)]:py-[3px]"
                >
                  <motion.div
                    initial={{ scaleX: 0 }}
                    animate={{ scaleX: 1 }}
                    transition={{
                      duration: 0.46,
                      delay: idx * 0.045,
                      ease: [0.32, 0.72, 0, 1],
                    }}
                    style={{ transformOrigin: 'left' }}
                    className="absolute inset-x-0 top-0 h-[0.5px] bg-[#111111]/75"
                  />
                  <div className="overflow-hidden pt-[2px] shrink-0">
                    <motion.span
                      initial={{ y: '115%' }}
                      animate={{ y: '0%' }}
                      transition={{
                        duration: 0.38,
                        delay: idx * 0.045,
                        ease: [0.32, 0.72, 0, 1],
                      }}
                      className="block font-eyebrow text-[#111111]/85"
                    >
                      {row.label}
                    </motion.span>
                  </div>
                  <div className="overflow-hidden text-right">
                    <motion.span
                      initial={{ y: '115%' }}
                      animate={{ y: '0%' }}
                      transition={{
                        duration: 0.42,
                        delay: idx * 0.05 + 0.03,
                        ease: [0.32, 0.72, 0, 1],
                      }}
                      className="block font-meta-value text-right text-[#111111] whitespace-pre-line"
                    >
                      {row.value}
                    </motion.span>
                  </div>
                </div>
              ))}
              <motion.div
                initial={{ scaleX: 0 }}
                animate={{ scaleX: 1 }}
                transition={{ duration: 0.46, delay: 0.18, ease: [0.32, 0.72, 0, 1] }}
                style={{ transformOrigin: 'left' }}
                className="h-[0.5px] w-full bg-[#111111]/75"
              />
            </div>

            <div className="mt-1.5 flex items-center gap-2">
              <button
                type="button"
                onClick={onOpenDossier}
                className="group inline-flex items-center gap-1.5 border border-[#111111] bg-[#111111] px-3 py-1.5 text-[11px] font-medium tracking-tight text-[#F3F2EE] transition-colors hover:bg-[#891A20] hover:border-[#891A20] cursor-pointer"
              >
                <span>Open Event Dossier</span>
                <ArrowUpRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5" />
              </button>
              <span className="ml-auto font-eyebrow text-[#111111]/50 shrink-0">
                {String(activeIndex + 1).padStart(2, '0')}/{String(totalCount).padStart(2, '0')}
              </span>
            </div>
          </motion.div>
        </AnimatePresence>
      </motion.aside>

      {/* BOTTOM TAGLINE / HERO QUOTE (sourced directly from Event.tagline; hidden when empty) */}
      {quotes.length > 0 && (
        <motion.div
          animate={{ opacity: isZoomingIntoDossier ? 0 : 1 }}
          transition={{ duration: 0.2 }}
          className="order-3 flex pointer-events-none z-40 w-full flex-col items-center justify-end pb-20 md:pb-5 px-4 [@media(orientation:landscape)_and_(max-height:560px)]:pb-2.5 [@media(orientation:landscape)_and_(max-height:560px)]:pt-1 [@media(orientation:landscape)_and_(max-height:560px)]:pl-[230px]"
        >
          <AnimatePresence mode="popLayout" initial={false}>
            {!isSettling && (
              <motion.div
                key={`${event.slug}-tagline`}
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0, transition: { duration: 0.14 } }}
                className="flex flex-col items-center justify-center"
              >
                <QuoteColumn
                  quote={quotes[0]}
                  delayBase={0.02}
                  className="[@media(orientation:landscape)_and_(max-height:560px)]:gap-1 [@media(orientation:landscape)_and_(max-height:560px)]:[&_.font-pullquote]:text-[13px] [@media(orientation:landscape)_and_(max-height:560px)]:[&_.font-pullquote]:leading-tight"
                />
              </motion.div>
            )}
          </AnimatePresence>
        </motion.div>
      )}
    </>
  );
};
