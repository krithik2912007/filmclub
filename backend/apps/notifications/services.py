import base64
import contextvars
from contextlib import contextmanager
import hashlib
import json
import socket
import time
import urllib.error
import urllib.request
from datetime import timedelta
from email.utils import parseaddr
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.mail import send_mail
from django.db import IntegrityError, connections, transaction
from django.db.models import F, Q
from django.utils import timezone

from .models import EmailOutbox

REDACTED_SENSITIVE_PLACEHOLDER = '[Encrypted & redacted sensitive message — purged upon delivery or expiry]'
OUTBOX_LEASE_SECONDS = 60
OUTBOX_FLUSH_ADVISORY_LOCK_KEY = 2027012201

_BYPASS_EMAIL_ALLOWLIST: contextvars.ContextVar[bool] = contextvars.ContextVar(
    'ff27_bypass_email_allowlist', default=False
)


@contextmanager
def ops_alert_allowlist_bypass():
    """
    Scope-limited bypass for critical administrator operational alerts sent strictly to
    OPS_ALERT_EMAILS, preventing participant/preview EMAIL_ALLOWED_RECIPIENTS from silently
    suppressing admin incident emails.
    """
    token = _BYPASS_EMAIL_ALLOWLIST.set(True)
    try:
        yield
    finally:
        _BYPASS_EMAIL_ALLOWLIST.reset(token)


def _get_fernet() -> Fernet:
    digest = hashlib.sha256(settings.SECRET_KEY.encode('utf-8')).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_sensitive_body(raw_body: str) -> str:
    return _get_fernet().encrypt((raw_body or '').encode('utf-8')).decode('ascii')


def decrypt_sensitive_body(ciphertext: str) -> str:
    if not ciphertext:
        return ''
    try:
        return _get_fernet().decrypt(ciphertext.encode('ascii')).decode('utf-8')
    except InvalidToken as exc:
        raise RuntimeError('Unable to decrypt sensitive email payload.') from exc


def _backoff_seconds(attempts: int) -> int:
    return min(900, 30 * (2 ** max(0, attempts - 1)))


def _monotonic_now() -> float:
    return time.monotonic()


def _post_json(url: str, headers: dict[str, str], payload: dict, provider_label: str) -> dict:
    timeout_sec = max(1.0, float(getattr(settings, 'EMAIL_PROVIDER_TIMEOUT_SECONDS', 5.0)))
    req = urllib.request.Request(
        url=url,
        data=json.dumps(payload).encode('utf-8'),
        headers=headers,
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode('utf-8', 'replace').strip()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode('utf-8', 'replace')
        raise RuntimeError(f'{provider_label} HTTP {exc.code}: {err_body[:200]}') from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f'{provider_label} network error: {exc.reason}') from exc


def _is_recipient_allowed(recipient_email: str) -> bool:
    allowlist = [str(item).strip().lower() for item in getattr(settings, 'EMAIL_ALLOWED_RECIPIENTS', []) if str(item).strip()]
    if not allowlist:
        return True
    target = (recipient_email or '').strip().lower()
    for rule in allowlist:
        if rule.startswith('@') and target.endswith(rule):
            return True
        if target == rule:
            return True
    return False


def _send_via_provider(
    *,
    recipient_email: str,
    subject: str,
    body_text: str,
) -> str:
    provider = getattr(settings, 'EMAIL_PROVIDER', 'console').lower()
    from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'noreply@filmclubrec.edu').strip()
    brand_name = getattr(settings, 'APP_DISPLAY_NAME', 'FILM FEST 2027').strip() or 'FILM FEST 2027'

    if provider in {'brevo', 'resend'}:
        if not _BYPASS_EMAIL_ALLOWLIST.get() and not _is_recipient_allowed(recipient_email):
            raise RuntimeError(
                'Outbound email blocked by EMAIL_ALLOWED_RECIPIENTS preview safeguard.'
            )
        api_key = getattr(settings, 'EMAIL_PROVIDER_API_KEY', '').strip()
        if not api_key or 'replace_with' in api_key.lower():
            raise RuntimeError(f'EMAIL_PROVIDER_API_KEY is not configured for {provider.title()}.')

        if provider == 'brevo':
            sender_name, sender_addr = parseaddr(from_email)
            if not sender_addr or '@' not in sender_addr or sender_addr.endswith('@example.com'):
                raise RuntimeError(
                    'DEFAULT_FROM_EMAIL must be a verified Brevo sender email address (not @example.com).'
                )
            data = _post_json(
                url='https://api.brevo.com/v3/smtp/email',
                headers={
                    'api-key': api_key,
                    'Content-Type': 'application/json',
                    'Accept': 'application/json',
                },
                payload={
                    'sender': {
                        'name': sender_name or f'{brand_name} · Film Club REC',
                        'email': sender_addr,
                    },
                    'to': [{'email': recipient_email}],
                    'subject': subject,
                    'textContent': body_text,
                },
                provider_label='Brevo',
            )
            return str(data.get('messageId', 'brevo'))

        data = _post_json(
            url='https://api.resend.com/emails',
            headers={
                'Authorization': f'Bearer {api_key}',
                'Content-Type': 'application/json',
            },
            payload={
                'from': from_email,
                'to': [recipient_email],
                'subject': subject,
                'text': body_text,
            },
            provider_label='Resend',
        )
        return str(data.get('id', 'resend'))

    send_mail(subject, body_text, from_email, [recipient_email], fail_silently=False)
    return f'{provider}-ok'


