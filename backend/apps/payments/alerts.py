import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import DatabaseError, connections, transaction
from django.db.models import F
from django.utils import timezone

from apps.audit.services import log_audit_event
from apps.notifications.services import _send_via_provider, ops_alert_allowlist_bypass
from common.observability import sanitize_log_text
from .models import OpsAlertState
from .ops import build_payment_ops_telemetry

logger = logging.getLogger('filmfest.payments.ops_alerts')

OPS_ALERT_CHECK_ADVISORY_LOCK_KEY = 2027012203
SEVERITY_RANK = {
    'WARNING': 1,
    'HIGH': 2,
    'CRITICAL': 3,
}

_DB_OUTAGE_FILE_MUTEX = threading.Lock()


def _recipient_hash(email: str) -> str:
    normalized = (email or '').strip().lower()
    return hashlib.sha256(f'ff27-ops-recipient-v1:{normalized}'.encode('utf-8')).hexdigest()[:24]


def _sanitize_error_no_pii(text: str, recipients: list[str]) -> str:
    cleaned = text or ''
    for rec in recipients:
        if rec:
            cleaned = cleaned.replace(rec, f'[rec:{_recipient_hash(rec)[:8]}]')
            cleaned = cleaned.replace(rec.upper(), f'[rec:{_recipient_hash(rec)[:8]}]')
    return sanitize_log_text(cleaned)[:255]


def _safe_admin_dashboard_url() -> str:
    base = (getattr(settings, 'FRONTEND_URL', 'http://localhost:5173') or 'http://localhost:5173').strip().rstrip('/')
    return f'{base}/'


def _build_pii_free_alert_email(
    *,
    alerts_to_notify: list[dict[str, Any]],
    timestamp_iso: str,
) -> tuple[str, str]:
    brand = (getattr(settings, 'APP_DISPLAY_NAME', 'FILM FEST 2027') or 'FILM FEST 2027').strip()
    highest = max(alerts_to_notify, key=lambda a: SEVERITY_RANK.get(a['severity'], 1))['severity']
    codes_label = ', '.join(a['code'] for a in alerts_to_notify[:4])
    if len(alerts_to_notify) > 4:
        codes_label += f' (+{len(alerts_to_notify) - 4} more)'

    subject = sanitize_log_text(f'[{brand}] OPS ALERT ({highest}): {codes_label}')[:180]
    dashboard_url = _safe_admin_dashboard_url()

    lines = [
        f'{brand} — Operational Alert Summary',
        f'Timestamp: {timestamp_iso}',
        f'Admin Dashboard URL: {dashboard_url}',
        '',
        'Triggered Alerts:',
    ]
    for a in alerts_to_notify:
        age = a.get('oldest_age_minutes')
        age_str = f'{age} min' if age is not None else 'N/A'
        lines.append(
            f"- Code: {a['code']} | Severity: {a['severity']} | Count: {int(a.get('count') or 0)} | Oldest Age: {age_str}"
        )
    lines.append('')
    lines.append('No participant PII, payment IDs, order IDs, or credentials are included in this notice.')
    body = sanitize_log_text('\n'.join(lines))
    return subject, body


def _get_alert_recipients() -> list[str]:
    raw = getattr(settings, 'OPS_ALERT_EMAILS', []) or []
    seen: list[str] = []
    for item in raw:
        clean = str(item or '').strip().lower()
        if clean and '@' in clean and clean not in seen:
            seen.append(clean)
    return seen


def _db_outage_state_path() -> Path:
    configured = (getattr(settings, 'OPS_DB_ALERT_STATE_FILE', '') or '').strip()
    if configured:
        return Path(configured)
    brand_tag = hashlib.sha256(
        (getattr(settings, 'APP_DISPLAY_NAME', 'FILM FEST 2027') or 'FILM FEST 2027').encode('utf-8')
    ).hexdigest()[:12]
    return Path(tempfile.gettempdir()) / f'filmfest_db_outage_state_{brand_tag}.json'


