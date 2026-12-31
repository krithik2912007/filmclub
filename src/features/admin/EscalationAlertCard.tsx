import React from 'react';
import { AlertCircle, AlertTriangle, ArrowRight, Bell, CheckCircle2, Info } from 'lucide-react';
import type { AdvisoryOperationalWarning, PaymentHealthAlert } from '../../types/api';
import {
  type AdminRouteState,
  type AdminTab,
  getAlertDestination,
  getAlertRefDestination,
} from './adminNavigation';

interface EscalationAlertCardProps {
  alert: PaymentHealthAlert | AdvisoryOperationalWarning;
  currentTab: AdminTab;
  onNavigate: (patch: Partial<AdminRouteState>) => void;
  compact?: boolean;
}

function formatTs(iso?: string | null): string {
  if (!iso) return '—';
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString();
}

function isPaymentAlert(
  alert: PaymentHealthAlert | AdvisoryOperationalWarning
): alert is PaymentHealthAlert {
  return 'last_notified_at' in alert || 'first_detected_at' in alert;
}

export const EscalationAlertCard: React.FC<EscalationAlertCardProps> = ({
  alert,
  currentTab,
  onNavigate,
  compact = false,
}) => {
  const destination = getAlertDestination(alert, currentTab);
  const refs = alert.affected_refs || [];

  const severityStyles: Record<
    PaymentHealthAlert['severity'],
    { border: string; bg: string; text: string; badge: string; Icon: React.FC<{ className?: string }> }
  > = {
    CRITICAL: {
      border: 'border-[#891A20]',
      bg: 'bg-[#891A20]/10',
      text: 'text-[#891A20]',
      badge: 'bg-[#891A20] text-[#F3F2EE]',
      Icon: AlertCircle,
    },
    HIGH: {
      border: 'border-[#111111]',
      bg: 'bg-[#891A20]/5',
      text: 'text-[#891A20]',
      badge: 'bg-[#111111] text-[#F3F2EE]',
      Icon: AlertTriangle,
    },
    WARNING: {
      border: 'border-[#111111]/60',
      bg: 'bg-white',
      text: 'text-[#111111]',
      badge: 'border border-[#111111] bg-[#F3F2EE] text-[#111111]',
      Icon: AlertTriangle,
    },
    INFORMATIONAL: {
      border: 'border-[#111111]/30',
      bg: 'bg-white',
      text: 'text-[#111111]/80',
      badge: 'border border-[#111111]/40 bg-[#F3F2EE] text-[#111111]/75',
      Icon: Info,
    },
  };

  const style = severityStyles[alert.severity] || severityStyles.WARNING;
  const Icon = style.Icon;
  const invState = (alert.investigation_state || 'ACTIVE').toUpperCase();
  const stateLabel =
    invState === 'ACKNOWLEDGED'
      ? 'ACKNOWLEDGED'
      : invState === 'MONITORING'
      ? 'MONITORING'
      : invState === 'ADVISORY'
      ? 'ADVISORY'
      : 'ACTIVE ISSUE';

  return (
    <div
      data-alert-code={alert.code}
      className={`border ${style.border} ${style.bg} ${compact ? 'p-3' : 'p-4'} space-y-2.5`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1 min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] uppercase tracking-wider">
            <span className={`px-2 py-0.5 font-semibold ${style.badge}`}>
              {alert.severity}
            </span>
            <span className="border border-[#111111]/25 bg-[#F3F2EE] px-2 py-0.5 text-[#111111]/75">
              {stateLabel}
            </span>
            <span className="text-[#111111]/60">
              {alert.count} affected
            </span>
            {isPaymentAlert(alert) && typeof alert.oldest_age_minutes === 'number' && (
              <span className="text-[#111111]/60">
                Oldest: {alert.oldest_age_minutes}m
              </span>
            )}
          </div>

          <div className={`flex items-center gap-2 font-serif text-base font-medium ${style.text}`}>
            <Icon className="h-4 w-4 shrink-0" />
            <span>{alert.title}</span>
          </div>

          <p className="font-mono text-[11px] leading-relaxed text-[#111111]/80">
            {alert.detail}
          </p>
        </div>

        <button
          type="button"
          onClick={() => onNavigate(destination.patch)}
          className="inline-flex shrink-0 items-center gap-1.5 border border-[#111111] bg-[#111111] px-3 py-1.5 font-mono text-[10px] uppercase tracking-widest text-[#F3F2EE] hover:bg-[#891A20] hover:border-[#891A20] cursor-pointer"
        >
          <span>{destination.label}</span>
          <ArrowRight className="h-3 w-3" />
        </button>
      </div>

      {isPaymentAlert(alert) && (alert.first_detected_at || alert.latest_occurrence_at || alert.last_notified_at) && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-[#111111]/10 pt-2 font-mono text-[10px] text-[#111111]/60">
          {alert.first_detected_at && (
            <span>First detected: {formatTs(alert.first_detected_at)}</span>
          )}
          {alert.latest_occurrence_at && (
            <span>Latest: {formatTs(alert.latest_occurrence_at)}</span>
          )}
          {alert.last_notified_at && (
            <span className="inline-flex items-center gap-1">
              <Bell className="h-3 w-3" />
              Notified {formatTs(alert.last_notified_at)}
              {alert.last_delivery_status ? ` (${alert.last_delivery_status})` : ''}
            </span>
          )}
        </div>
      )}

      {refs.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 border-t border-[#111111]/10 pt-2">
          <span className="font-mono text-[10px] uppercase tracking-wider text-[#111111]/55 mr-1">
            Inspect ref:
          </span>
          {refs.map((ref) => (
            <button
              key={ref}
              type="button"
              onClick={() => onNavigate(getAlertRefDestination(alert, ref, currentTab))}
              className="inline-flex items-center gap-1 border border-[#111111]/35 bg-[#F3F2EE] px-2 py-0.5 font-mono text-[10px] text-[#111111] hover:border-[#111111] hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
            >
              <span>{ref}</span>
              <ArrowRight className="h-2.5 w-2.5" />
            </button>
          ))}
        </div>
      )}
    </div>
  );
};

export const HealthyAlertBanner: React.FC<{
  title: string;
  detail: string;
}> = ({ title, detail }) => (
  <div className="flex items-start gap-2.5 border border-[#111111]/25 bg-white p-3 font-mono text-xs text-[#111111]/75">
    <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-700 mt-0.5" />
    <div>
      <div className="font-semibold uppercase tracking-wider text-[#111111]">{title}</div>
      <div className="text-[11px] text-[#111111]/65">{detail}</div>
    </div>
  </div>
);