def _claim_outbox_item(outbox_id, *, worker_id: str, ignore_backoff: bool = False) -> dict | None:
    """Atomically claim a single eligible EmailOutbox item using a short lease, then release DB lock."""
    now = timezone.now()
    lease_until = now + timedelta(seconds=OUTBOX_LEASE_SECONDS)
    status_filter = (
        Q(status__in=[EmailOutbox.Status.PENDING, EmailOutbox.Status.FAILED])
        | Q(status=EmailOutbox.Status.PROCESSING, locked_until__lte=now)
        if ignore_backoff
        else Q(status=EmailOutbox.Status.PENDING)
        | Q(status=EmailOutbox.Status.FAILED, next_retry_at__isnull=True)
        | Q(status=EmailOutbox.Status.FAILED, next_retry_at__lte=now)
        | Q(status=EmailOutbox.Status.PROCESSING, locked_until__lte=now)
    )
    with transaction.atomic():
        item = (
            EmailOutbox.objects.select_for_update(skip_locked=True)
            .filter(pk=outbox_id)
            .filter(status_filter)
            .filter(attempts__lt=F('max_attempts'))
            .first()
        )
        if item is None:
            return None

        if item.sensitive_expires_at and now > item.sensitive_expires_at:
            item.status = EmailOutbox.Status.EXPIRED
            item.encrypted_body = ''
            item.locked_until = None
            item.locked_by = ''
            item.last_error = 'Sensitive credential expired before delivery.'
            item.save(
                update_fields=[
                    'status',
                    'encrypted_body',
                    'locked_until',
                    'locked_by',
                    'last_error',
                    'updated_at',
                ]
            )
            return None

        item.status = EmailOutbox.Status.PROCESSING
        item.attempts += 1
        item.locked_until = lease_until
        item.locked_by = worker_id[:64]
        item.save(update_fields=['status', 'attempts', 'locked_until', 'locked_by', 'updated_at'])

        return {
            'id': item.id,
            'recipient_email': item.recipient_email,
            'subject': item.subject,
            'body_text': item.body_text,
            'encrypted_body': item.encrypted_body,
            'attempts': item.attempts,
            'max_attempts': item.max_attempts,
        }


def dispatch_outbox_item(
    outbox_id,
    *,
    worker_id: str | None = None,
    ignore_backoff: bool = False,
) -> bool:
    """Claim and deliver a single EmailOutbox item without holding DB locks during HTTP requests."""
    wid = worker_id or f'proc-{socket.gethostname()[:24]}'
    claimed = _claim_outbox_item(outbox_id, worker_id=wid, ignore_backoff=ignore_backoff)
    if claimed is None:
        item = EmailOutbox.objects.filter(pk=outbox_id).values('status').first()
        return bool(item and item['status'] == EmailOutbox.Status.SENT)

    now = timezone.now()
    try:
        body_to_send = (
            decrypt_sensitive_body(claimed['encrypted_body'])
            if claimed['encrypted_body']
            else claimed['body_text']
        )
        msg_id = _send_via_provider(
            recipient_email=claimed['recipient_email'],
            subject=claimed['subject'],
            body_text=body_to_send,
        )
        with transaction.atomic():
            item = EmailOutbox.objects.select_for_update().get(pk=claimed['id'])
            item.status = EmailOutbox.Status.SENT
            item.provider_message_id = msg_id
            item.last_error = ''
            item.sent_at = now
            item.next_retry_at = None
            item.locked_until = None
            item.locked_by = ''
            item.encrypted_body = ''
            item.save(
                update_fields=[
                    'status',
                    'provider_message_id',
                    'last_error',
                    'sent_at',
                    'next_retry_at',
                    'locked_until',
                    'locked_by',
                    'encrypted_body',
                    'updated_at',
                ]
            )
        return True
    except Exception as exc:
        with transaction.atomic():
            item = EmailOutbox.objects.select_for_update().get(pk=claimed['id'])
            item.status = EmailOutbox.Status.FAILED
            item.last_error = str(exc)[:500]
            item.locked_until = None
            item.locked_by = ''
            item.next_retry_at = (
                now + timedelta(seconds=_backoff_seconds(claimed['attempts']))
                if claimed['attempts'] < claimed['max_attempts']
                else None
            )
            item.save(
                update_fields=[
                    'status',
                    'last_error',
                    'locked_until',
                    'locked_by',
                    'next_retry_at',
                    'updated_at',
                ]
            )
        return False