def _clear_db_outage_marker() -> None:
    path = _db_outage_state_path()
    try:
        with _DB_OUTAGE_FILE_MUTEX:
            if path.exists():
                path.unlink()
    except OSError:
        pass


def _handle_db_outage_alert(
    *,
    recipients: list[str],
    effective_cooldown: int,
    now: datetime,
    now_iso: str,
    dry_run: bool,
) -> dict[str, Any]:
    """
    Deduplicate DATABASE_UNAVAILABLE notices during PostgreSQL outages using a shared, PII-free
    lock-guarded temp state file so cron retries do not trigger email storms.
    Note: Container restarts reset ephemeral temp storage; pair with external /api/health/ uptime monitoring.
    """
    if dry_run:
        return {
            'status': 'db_unavailable',
            'checked_at': now_iso,
            'active_alert_codes': ['DATABASE_UNAVAILABLE'],
            'triggered_codes': ['DATABASE_UNAVAILABLE'] if recipients else [],
            'suppressed_codes': [],
            'resolved_codes': [],
            'sent': False,
            'delivery_status': 'dry_run',
            'skipped_overlap': False,
            'recipients_attempted': 0,
            'recipients_sent': 0,
            'recipients_failed': 0,
        }

    if not recipients:
        return {
            'status': 'db_unavailable',
            'checked_at': now_iso,
            'active_alert_codes': ['DATABASE_UNAVAILABLE'],
            'triggered_codes': ['DATABASE_UNAVAILABLE'],
            'suppressed_codes': [],
            'resolved_codes': [],
            'sent': False,
            'delivery_status': 'db_unavailable_no_config',
            'skipped_overlap': False,
            'recipients_attempted': 0,
            'recipients_sent': 0,
            'recipients_failed': 0,
        }

    state_path = _db_outage_state_path()
    lock_path = Path(f'{state_path}.lock')
    sent_count = 0
    failed_count = 0
    delivery_status = 'db_unavailable_suppressed_cooldown'

    with _DB_OUTAGE_FILE_MUTEX:
        lock_fh = None
        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            lock_fh = open(lock_path, 'a+b')
            # Acquire non-blocking/bounded exclusive OS lock across Gunicorn workers / CLI processes
            acquired_os_lock = False
            for _ in range(25):
                try:
                    if os.name == 'nt':
                        import msvcrt

                        lock_fh.seek(0)
                        msvcrt.locking(lock_fh.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired_os_lock = True
                    break
                except OSError:
                    time.sleep(0.05)

            if not acquired_os_lock:
                return {
                    'status': 'db_unavailable',
                    'checked_at': now_iso,
                    'active_alert_codes': ['DATABASE_UNAVAILABLE'],
                    'triggered_codes': [],
                    'suppressed_codes': ['DATABASE_UNAVAILABLE'],
                    'resolved_codes': [],
                    'sent': False,
                    'delivery_status': 'skipped_overlap',
                    'skipped_overlap': True,
                    'recipients_attempted': 0,
                    'recipients_sent': 0,
                    'recipients_failed': 0,
                }

            prior_state: dict[str, Any] = {}
            if state_path.exists():
                try:
                    prior_state = json.loads(state_path.read_text(encoding='utf-8') or '{}')
                except (OSError, ValueError):
                    prior_state = {}

            cooldown_raw = prior_state.get('cooldown_until')
            cooldown_dt: datetime | None = None
            if isinstance(cooldown_raw, str) and cooldown_raw:
                try:
                    cooldown_dt = datetime.fromisoformat(cooldown_raw)
                except ValueError:
                    cooldown_dt = None

            current_hashes = {_recipient_hash(r): r for r in recipients}
            current_hash_set = set(current_hashes.keys())
            episode_delivered = [
                h
                for h in (prior_state.get('delivered_recipient_hashes') or [])
                if isinstance(h, str) and h in current_hash_set
            ]

            cooldown_active = cooldown_dt is not None and now < cooldown_dt
            if cooldown_dt is not None and not cooldown_active:
                episode_delivered = []

            pending_recipients = [
                rec for h, rec in current_hashes.items() if h not in set(episode_delivered)
            ]

            if not pending_recipients:
                try:
                    tmp_path = Path(f'{state_path}.tmp.{os.getpid()}')
                    tmp_path.write_text(
                        json.dumps(
                            {
                                'cooldown_until': (
                                    cooldown_dt or (now + timedelta(minutes=effective_cooldown))
                                ).isoformat(),
                                'delivered_recipient_hashes': episode_delivered,
                                'updated_at': now_iso,
                            }
                        ),
                        encoding='utf-8',
                    )
                    os.replace(tmp_path, state_path)
                except OSError:
                    pass
                return {
                    'status': 'db_unavailable',
                    'checked_at': now_iso,
                    'active_alert_codes': ['DATABASE_UNAVAILABLE'],
                    'triggered_codes': [],
                    'suppressed_codes': ['DATABASE_UNAVAILABLE'],
                    'resolved_codes': [],
                    'sent': False,
                    'delivery_status': 'db_unavailable_suppressed_cooldown',
                    'skipped_overlap': False,
                    'recipients_attempted': 0,
                    'recipients_sent': 0,
                    'recipients_failed': 0,
                }

            subj, body = _build_pii_free_alert_email(
                alerts_to_notify=[
                    {
                        'code': 'DATABASE_UNAVAILABLE',
                        'severity': 'CRITICAL',
                        'count': 1,
                        'oldest_age_minutes': 0.0,
                    }
                ],
                timestamp_iso=now_iso,
            )

            delivered_set = set(episode_delivered)
            for rec in pending_recipients:
                try:
                    _send_via_provider(recipient_email=rec, subject=subj, body_text=body)
                    delivered_set.add(_recipient_hash(rec))
                    sent_count += 1
                except Exception as mail_exc:
                    failed_count += 1
                    logger.warning(
                        'Failed sending best-effort DB unavailable ops alert.',
                        extra={
                            'event': 'ops_alert_delivery_failed',
                            'error_type': type(mail_exc).__name__,
                        },
                    )

            updated_hashes = [h for h in current_hashes if h in delivered_set]
            all_covered = len(updated_hashes) == len(current_hashes)
            next_cooldown = (
                (now + timedelta(minutes=effective_cooldown)).isoformat()
                if all_covered
                else None
            )
            try:
                tmp_path = Path(f'{state_path}.tmp.{os.getpid()}')
                tmp_path.write_text(
                    json.dumps(
                        {
                            'cooldown_until': next_cooldown,
                            'delivered_recipient_hashes': updated_hashes,
                            'updated_at': now_iso,
                        }
                    ),
                    encoding='utf-8',
                )
                os.replace(tmp_path, state_path)
            except OSError:
                pass

            if sent_count > 0 and failed_count == 0:
                delivery_status = 'db_unavailable_notified'
            elif sent_count > 0:
                delivery_status = 'db_unavailable_partial'
            else:
                delivery_status = 'db_unavailable_delivery_failed'
        finally:
            if lock_fh is not None:
                try:
                    if os.name == 'nt':
                        import msvcrt

                        lock_fh.seek(0)
                        msvcrt.locking(lock_fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
                try:
                    lock_fh.close()
                except OSError:
                    pass

    return {
        'status': 'db_unavailable',
        'checked_at': now_iso,
        'active_alert_codes': ['DATABASE_UNAVAILABLE'],
        'triggered_codes': ['DATABASE_UNAVAILABLE'] if sent_count or failed_count else [],
        'suppressed_codes': [] if sent_count or failed_count else ['DATABASE_UNAVAILABLE'],
        'resolved_codes': [],
        'sent': sent_count > 0,
        'delivery_status': delivery_status,
        'skipped_overlap': False,
        'recipients_attempted': sent_count + failed_count,
        'recipients_sent': sent_count,
        'recipients_failed': failed_count,
    }


def run_ops_alert_check(
    *,
    cooldown_minutes: int | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """
    Independently evaluate operational payment health telemetry, track alert resolution and
    per-recipient PII-free delivery/cooldown state in PostgreSQL, and deliver alerts outside DB locks.
    Never uses EmailOutbox so outbox exhaustion cannot block ops notifications, deduplicates DB outage
    notifications across workers, and never affects payment processing.
    """
    now = timezone.now()
    now_iso = now.isoformat()
    effective_cooldown = (
        max(1, int(cooldown_minutes))
        if cooldown_minutes is not None
        else max(1, int(getattr(settings, 'OPS_ALERT_COOLDOWN_MINUTES', 30)))
    )

    recipients = _get_alert_recipients()
    current_hashes = {_recipient_hash(r): r for r in recipients}
    current_hash_set = set(current_hashes.keys())

    conn = connections['default']
    lock_acquired = False

    try:
        try:
            if conn.vendor == 'postgresql':
                conn.ensure_connection()
                with conn.cursor() as cursor:
                    cursor.execute('SELECT pg_try_advisory_lock(%s);', [OPS_ALERT_CHECK_ADVISORY_LOCK_KEY])
                    row = cursor.fetchone()
                    lock_acquired = bool(row and row[0])
                if not lock_acquired:
                    return {
                        'status': 'skipped_overlap',
                        'checked_at': now_iso,
                        'active_alert_codes': [],
                        'triggered_codes': [],
                        'suppressed_codes': [],
                        'resolved_codes': [],
                        'sent': False,
                        'delivery_status': 'skipped_overlap',
                        'skipped_overlap': True,
                        'recipients_attempted': 0,
                        'recipients_sent': 0,
                        'recipients_failed': 0,
                    }

            telemetry = build_payment_ops_telemetry(now=now)
            active_alerts: list[dict[str, Any]] = list(telemetry.get('alerts') or [])
            active_by_code = {a['code']: a for a in active_alerts}

            triggered_alerts: list[dict[str, Any]] = []
            suppressed_codes: list[str] = []
            resolved_codes: list[str] = []
            recipient_alert_map: dict[str, list[dict[str, Any]]] = defaultdict(list)

            with transaction.atomic():
                existing_states = {
                    s.alert_code: s
                    for s in OpsAlertState.objects.select_for_update().all()
                }

                # 1. Mark resolved alerts cleanly so future recurrences notify all recipients immediately
                for code, state in existing_states.items():
                    if state.is_active and code not in active_by_code:
                        state.is_active = False
                        state.resolved_at = now
                        state.last_severity = ''
                        state.last_count = 0
                        state.last_oldest_age_minutes = None
                        state.cooldown_until = None
                        state.delivered_recipient_hashes = []
                        state.last_delivery_status = OpsAlertState.DeliveryStatus.RESOLVED
                        state.last_delivery_error = ''
                        state.save(
                            update_fields=[
                                'is_active',
                                'resolved_at',
                                'last_severity',
                                'last_count',
                                'last_oldest_age_minutes',
                                'cooldown_until',
                                'delivered_recipient_hashes',
                                'last_delivery_status',
                                'last_delivery_error',
                                'updated_at',
                            ]
                        )
                        resolved_codes.append(code)

                # 2. Evaluate active alerts & per-recipient delivery plan
                for alert in active_alerts:
                    code = alert['code']
                    severity = alert['severity']
                    count = int(alert.get('count') or 0)
                    oldest_age = alert.get('oldest_age_minutes')

                    state = existing_states.get(code)
                    if state is None:
                        state = OpsAlertState.objects.create(alert_code=code)
                        state = OpsAlertState.objects.select_for_update().get(pk=state.pk)

                    was_active = bool(state.is_active)
                    prev_rank = SEVERITY_RANK.get(state.last_severity, 0)
                    new_rank = SEVERITY_RANK.get(severity, 1)
                    escalated = was_active and new_rank > prev_rank
                    cooldown_elapsed = was_active and state.cooldown_until is not None and now >= state.cooldown_until

                    if (not was_active) or escalated or cooldown_elapsed:
                        episode_delivered: list[str] = []
                        state.cooldown_until = None
                    else:
                        episode_delivered = [
                            h
                            for h in (state.delivered_recipient_hashes or [])
                            if isinstance(h, str) and h in current_hash_set
                        ]

                    delivered_set = set(episode_delivered)
                    missing_recipients = [
                        rec for h, rec in current_hashes.items() if h not in delivered_set
                    ]

                    state.is_active = True
                    state.resolved_at = None
                    state.first_detected_at = state.first_detected_at or now
                    state.last_count = count
                    state.last_oldest_age_minutes = oldest_age

                    if not recipients:
                        triggered_alerts.append(alert)
                        state.delivered_recipient_hashes = []
                    elif missing_recipients:
                        triggered_alerts.append(alert)
                        if not dry_run:
                            state.delivered_recipient_hashes = episode_delivered
                        for rec in missing_recipients:
                            recipient_alert_map[rec].append(alert)
                    else:
                        suppressed_codes.append(code)
                        if not dry_run:
                            state.delivered_recipient_hashes = episode_delivered
                            if state.last_delivery_status in (
                                OpsAlertState.DeliveryStatus.PARTIAL,
                                OpsAlertState.DeliveryStatus.FAILED,
                            ):
                                state.last_delivery_status = OpsAlertState.DeliveryStatus.SENT
                                state.last_delivery_error = ''
                                state.cooldown_until = state.cooldown_until or (
                                    now + timedelta(minutes=effective_cooldown)
                                )
                                state.last_severity = severity
                            elif state.last_delivery_status == OpsAlertState.DeliveryStatus.SENT:
                                state.last_delivery_status = OpsAlertState.DeliveryStatus.COOLDOWN

                    state.save(
                        update_fields=[
                            'is_active',
                            'resolved_at',
                            'first_detected_at',
                            'last_count',
                            'last_oldest_age_minutes',
                            'cooldown_until',
                            'delivered_recipient_hashes',
                            'last_delivery_status',
                            'last_delivery_error',
                            'last_severity',
                            'updated_at',
                        ]
                    )

            # PostgreSQL is healthy: reset any stale DB-outage dedupe marker
            _clear_db_outage_marker()

        except DatabaseError as exc:
            logger.warning(
                'Ops alert check encountered database unavailability.',
                extra={
                    'event': 'ops_alert_db_unavailable',
                    'error_type': type(exc).__name__,
                },
            )
            return _handle_db_outage_alert(
                recipients=recipients,
                effective_cooldown=effective_cooldown,
                now=now,
                now_iso=now_iso,
                dry_run=dry_run,
            )

        triggered_codes = [a['code'] for a in triggered_alerts]

        if not triggered_alerts:
            return {
                'status': 'ok',
                'checked_at': now_iso,
                'active_alert_codes': [a['code'] for a in active_alerts],
                'triggered_codes': [],
                'suppressed_codes': suppressed_codes,
                'resolved_codes': resolved_codes,
                'sent': False,
                'delivery_status': 'no_new_alerts',
                'skipped_overlap': False,
                'recipients_attempted': 0,
                'recipients_sent': 0,
                'recipients_failed': 0,
            }

        if dry_run:
            return {
                'status': 'dry_run',
                'checked_at': now_iso,
                'active_alert_codes': [a['code'] for a in active_alerts],
                'triggered_codes': triggered_codes,
                'suppressed_codes': suppressed_codes,
                'resolved_codes': resolved_codes,
                'sent': False,
                'delivery_status': 'dry_run',
                'skipped_overlap': False,
                'recipients_attempted': 0,
                'recipients_sent': 0,
                'recipients_failed': 0,
            }

        if not recipients:
            try:
                with transaction.atomic():
                    OpsAlertState.objects.filter(alert_code__in=triggered_codes).update(
                        last_attempt_at=now,
                        last_delivery_status=OpsAlertState.DeliveryStatus.SKIPPED_NO_CONFIG,
                        last_delivery_error='OPS_ALERT_EMAILS is not configured.',
                        delivery_attempts=F('delivery_attempts') + 1,
                        updated_at=now,
                    )
                    log_audit_event(
                        actor=None,
                        action='OPS_ALERT_SKIPPED_NO_CONFIG',
                        target_type='OpsAlertState',
                        target_id=','.join(triggered_codes)[:120],
                        reason='Active alerts detected but OPS_ALERT_EMAILS is unset.',
                        metadata={'codes': triggered_codes, 'count': len(triggered_codes)},
                    )
            except Exception as db_exc:
                logger.warning(
                    'Failed recording skipped ops alert config state.',
                    extra={'event': 'ops_alert_state_error', 'error_type': type(db_exc).__name__},
                )
            return {
                'status': 'skipped_no_config',
                'checked_at': now_iso,
                'active_alert_codes': [a['code'] for a in active_alerts],
                'triggered_codes': triggered_codes,
                'suppressed_codes': suppressed_codes,
                'resolved_codes': resolved_codes,
                'sent': False,
                'delivery_status': 'skipped_no_config',
                'skipped_overlap': False,
                'recipients_attempted': 0,
                'recipients_sent': 0,
                'recipients_failed': 0,
            }

        newly_delivered_by_code: dict[str, set[str]] = defaultdict(set)
        send_errors: list[str] = []
        sent_recipients_count = 0
        failed_recipients_count = 0
        pending_recipient_list = [r for r in recipients if recipient_alert_map.get(r)]

        try:
            for rec in pending_recipient_list:
                alerts_for_rec = recipient_alert_map[rec]
                subject, body = _build_pii_free_alert_email(
                    alerts_to_notify=alerts_for_rec,
                    timestamp_iso=now_iso,
                )
                try:
                    # Ops alerts go strictly to OPS_ALERT_EMAILS and must never be silently
                    # suppressed by participant/preview EMAIL_ALLOWED_RECIPIENTS restrictions.
                    with ops_alert_allowlist_bypass():
                        _send_via_provider(
                            recipient_email=rec,
                            subject=subject,
                            body_text=body,
                        )
                    rec_digest = _recipient_hash(rec)
                    for a in alerts_for_rec:
                        newly_delivered_by_code[a['code']].add(rec_digest)
                    sent_recipients_count += 1
                except Exception as exc:
                    failed_recipients_count += 1
                    send_errors.append(_sanitize_error_no_pii(str(exc), recipients) or type(exc).__name__)
        finally:
            sanitized_err = _sanitize_error_no_pii('; '.join(send_errors), recipients)[:255] if send_errors else ''
            cooldown_target = now + timedelta(minutes=effective_cooldown)
            fully_delivered_codes: list[str] = []
            partial_codes: list[str] = []
            failed_codes: list[str] = []

            try:
                with transaction.atomic():
                    states = list(
                        OpsAlertState.objects.select_for_update().filter(alert_code__in=triggered_codes)
                    )
                    by_code = {s.alert_code: s for s in states}
                    for alert in triggered_alerts:
                        code = alert['code']
                        st = by_code.get(code)
                        if st is None:
                            continue
                        prior_set = {
                            h for h in (st.delivered_recipient_hashes or []) if isinstance(h, str) and h in current_hash_set
                        }
                        combined_set = prior_set | newly_delivered_by_code.get(code, set())
                        updated_hashes = [h for h in current_hashes if h in combined_set]
                        missing_after = [h for h in current_hashes if h not in combined_set]

                        st.delivered_recipient_hashes = updated_hashes
                        st.last_attempt_at = now
                        st.delivery_attempts = (st.delivery_attempts or 0) + 1

                        if not missing_after and len(current_hashes) > 0:
                            st.last_delivery_status = OpsAlertState.DeliveryStatus.SENT
                            st.last_delivery_error = ''
                            st.last_notified_at = now
                            st.cooldown_until = cooldown_target
                            st.last_severity = alert['severity']
                            st.successful_deliveries = (st.successful_deliveries or 0) + 1
                            fully_delivered_codes.append(code)
                        elif len(updated_hashes) > 0:
                            st.last_delivery_status = OpsAlertState.DeliveryStatus.PARTIAL
                            st.last_delivery_error = sanitized_err or 'Partial recipient delivery failure.'
                            st.cooldown_until = None
                            st.last_severity = alert['severity']
                            partial_codes.append(code)
                        else:
                            st.last_delivery_status = OpsAlertState.DeliveryStatus.FAILED
                            st.last_delivery_error = sanitized_err or 'Notification delivery failed.'
                            st.cooldown_until = None
                            failed_codes.append(code)

                        st.save(
                            update_fields=[
                                'delivered_recipient_hashes',
                                'last_attempt_at',
                                'delivery_attempts',
                                'last_delivery_status',
                                'last_delivery_error',
                                'last_notified_at',
                                'cooldown_until',
                                'last_severity',
                                'successful_deliveries',
                                'updated_at',
                            ]
                        )

                    if fully_delivered_codes and not partial_codes and not failed_codes:
                        audit_action = 'OPS_ALERT_SENT'
                    elif sent_recipients_count > 0:
                        audit_action = 'OPS_ALERT_PARTIAL_DELIVERY'
                    else:
                        audit_action = 'OPS_ALERT_DELIVERY_FAILED'

                    log_audit_event(
                        actor=None,
                        action=audit_action,
                        target_type='OpsAlertState',
                        target_id=','.join(triggered_codes)[:120],
                        reason=(
                            f'Delivered to {sent_recipients_count}/{len(pending_recipient_list)} pending recipient(s).'
                            if sent_recipients_count > 0
                            else f'Ops alert delivery failed: {sanitized_err}'
                        )[:255],
                        metadata={
                            'codes': triggered_codes,
                            'fully_delivered_codes': fully_delivered_codes,
                            'partial_codes': partial_codes,
                            'failed_codes': failed_codes,
                            'sent_count': sent_recipients_count,
                            'recipient_count': len(pending_recipient_list),
                            'error': sanitized_err,
                        },
                    )
            except Exception as state_exc:
                logger.warning(
                    'Could not persist ops alert delivery state.',
                    extra={'event': 'ops_alert_state_error', 'error_type': type(state_exc).__name__},
                )

        if send_errors:
            logger.warning(
                'Ops alert notification encountered delivery errors.',
                extra={
                    'event': 'ops_alert_delivery_failed',
                    'error_type': 'NotificationDeliveryError',
                    'checked': len(triggered_codes),
                    'sent': sent_recipients_count,
                    'failed': failed_recipients_count,
                },
            )

        if failed_recipients_count == 0 and sent_recipients_count > 0:
            overall_status = 'sent'
            delivery_status_label = 'sent'
        elif sent_recipients_count > 0:
            overall_status = 'partial'
            delivery_status_label = 'partial'
        else:
            overall_status = 'delivery_failed'
            delivery_status_label = 'failed'

        return {
            'status': overall_status,
            'checked_at': now_iso,
            'active_alert_codes': [a['code'] for a in active_alerts],
            'triggered_codes': triggered_codes,
            'suppressed_codes': suppressed_codes,
            'resolved_codes': resolved_codes,
            'sent': sent_recipients_count > 0,
            'delivery_status': delivery_status_label,
            'skipped_overlap': False,
            'recipients_attempted': len(pending_recipient_list),
            'recipients_sent': sent_recipients_count,
            'recipients_failed': failed_recipients_count,
        }
    finally:
        if lock_acquired and conn.vendor == 'postgresql':
            try:
                if conn.needs_rollback:
                    conn.rollback()
                with conn.cursor() as cursor:
                    cursor.execute('SELECT pg_advisory_unlock(%s);', [OPS_ALERT_CHECK_ADVISORY_LOCK_KEY])
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass
