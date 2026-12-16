import json
import urllib.error
import urllib.request
from email.utils import parseaddr
from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import EmailOutbox


def _post_json(url: str, headers: dict[str, str], payload: dict, provider_label: str) -> dict:
    req = urllib.request.Request(
        url=url,
        data=json.dumps(payload).encode('utf-8'),
        headers=headers,
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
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


def _send_via_provider(*, recipient_email: str, subject: str, body_text: str) -> str:
    provider = getattr(settings, 'EMAIL_PROVIDER', 'console').lower()
    from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'noreply@filmclubrec.edu').strip()
    brand_name = getattr(settings, 'APP_DISPLAY_NAME', 'FILM FEST 2027').strip() or 'FILM FEST 2027'

    if provider in {'brevo', 'resend'}:
        if not _is_recipient_allowed(recipient_email):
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


def dispatch_outbox_item(outbox_id) -> bool:
    """Attempt delivery of a single EmailOutbox item and record SENT or FAILED."""
    now = timezone.now()
    with transaction.atomic():
        try:
            item = EmailOutbox.objects.select_for_update().get(pk=outbox_id)
        except EmailOutbox.DoesNotExist:
            return False

        if item.status == EmailOutbox.Status.SENT:
            return True

        item.attempts += 1
        try:
            msg_id = _send_via_provider(
                recipient_email=item.recipient_email,
                subject=item.subject,
                body_text=item.body_text,
            )
            item.status = EmailOutbox.Status.SENT
            item.provider_message_id = msg_id
            item.last_error = ''
            item.sent_at = now
            item.save(update_fields=['attempts', 'status', 'provider_message_id', 'last_error', 'sent_at', 'updated_at'])
            return True
        except Exception as exc:
            item.status = EmailOutbox.Status.FAILED
            item.last_error = str(exc)[:500]
            item.save(update_fields=['attempts', 'status', 'last_error', 'updated_at'])
            return False


def enqueue_email(
    *,
    recipient_email: str,
    subject: str,
    body_text: str,
    template_key: str,
    booking=None,
    dispatch_after_commit: bool = True,
) -> EmailOutbox:
    """Persist an EmailOutbox row in PostgreSQL and schedule immediate post-commit delivery."""
    item = EmailOutbox.objects.create(
        recipient_email=recipient_email,
        subject=subject,
        body_text=body_text,
        template_key=template_key,
        booking=booking,
    )
    if dispatch_after_commit:
        transaction.on_commit(lambda oid=item.id: dispatch_outbox_item(oid))
    return item


def enqueue_booking_confirmation_email(*, booking, ticket) -> EmailOutbox:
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
        booking=booking,
    )


def enqueue_refund_email(*, booking, refund_id: str, reason: str) -> EmailOutbox:
    subject = f'FILM FEST 2027 — Refund Processed ({booking.booking_ref})'
    body = (
        f'Hello {booking.leader.full_name or booking.leader.email},\n\n'
        f'A refund has been initiated for your {booking.event.official_name} booking ({booking.booking_ref}).\n'
        f'Amount: INR {booking.amount_rupees}\n'
        f'Refund Reference: {refund_id}\n'
        f'Reason: {reason}\n\n'
        'Bank settlement typically completes within 5–7 business days.\n'
    )
    return enqueue_email(
        recipient_email=booking.leader.email,
        subject=subject,
        body_text=body,
        template_key='BOOKING_REFUNDED',
        booking=booking,
    )


def flush_email_outbox(*, max_items: int = 100) -> dict[str, int]:
    """Retry all pending or failed outbox emails (excluding items with >=5 attempts)."""
    ids = list(
        EmailOutbox.objects.filter(
            status__in=[EmailOutbox.Status.PENDING, EmailOutbox.Status.FAILED],
            attempts__lt=5,
        )
        .order_by('created_at')
        .values_list('id', flat=True)[:max_items]
    )
    stats = {'checked': len(ids), 'sent': 0, 'failed': 0}
    for oid in ids:
        if dispatch_outbox_item(oid):
            stats['sent'] += 1
        else:
            stats['failed'] += 1
    return stats