def enqueue_email(
    *,
    recipient_email: str,
    subject: str,
    body_text: str,
    template_key: str,
    booking=None,
    dedupe_key: str = '',
    sensitive_raw_body: str = '',
    sensitive_expires_at=None,
    dispatch_after_commit: bool = True,
) -> EmailOutbox:
    """Persist an EmailOutbox row in PostgreSQL (with dedupe & optional encrypted sensitive payload)."""
    clean_dedupe = (dedupe_key or '').strip()[:120]
    encrypted_payload = encrypt_sensitive_body(sensitive_raw_body) if sensitive_raw_body else ''
    stored_body = REDACTED_SENSITIVE_PLACEHOLDER if encrypted_payload else body_text

    if clean_dedupe:
        existing = (
            EmailOutbox.objects.filter(dedupe_key=clean_dedupe)
            .exclude(status=EmailOutbox.Status.FAILED)
            .first()
        )
        if existing is not None:
            return existing

    try:
        item = EmailOutbox.objects.create(
            recipient_email=recipient_email,
            subject=subject,
            body_text=stored_body,
            encrypted_body=encrypted_payload,
            sensitive_expires_at=sensitive_expires_at,
            template_key=template_key,
            dedupe_key=clean_dedupe,
            booking=booking,
        )
    except IntegrityError:
        if clean_dedupe:
            existing = (
                EmailOutbox.objects.filter(dedupe_key=clean_dedupe)
                .exclude(status=EmailOutbox.Status.FAILED)
                .first()
            )
            if existing is not None:
                return existing
        raise

    should_dispatch_inline = dispatch_after_commit and not getattr(
        settings, 'EMAIL_ASYNC_DISPATCH_ONLY', False
    )
    if should_dispatch_inline:
        transaction.on_commit(lambda oid=item.id: dispatch_outbox_item(oid))
    return item


def enqueue_sensitive_email(
    *,
    recipient_email: str,
    subject: str,
    sensitive_body: str,
    template_key: str,
    expires_in_minutes: int = 10,
) -> EmailOutbox:
    """Queue an OTP or password-reset email using encrypted storage and short expiry."""
    item = enqueue_email(
        recipient_email=recipient_email,
        subject=subject,
        body_text=REDACTED_SENSITIVE_PLACEHOLDER,
        sensitive_raw_body=sensitive_body,
        sensitive_expires_at=timezone.now() + timedelta(minutes=expires_in_minutes),
        template_key=template_key,
        dispatch_after_commit=False,
    )
    if not getattr(settings, 'EMAIL_ASYNC_DISPATCH_ONLY', False):
        dispatch_outbox_item(item.id)
    return item


