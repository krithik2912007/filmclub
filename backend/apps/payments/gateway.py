import base64
import hashlib
import hmac
import json
import urllib.error
import urllib.request
from typing import Any
from django.conf import settings


class GatewayConfigurationError(Exception):
    """Raised when Razorpay credentials are missing or still set to placeholders."""


class GatewayRequestError(Exception):
    """Raised when Razorpay API rejects or fails an HTTP request."""


def _is_placeholder(value: str) -> bool:
    lowered = (value or '').strip().lower()
    return (
        not lowered
        or 'placeholder' in lowered
        or 'replace_with' in lowered
    )


def get_razorpay_credentials() -> tuple[str, str]:
    key_id = getattr(settings, 'RAZORPAY_KEY_ID', '').strip()
    key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '').strip()
    if _is_placeholder(key_id) or _is_placeholder(key_secret):
        raise GatewayConfigurationError(
            'Razorpay API credentials (RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET) are not configured.'
        )
    if getattr(settings, 'RAZORPAY_TEST_MODE_ONLY', False) and not key_id.startswith('rzp_test_'):
        raise GatewayConfigurationError(
            'Preview environment permits Razorpay Test Mode credentials (rzp_test_*) only.'
        )
    return key_id, key_secret


def get_razorpay_webhook_secret() -> str:
    secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '').strip()
    if _is_placeholder(secret):
        raise GatewayConfigurationError(
            'Razorpay webhook secret (RAZORPAY_WEBHOOK_SECRET) is not configured.'
        )
    return secret


def _razorpay_request(method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    key_id, key_secret = get_razorpay_credentials()
    auth_token = base64.b64encode(f'{key_id}:{key_secret}'.encode('utf-8')).decode('ascii')

    headers = {
        'Authorization': f'Basic {auth_token}',
        'Accept': 'application/json',
    }
    data = None
    if payload is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(payload).encode('utf-8')

    req = urllib.request.Request(
        url=f'https://api.razorpay.com/v1{path}',
        data=data,
        headers=headers,
        method=method.upper(),
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode('utf-8', 'replace')
        raise GatewayRequestError(f'Razorpay HTTP {exc.code}: {body[:240]}') from exc
    except urllib.error.URLError as exc:
        raise GatewayRequestError(f'Unable to reach Razorpay API: {exc.reason}') from exc


def create_razorpay_order(
    *,
    amount_paise: int,
    currency: str,
    receipt: str,
    notes: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Create an authoritative Razorpay order for the booking amount."""
    return _razorpay_request(
        'POST',
        '/orders',
        {
            'amount': int(amount_paise),
            'currency': currency,
            'receipt': receipt,
            'notes': notes or {},
        },
    )


def fetch_order_payments(razorpay_order_id: str) -> list[dict[str, Any]]:
    """Fetch payment attempts linked to an existing Razorpay order for reconciliation."""
    data = _razorpay_request('GET', f'/orders/{razorpay_order_id}/payments')
    items = data.get('items', [])
    return items if isinstance(items, list) else []


def create_razorpay_refund(
    *,
    razorpay_payment_id: str,
    amount_paise: int,
    notes: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Initiate a Razorpay refund for a captured payment."""
    return _razorpay_request(
        'POST',
        f'/payments/{razorpay_payment_id}/refund',
        {
            'amount': int(amount_paise),
            'notes': notes or {},
        },
    )


def verify_checkout_signature(
    *,
    razorpay_order_id: str,
    razorpay_payment_id: str,
    razorpay_signature: str,
) -> bool:
    """Verify Razorpay Checkout callback HMAC-SHA256 signature."""
    _, key_secret = get_razorpay_credentials()
    message = f'{razorpay_order_id}|{razorpay_payment_id}'.encode('utf-8')
    expected = hmac.new(key_secret.encode('utf-8'), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, (razorpay_signature or '').strip())


def verify_webhook_signature(*, raw_body: bytes, signature: str) -> bool:
    """Verify Razorpay webhook X-Razorpay-Signature against raw request body."""
    secret = get_razorpay_webhook_secret()
    expected = hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, (signature or '').strip())