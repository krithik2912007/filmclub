import contextvars
import json
import logging
import re
import time
import uuid
from datetime import datetime, timezone
from django.db import connection

_request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar('request_id', default='-')

VALID_REQUEST_ID_RE = re.compile(r'^[A-Za-z0-9_-]{8,64}$')
EMAIL_PATTERN = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
QR_PAYLOAD_PATTERN = re.compile(r'FF27\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+')
SENSITIVE_KEY_EXACT = frozenset({'code', 'raw_code', 'otp', 'otp_code', 'verification_code', 'body', 'payload'})
SENSITIVE_KEY_TOKENS = (
    'password',
    'otp',
    'token',
    'secret',
    'signature',
    'authorization',
    'cookie',
    'api_key',
    'qr',
    'email',
    'phone',
    'raw_body',
)

SAFE_PASSTHROUGH_FIELDS = (
    'event',
    'method',
    'path',
    'status_code',
    'duration_ms',
    'db_queries',
    'db_ms',
    'scope',
    'fail_closed',
    'error_type',
    'checked',
    'sent',
    'failed',
    'stopped_early',
    'skipped_overlap',
    'classification',
    'is_ambiguous',
    'retry_after_seconds',
)


def get_current_request_id() -> str:
    return _request_id_var.get()


def sanitize_log_text(text: str) -> str:
    if not text:
        return ''
    cleaned = EMAIL_PATTERN.sub('[REDACTED_EMAIL]', str(text))
    cleaned = QR_PAYLOAD_PATTERN.sub('[REDACTED_QR]', cleaned)
    return cleaned


def _scrub_value(key: str, value):
    lowered = key.lower()
    if lowered in SENSITIVE_KEY_EXACT or any(tok in lowered for tok in SENSITIVE_KEY_TOKENS):
        return '[REDACTED]'
    if isinstance(value, str):
        return sanitize_log_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(k): _scrub_value(str(k), v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_value(key, item) for item in value]
    return sanitize_log_text(str(value))


class SensitiveDataFilter(logging.Filter):
    """Inject validated request_id and prevent raw PII/secrets from entering structured logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_current_request_id()
        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        record.msg = sanitize_log_text(rendered)
        record.args = ()
        return True


class JsonLogFormatter(logging.Formatter):
    """Single-line JSON formatter with deterministic safe field allowlist + scrubbing."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            'timestamp': datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            'level': record.levelname,
            'logger': record.name,
            'request_id': getattr(record, 'request_id', get_current_request_id()),
            'message': sanitize_log_text(record.getMessage()),
        }
        for field in SAFE_PASSTHROUGH_FIELDS:
            if hasattr(record, field):
                payload[field] = _scrub_value(field, getattr(record, field))
        if record.exc_info and record.levelno >= logging.ERROR:
            payload['error_type'] = record.exc_info[0].__name__ if record.exc_info[0] else 'Exception'
        return json.dumps(payload, separators=(',', ':'), default=str)


http_logger = logging.getLogger('filmfest.http')


class RequestObservabilityMiddleware:
    """
    Assign/validate X-Request-ID, record request & DB query counts/timing without
    logging SQL query text, emit JSON access telemetry, and enforce Cache-Control: no-store
    on API responses unless explicitly overridden by public views.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def _resolve_request_id(self, request) -> str:
        incoming = (request.headers.get('X-Request-ID') or '').strip()
        if incoming and VALID_REQUEST_ID_RE.match(incoming):
            return incoming
        return uuid.uuid4().hex

    def __call__(self, request):
        request_id = self._resolve_request_id(request)
        token = _request_id_var.set(request_id)
        request.request_id = request_id

        db_stats = {'queries': 0, 'ms': 0.0}

        def _query_metrics_wrapper(execute, sql, params, many, context):
            t0 = time.perf_counter()
            try:
                return execute(sql, params, many, context)
            finally:
                db_stats['queries'] += 1
                db_stats['ms'] += (time.perf_counter() - t0) * 1000.0

        start = time.perf_counter()
        response = None
        status_code = 500
        try:
            with connection.execute_wrapper(_query_metrics_wrapper):
                response = self.get_response(request)
            status_code = getattr(response, 'status_code', 200)
            response['X-Request-ID'] = request_id
            if request.path.startswith('/api/') and 'Cache-Control' not in response:
                response['Cache-Control'] = 'no-store'
            return response
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            log_extra = {
                'event': 'http_request',
                'method': request.method,
                'path': request.path,
                'status_code': status_code,
                'duration_ms': duration_ms,
                'db_queries': db_stats['queries'],
                'db_ms': round(db_stats['ms'], 2),
            }
            if status_code >= 500:
                http_logger.error('Request failed with server error.', extra=log_extra)
            elif status_code >= 400 or duration_ms >= 500.0:
                http_logger.warning('Request completed with client error or high latency.', extra=log_extra)
            else:
                http_logger.info('Request completed.', extra=log_extra)
            _request_id_var.reset(token)
