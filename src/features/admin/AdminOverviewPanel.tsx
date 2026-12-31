import React, { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  ArrowRight,
  Calendar,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import type {
  AdminOpsHealthResponse,
  AuthUser,
  FestivalEvent,
  FinanceSummaryResponse,
  PaymentHealthResponse,
} from '../../types/api';
import {
  fetchAdminOpsHealth,
  fetchFinanceSummary,
  fetchPaymentHealth,
} from '../../lib/api-client';
import {
  type AdminRouteState,
  getOverviewEndpointPlan,
  mergeOverviewHealthData,
} from './adminNavigation';
import { EscalationAlertCard, HealthyAlertBanner } from './EscalationAlertCard';

interface AdminOverviewPanelProps {
  currentUser: AuthUser;
  events: FestivalEvent[];
  onNavigate: (patch: Partial<AdminRouteState>, pushHistory?: boolean) => void;
  onOpenScanner?: (eventSlug?: string) => void;
}

export const AdminOverviewPanel: React.FC<AdminOverviewPanelProps> = ({
  currentUser,
  events,
  onNavigate,
  onOpenScanner,
}) => {
  const [opsHealth, setOpsHealth] = useState<AdminOpsHealthResponse | null>(null);
  const [paymentHealth, setPaymentHealth] = useState<PaymentHealthResponse | null>(null);
  const [finance, setFinance] = useState<FinanceSummaryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const endpointPlan = getOverviewEndpointPlan(currentUser);
  const canViewFinanceHealth = endpointPlan.fetchPaymentHealth;

  const loadOverview = useCallback(async () => {
    const plan = getOverviewEndpointPlan(currentUser);
    setLoading(true);
    setError('');
    try {
      const [finRes, payRes, opsRes] = await Promise.allSettled([
        plan.fetchFinanceSummary ? fetchFinanceSummary() : Promise.resolve(null),
        plan.fetchPaymentHealth ? fetchPaymentHealth() : Promise.resolve(null),
        plan.fetchOpsHealth ? fetchAdminOpsHealth() : Promise.resolve(null),
      ]);

      const failures: string[] = [];
      if (finRes.status === 'fulfilled') {
        setFinance(finRes.value);
      } else {
        setFinance(null);
        failures.push(
          finRes.reason instanceof Error ? finRes.reason.message : 'Finance summary unavailable'
        );
      }

      if (payRes.status === 'fulfilled') {
        setPaymentHealth(payRes.value);
      } else {
        setPaymentHealth(null);
        failures.push(
          payRes.reason instanceof Error ? payRes.reason.message : 'Payment health unavailable'
        );
      }

      if (opsRes.status === 'fulfilled') {
        setOpsHealth(opsRes.value);
      } else {
        setOpsHealth(null);
        failures.push(
          opsRes.reason instanceof Error ? opsRes.reason.message : 'System ops health unavailable'
        );
      }

      if (failures.length > 0) {
        setError(failures.join(' · '));
      }
    } finally {
      setLoading(false);
    }
  }, [currentUser]);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const {
    telemetry,
    infraHealth,
    alerts: allAlerts,
    advisoryWarnings,
  } = mergeOverviewHealthData(paymentHealth, opsHealth);

  const immediateAlerts = allAlerts.filter(
    (a) => a.severity === 'CRITICAL' || a.severity === 'HIGH'
  );
  const warningAlerts = allAlerts.filter(
    (a) => a.severity === 'WARNING' || a.severity === 'INFORMATIONAL'
  );

  // Coordinator-friendly event readiness metrics computed directly from backend events list
  const nearLimitEvents = events.filter(
    (ev) =>
      ev.capacity !== null &&
      typeof ev.remaining_capacity === 'number' &&
      ev.remaining_capacity > 0 &&
      ev.remaining_capacity <= Math.max(1, Math.floor(ev.capacity * 0.15))
  );
  const fullEvents = events.filter(
    (ev) =>
      ev.capacity !== null &&
      typeof ev.remaining_capacity === 'number' &&
      ev.remaining_capacity <= 0
  );
  const unpublishedScheduleEvents = events.filter((ev) => !ev.is_schedule_published);

  if (loading && !finance && !telemetry) {
    return (
      <div className="border border-[#111111] bg-white p-10 text-center font-mono text-xs uppercase tracking-widest text-[#111111]/60">
        Loading operational telemetry &amp; escalation queue...
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 border border-[#111111] bg-white p-5">
        <div>
          <div className="font-mono text-[10px] uppercase tracking-widest text-[#111111]/55">
            FILM FEST 2027 · Operations Centre
          </div>
          <h2 className="font-serif text-2xl text-[#111111] mt-0.5">
            {canViewFinanceHealth
              ? 'Unified Escalation & Readiness Overview'
              : 'Coordinator Operations Overview'}
          </h2>
          <p className="font-mono text-[11px] text-[#111111]/70 mt-1">
            Role: <strong>{currentUser.role}</strong> · Every alert, counter, and warning links directly to its investigation queue.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadOverview()}
          disabled={loading}
          className="inline-flex items-center gap-1.5 border border-[#111111] bg-[#111111] px-3 py-2 font-mono text-[10px] uppercase tracking-widest text-[#F3F2EE] hover:bg-[#891A20] hover:border-[#891A20] cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />
          <span>Refresh Overview</span>
        </button>
      </div>

      {error && (
        <div className="border border-[#891A20] bg-[#891A20]/10 p-4 flex flex-wrap items-center justify-between gap-3 font-mono text-xs text-[#891A20]">
          <span>Partial telemetry warning: {error}</span>
          <button
            type="button"
            onClick={() => void loadOverview()}
            className="border border-[#891A20] px-3 py-1 text-[10px] uppercase hover:bg-[#891A20] hover:text-[#F3F2EE] cursor-pointer"
          >
            Retry
          </button>
        </div>
      )}

      {/* Actionable Top KPIs */}
      {finance && (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <button
            type="button"
            onClick={() =>
              onNavigate({
                adminTab: 'bookings',
                status: 'CONFIRMED',
                eventSlug: '',
                q: '',
                page: 1,
                bookingId: '',
                returnTo: 'overview',
              })
            }
            className="border border-[#111111] bg-white p-4 text-left hover:bg-[#F3F2EE] cursor-pointer transition-colors"
          >
            <div className="font-mono text-[10px] uppercase text-[#111111]/60">
              Confirmed Bookings
            </div>
            <div className="mt-1 font-serif text-2xl">{finance.confirmed_count}</div>
            <div className="mt-1 font-mono text-[10px] text-[#111111]/65 inline-flex items-center gap-1">
              <span>Inspect Confirmed</span>
              <ArrowRight className="h-2.5 w-2.5" />
            </div>
          </button>

          <button
            type="button"
            onClick={() =>
              onNavigate({
                adminTab: 'bookings',
                status: 'PENDING_PAYMENT',
                eventSlug: '',
                q: '',
                page: 1,
                bookingId: '',
                returnTo: 'overview',
              })
            }
            className="border border-[#111111] bg-white p-4 text-left hover:bg-[#F3F2EE] cursor-pointer transition-colors"
          >
            <div className="font-mono text-[10px] uppercase text-[#111111]/60">
              Pending Reservations
            </div>
            <div className="mt-1 font-serif text-2xl">{finance.pending_count}</div>
            <div className="mt-1 font-mono text-[10px] text-[#111111]/65 inline-flex items-center gap-1">
              <span>Inspect Pending</span>
              <ArrowRight className="h-2.5 w-2.5" />
            </div>
          </button>

          <button
            type="button"
            onClick={() =>
              onNavigate({
                adminTab: 'bookings',
                status: 'PAYMENT_UNCERTAIN',
                eventSlug: '',
                q: '',
                page: 1,
                bookingId: '',
                returnTo: 'overview',
              })
            }
            className="border border-[#111111] bg-white p-4 text-left hover:bg-[#F3F2EE] cursor-pointer transition-colors"
          >
            <div className="font-mono text-[10px] uppercase text-[#111111]/60">
              Payment Uncertain
            </div>
            <div className="mt-1 font-serif text-2xl">{finance.uncertain_count}</div>
            <div className="mt-1 font-mono text-[10px] text-[#111111]/65 inline-flex items-center gap-1">
              <span>Inspect Uncertain</span>
              <ArrowRight className="h-2.5 w-2.5" />
            </div>
          </button>

          <button
            type="button"
            onClick={() =>
              onNavigate({
                adminTab: 'bookings',
                status: 'MANUAL_REVIEW_REQUIRED',
                eventSlug: '',
                q: '',
                page: 1,
                bookingId: '',
                returnTo: 'overview',
              })
            }
            className={`border p-4 text-left cursor-pointer transition-colors ${
              finance.manual_review_count > 0
                ? 'border-[#891A20] bg-[#891A20]/10 hover:bg-[#891A20]/15'
                : 'border-[#111111] bg-white hover:bg-[#F3F2EE]'
            }`}
          >
            <div className="font-mono text-[10px] uppercase text-[#891A20]">
              Manual Review Queue
            </div>
            <div
              className={`mt-1 font-serif text-2xl ${
                finance.manual_review_count > 0 ? 'text-[#891A20]' : ''
              }`}
            >
              {finance.manual_review_count}
            </div>
            <div className="mt-1 font-mono text-[10px] text-[#891A20] inline-flex items-center gap-1">
              <span>Investigate Queue</span>
              <ArrowRight className="h-2.5 w-2.5" />
            </div>
          </button>

          {/* Non-actionable financial total stays non-clickable */}
          <div className="border border-[#111111]/40 bg-[#F3F2EE]/50 p-4">
            <div className="font-mono text-[10px] uppercase text-[#111111]/60">
              Confirmed Revenue
            </div>
            <div className="mt-1 font-serif text-2xl">₹{finance.total_revenue_rupees}</div>
            <div className="mt-1 font-mono text-[10px] text-[#111111]/55">
              Aggregate summary metric
            </div>
          </div>
        </div>
      )}

      {/* Finance / Tech / Super Admin: Escalation Queue */}
      {canViewFinanceHealth && (
        <div className="space-y-6">
          {/* 1. Immediate Action */}
          <section className="space-y-3">
            <div className="flex items-center justify-between border-b border-[#111111]/20 pb-1.5">
              <h3 className="font-mono text-xs uppercase tracking-widest font-semibold text-[#891A20]">
                1 · Immediate Action (Critical &amp; High)
              </h3>
              <span className="font-mono text-[10px] text-[#111111]/60">
                {immediateAlerts.length} active
              </span>
            </div>
            {!telemetry ? (
              <div className="border border-[#111111]/25 bg-white p-3 font-mono text-xs text-[#111111]/65">
                Escalation telemetry is currently unavailable.
              </div>
            ) : immediateAlerts.length === 0 ? (
              <HealthyAlertBanner
                title="No Critical or High Escalations"
                detail="No MANUAL_REVIEW_REQUIRED bookings, unprocessed webhooks, overdue authorized captures, or exhausted outbox retries."
              />
            ) : (
              <div className="space-y-3">
                {immediateAlerts.map((alert) => (
                  <EscalationAlertCard
                    key={alert.code}
                    alert={alert}
                    currentTab="overview"
                    onNavigate={(patch) => onNavigate(patch, true)}
                  />
                ))}
              </div>
            )}
          </section>

          {/* 2. Awaiting Investigation & Advisory */}
          <section className="space-y-3">
            <div className="flex items-center justify-between border-b border-[#111111]/20 pb-1.5">
              <h3 className="font-mono text-xs uppercase tracking-widest font-semibold text-[#111111]">
                2 · Awaiting Investigation &amp; Event Readiness Advisory
              </h3>
              <span className="font-mono text-[10px] text-[#111111]/60">
                {warningAlerts.length + advisoryWarnings.length} items
              </span>
            </div>
            {warningAlerts.length === 0 && advisoryWarnings.length === 0 ? (
              <HealthyAlertBanner
                title="No Pending Operational Warnings"
                detail="No stale uncertain bookings, stalled reconciliation runs, capacity shortages, or unassigned events detected."
              />
            ) : (
              <div className="space-y-3">
                {warningAlerts.map((alert) => (
                  <EscalationAlertCard
                    key={alert.code}
                    alert={alert}
                    currentTab="overview"
                    onNavigate={(patch) => onNavigate(patch, true)}
                  />
                ))}
                {advisoryWarnings.map((warn) => (
                  <EscalationAlertCard
                    key={warn.code}
                    alert={warn}
                    currentTab="overview"
                    onNavigate={(patch) => onNavigate(patch, true)}
                  />
                ))}
              </div>
            )}
          </section>

          {/* 3. System Health & Monitored Queues */}
          {telemetry && (
            <section className="grid gap-4 lg:grid-cols-2">
              <div className="border border-[#111111] bg-white p-5 space-y-3">
                <div className="flex items-center justify-between border-b border-[#111111]/15 pb-2">
                  <h3 className="inline-flex items-center gap-2 font-serif text-lg">
                    <Activity className="h-4 w-4" />
                    <span>Being Monitored &amp; Healthy Baselines</span>
                  </h3>
                  <span className="font-mono text-[10px] uppercase text-[#111111]/60">
                    {infraHealth?.status || 'payment ops active'}
                  </span>
                </div>
                <div className="grid gap-2.5 sm:grid-cols-2 font-mono text-[11px]">
                  {infraHealth ? (
                    <>
                      <div className="border border-[#111111]/20 bg-[#F3F2EE]/40 p-2.5">
                        <div className="text-[10px] uppercase text-[#111111]/55">Database</div>
                        <div className="font-semibold">
                          {infraHealth.database?.status || '—'}{' '}
                          {infraHealth.database?.latency_ms !== undefined
                            ? `(${infraHealth.database.latency_ms}ms)`
                            : ''}
                        </div>
                      </div>
                      <div className="border border-[#111111]/20 bg-[#F3F2EE]/40 p-2.5">
                        <div className="text-[10px] uppercase text-[#111111]/55">Shared Cache</div>
                        <div className="font-semibold">
                          {infraHealth.cache?.status || '—'}{' '}
                          {infraHealth.cache?.latency_ms !== undefined
                            ? `(${infraHealth.cache.latency_ms}ms)`
                            : ''}
                        </div>
                      </div>
                    </>
                  ) : (
                    <>
                      <button
                        type="button"
                        onClick={() =>
                          onNavigate({
                            adminTab: 'finance',
                            opsTab: 'authorized',
                            bookingId: '',
                            returnTo: 'overview',
                          })
                        }
                        className="border border-[#111111]/30 p-2.5 text-left hover:bg-[#F3F2EE] cursor-pointer"
                      >
                        <div className="text-[10px] uppercase text-[#111111]/55">
                          Authorized Uncaptured
                        </div>
                        <div className="font-semibold">
                          {telemetry.authorized_payments.count}
                        </div>
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          onNavigate({
                            adminTab: 'finance',
                            opsTab: 'attempts',
                            bookingId: '',
                            returnTo: 'overview',
                          })
                        }
                        className="border border-[#111111]/30 p-2.5 text-left hover:bg-[#F3F2EE] cursor-pointer"
                      >
                        <div className="text-[10px] uppercase text-[#111111]/55">
                          Ambiguous Attempts
                        </div>
                        <div className="font-semibold">
                          {telemetry.ambiguous_order_attempts}
                        </div>
                      </button>
                    </>
                  )}
                  <button
                    type="button"
                    onClick={() =>
                      onNavigate({
                        adminTab: 'finance',
                        opsTab: 'runs',
                        bookingId: '',
                        returnTo: 'overview',
                      })
                    }
                    className="border border-[#111111]/30 p-2.5 text-left hover:bg-[#F3F2EE] cursor-pointer"
                  >
                    <div className="text-[10px] uppercase text-[#111111]/55">
                      Last Clean Reconcile
                    </div>
                    <div className="font-semibold">
                      {telemetry.reconciliation.last_successful_run?.started_at
                        ? new Date(
                            telemetry.reconciliation.last_successful_run.started_at
                          ).toLocaleTimeString()
                        : 'Never'}
                    </div>
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      onNavigate({
                        adminTab: 'finance',
                        opsTab: 'financial',
                        finStatus: 'ACKNOWLEDGED',
                        bookingId: '',
                        returnTo: 'overview',
                      })
                    }
                    className="border border-[#111111]/30 p-2.5 text-left hover:bg-[#F3F2EE] cursor-pointer"
                  >
                    <div className="text-[10px] uppercase text-[#111111]/55">
                      Acknowledged Fin Events
                    </div>
                    <div className="font-semibold">
                      {telemetry.acknowledged_financial_events ?? 0}
                    </div>
                  </button>
                </div>
              </div>

              <div className="border border-[#111111] bg-white p-5 space-y-3">
                <div className="flex items-center justify-between border-b border-[#111111]/15 pb-2">
                  <h3 className="inline-flex items-center gap-2 font-serif text-lg">
                    <ShieldCheck className="h-4 w-4" />
                    <span>Quick Operational Destinations</span>
                  </h3>
                </div>
                <div className="grid gap-2 sm:grid-cols-2 font-mono text-[10px] uppercase tracking-wider">
                  {currentUser.is_event_admin && (
                    <button
                      type="button"
                      onClick={() => onNavigate({ adminTab: 'events', bookingId: '', returnTo: 'overview' })}
                      className="flex items-center justify-between border border-[#111111]/35 p-2.5 hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                    >
                      <span>Event Studio ({events.length})</span>
                      <ArrowRight className="h-3 w-3" />
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => onNavigate({ adminTab: 'finance', bookingId: '', returnTo: 'overview' })}
                    className="flex items-center justify-between border border-[#111111]/35 p-2.5 hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                  >
                    <span>Finance &amp; Reconcile</span>
                    <ArrowRight className="h-3 w-3" />
                  </button>
                  <button
                    type="button"
                    onClick={() => onNavigate({ adminTab: 'outbox', bookingId: '', returnTo: 'overview' })}
                    className="flex items-center justify-between border border-[#111111]/35 p-2.5 hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                  >
                    <span>Email Outbox ({telemetry.outbox.pending} pending)</span>
                    <ArrowRight className="h-3 w-3" />
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      onNavigate({
                        adminTab: 'finance',
                        opsTab: 'webhooks',
                        bookingId: '',
                        returnTo: 'overview',
                      })
                    }
                    className="flex items-center justify-between border border-[#111111]/35 p-2.5 hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                  >
                    <span>Failed Webhooks ({telemetry.failed_webhooks.total_error_or_unprocessed})</span>
                    <ArrowRight className="h-3 w-3" />
                  </button>
                  {currentUser.is_super_or_tech_admin && (
                    <button
                      type="button"
                      onClick={() => onNavigate({ adminTab: 'roles', bookingId: '', returnTo: 'overview' })}
                      className="flex items-center justify-between border border-[#111111]/35 p-2.5 hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                    >
                      <span>Roles &amp; Access</span>
                      <ArrowRight className="h-3 w-3" />
                    </button>
                  )}
                </div>
              </div>
            </section>
          )}
        </div>
      )}

      {/* Coordinator Overview: Scoped Assigned Events + Quick Links */}
      {!canViewFinanceHealth && (
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-3">
            <button
              type="button"
              onClick={() => onNavigate({ adminTab: 'events', returnTo: 'overview' })}
              className="border border-[#111111] bg-white p-4 text-left hover:bg-[#F3F2EE] cursor-pointer"
            >
              <div className="font-mono text-[10px] uppercase text-[#111111]/60">
                Assigned Events
              </div>
              <div className="mt-1 font-serif text-2xl">{events.length}</div>
              <div className="mt-1 font-mono text-[10px] text-[#111111]/65 inline-flex items-center gap-1">
                <span>Open Event Studio</span>
                <ArrowRight className="h-2.5 w-2.5" />
              </div>
            </button>
            <div className="border border-[#111111]/40 bg-white p-4">
              <div className="font-mono text-[10px] uppercase text-[#111111]/60">
                At / Near Capacity
              </div>
              <div className="mt-1 font-serif text-2xl">
                {fullEvents.length + nearLimitEvents.length}
              </div>
              <div className="mt-1 font-mono text-[10px] text-[#111111]/60">
                {fullEvents.length} full · {nearLimitEvents.length} near limit
              </div>
            </div>
            <div className="border border-[#111111]/40 bg-white p-4">
              <div className="font-mono text-[10px] uppercase text-[#111111]/60">
                Unpublished Schedule
              </div>
              <div className="mt-1 font-serif text-2xl">
                {unpublishedScheduleEvents.length}
              </div>
              <div className="mt-1 font-mono text-[10px] text-[#111111]/60">
                Events awaiting schedule visibility
              </div>
            </div>
          </div>

          <div className="border border-[#111111] bg-white p-5 space-y-3">
            <h3 className="inline-flex items-center gap-2 font-serif text-lg border-b border-[#111111]/15 pb-2 w-full">
              <Calendar className="h-4 w-4" />
              <span>Your Assigned Events ({events.length})</span>
            </h3>
            {events.length === 0 ? (
              <div className="font-mono text-xs text-[#111111]/65">
                No events assigned yet. Contact a Super Admin to assign events to your coordinator account.
              </div>
            ) : (
              <div className="space-y-2">
                {events.map((ev) => (
                  <div
                    key={ev.id}
                    className="flex flex-wrap items-center justify-between gap-3 border border-[#111111]/20 bg-[#F3F2EE]/40 p-3 font-mono text-xs"
                  >
                    <div>
                      <div className="font-semibold text-[#111111]">{ev.official_name}</div>
                      <div className="text-[10px] text-[#111111]/65">
                        {ev.is_published ? 'Published' : 'Hidden'} ·{' '}
                        {ev.is_registration_open ? 'Reg Open' : 'Reg Closed'} · Remaining:{' '}
                        {typeof ev.remaining_capacity === 'number'
                          ? ev.remaining_capacity
                          : 'Uncapped'}
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-1.5 text-[10px] uppercase">
                      <button
                        type="button"
                        onClick={() =>
                          onNavigate({ adminTab: 'events', eventSlug: ev.slug, returnTo: 'overview' })
                        }
                        className="border border-[#111111]/40 bg-white px-2.5 py-1 hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                      >
                        Studio
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          onNavigate({
                            adminTab: 'bookings',
                            eventSlug: ev.slug,
                            status: '',
                            q: '',
                            page: 1,
                            returnTo: 'overview',
                          })
                        }
                        className="border border-[#111111]/40 bg-white px-2.5 py-1 hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                      >
                        Bookings
                      </button>
                      {onOpenScanner && (
                        <button
                          type="button"
                          onClick={() => onOpenScanner(ev.slug)}
                          className="border border-[#111111] bg-[#111111] px-2.5 py-1 text-[#F3F2EE] hover:bg-[#891A20] hover:border-[#891A20] cursor-pointer"
                        >
                          Scanner
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