def enqueue_booking_confirmation_email(
    *,
    booking,
    ticket,
    dispatch_after_commit: bool = True,
) -> EmailOutbox:
    """Queue official booking + single QR pass confirmation inside the confirmation transaction."""
    members = list(booking.members.all())
    leader = next((m for m in members if m.is_leader), members[0] if members else None)
    recipient = leader.email if leader else booking.leader.email
    roster_lines = '\n'.join(f'  - {m.full_name} ({m.college})' for m in members)

    subject = f'FILM FEST 2027 — Confirmed: {booking.event.official_name} ({booking.booking_ref})'
    body = (
        f'Hello {leader.full_name if leader else booking.leader.full_name},\n\n'
        f'Your registration for {booking.event.official_name} at FILM FEST 2027 (22–23 Jan 2027, REC) is CONFIRMED.\n\n'
        f'Booking Ref: {booking.booking_ref}\n'
        f'Single QR Ticket Code: {ticket.ticket_code}\n'
        f'Mode: {booking.booking_type} (Admits {1 if booking.booking_type == "INDIVIDUAL" else len(members)} delegate(s))\n'
        f'Amount Paid: INR {booking.amount_rupees}\n'
        f'Schedule: {booking.event.time_slot_label or "To be confirmed"} | {booking.event.venue or "Venue TBA"}\n\n'
        f'Registered Roster:\n{roster_lines}\n\n'
        f'Present your single QR pass in "My Bookings" at the festival check-in gate.\n'
    )
    return enqueue_email(
        recipient_email=recipient,
        subject=subject,
        body_text=body,
        template_key='BOOKING_CONFIRMED',
        dedupe_key=f'BOOKING_CONFIRMED:{booking.id}',
        booking=booking,
        dispatch_after_commit=dispatch_after_commit,
    )


def flush_email_outbox(
    *,
    max_items: int = 100,
    ignore_backoff: bool = False,
    deadline_seconds: float | None = None,
) -> dict[str, int | bool]:
    """
    Claim and deliver due outbox emails with PostgreSQL session advisory locking,
    guaranteed lock cleanup, expired-lease recovery, and pre-claim deadline cutoff.
    """
    conn = connections['default']
    lock_acquired = False
    if conn.vendor == 'postgresql':
        conn.ensure_connection()
        with conn.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(%s);', [OUTBOX_FLUSH_ADVISORY_LOCK_KEY])
            row = cursor.fetchone()
            lock_acquired = bool(row and row[0])
        if not lock_acquired:
            return {
                'checked': 0,
                'sent': 0,
                'failed': 0,
                'skipped_overlap': True,
                'stopped_early': False,
            }

    stats: dict[str, int | bool] = {
        'checked': 0,
        'sent': 0,
        'failed': 0,
        'skipped_overlap': False,
        'stopped_early': False,
    }
    deadline = (
        _monotonic_now() + float(deadline_seconds)
        if deadline_seconds is not None and float(deadline_seconds) > 0
        else None
    )

    try:
        now = timezone.now()
        # Purge any expired sensitive payloads that never succeeded
        EmailOutbox.objects.filter(
            sensitive_expires_at__isnull=False,
            sensitive_expires_at__lte=now,
            status__in=[EmailOutbox.Status.PENDING, EmailOutbox.Status.FAILED, EmailOutbox.Status.PROCESSING],
        ).update(
            status=EmailOutbox.Status.EXPIRED,
            encrypted_body='',
            locked_until=None,
            locked_by='',
            last_error='Sensitive credential expired before delivery.',
            updated_at=now,
        )

        qs = EmailOutbox.objects.filter(attempts__lt=F('max_attempts'))
        if ignore_backoff:
            qs = qs.filter(
                Q(status__in=[EmailOutbox.Status.PENDING, EmailOutbox.Status.FAILED])
                | Q(status=EmailOutbox.Status.PROCESSING, locked_until__lte=now)
            )
        else:
            qs = qs.filter(
                Q(status=EmailOutbox.Status.PENDING)
                | Q(status=EmailOutbox.Status.FAILED, next_retry_at__isnull=True)
                | Q(status=EmailOutbox.Status.FAILED, next_retry_at__lte=now)
                | Q(status=EmailOutbox.Status.PROCESSING, locked_until__lte=now)
            )

        ids = list(qs.order_by('created_at').values_list('id', flat=True)[:max_items])
        worker_id = f'flush-{socket.gethostname()[:24]}'
        for oid in ids:
            if deadline is not None and _monotonic_now() >= deadline:
                stats['stopped_early'] = True
                break
            stats['checked'] += 1
            if dispatch_outbox_item(oid, worker_id=worker_id, ignore_backoff=ignore_backoff):
                stats['sent'] += 1
            else:
                stats['failed'] += 1
        return stats
    finally:
        if lock_acquired and conn.vendor == 'postgresql':
            try:
                if conn.needs_rollback:
                    conn.rollback()
                with conn.cursor() as cursor:
                    cursor.execute('SELECT pg_advisory_unlock(%s);', [OUTBOX_FLUSH_ADVISORY_LOCK_KEY])
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass