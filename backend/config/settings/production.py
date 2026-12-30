import os
from urllib.parse import unquote, urlparse
import dj_database_url
from .base import *  # noqa: F403, F405

DEBUG = False

SECRET_KEY = os.environ.get('SECRET_KEY', '').strip()
if not SECRET_KEY:
    raise RuntimeError('SECRET_KEY environment variable is required in production.')

render_host = os.environ.get('RENDER_EXTERNAL_HOSTNAME', '').strip()
if render_host and render_host not in ALLOWED_HOSTS:  # noqa: F405
    ALLOWED_HOSTS.append(render_host)  # noqa: F405

if DATABASE_URL:  # noqa: F405
    ssl_req = os.environ.get('DB_SSL_REQUIRE', 'true').lower() == 'true'
    DATABASES = {
        'default': dj_database_url.parse(DATABASE_URL, conn_max_age=60, ssl_require=ssl_req),  # noqa: F405
    }

def _resolve_cloudinary_storage() -> dict[str, object] | None:
    raw_url = os.environ.get('CLOUDINARY_URL', '').strip()
    if raw_url and 'replace_with' not in raw_url.lower():
        parsed = urlparse(raw_url)
        cloud_name = (parsed.hostname or '').strip()
        api_key = unquote(parsed.username or '').strip()
        api_secret = unquote(parsed.password or '').strip()
        if cloud_name and api_key and api_secret:
            return {
                'CLOUD_NAME': cloud_name,
                'API_KEY': api_key,
                'API_SECRET': api_secret,
                'SECURE': True,
            }

    cloud_name = os.environ.get('CLOUDINARY_CLOUD_NAME', '').strip()
    api_key = os.environ.get('CLOUDINARY_API_KEY', '').strip()
    api_secret = os.environ.get('CLOUDINARY_API_SECRET', '').strip()
    if cloud_name and api_key and api_secret:
        return {
            'CLOUD_NAME': cloud_name,
            'API_KEY': api_key,
            'API_SECRET': api_secret,
            'SECURE': True,
        }
    return None


_cloudinary_cfg = _resolve_cloudinary_storage()
if _cloudinary_cfg:
    CLOUDINARY_STORAGE = _cloudinary_cfg
    for _app in ('cloudinary_storage', 'cloudinary'):
        if _app not in INSTALLED_APPS:  # noqa: F405
            INSTALLED_APPS = [*INSTALLED_APPS, _app]  # noqa: F405

STORAGES = {
    'default': {
        'BACKEND': (
            'cloudinary_storage.storage.MediaCloudinaryStorage'
            if _cloudinary_cfg
            else 'django.core.files.storage.FileSystemStorage'
        ),
    },
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedStaticFilesStorage',
    },
}

CROSS_SITE_COOKIES = os.environ.get('CROSS_SITE_COOKIES', 'true').lower() == 'true'
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_SAMESITE = 'None' if CROSS_SITE_COOKIES else 'Lax'
CSRF_COOKIE_SAMESITE = 'None' if CROSS_SITE_COOKIES else 'Lax'

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SECURE_SSL_REDIRECT = os.environ.get('SECURE_SSL_REDIRECT', 'true').lower() == 'true'
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = os.environ.get('SECURE_HSTS_PRELOAD', 'false').lower() == 'true'
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'
X_FRAME_OPTIONS = 'DENY'

# Keep PostgreSQL DatabaseCache enforced in production (never silent LocMemCache for primary).
CACHES = {  # noqa: F405
    'default': {
        'BACKEND': 'django.core.cache.backends.db.DatabaseCache',
        'LOCATION': CACHE_DB_TABLE,  # noqa: F405
        'OPTIONS': {
            'MAX_ENTRIES': int(os.environ.get('CACHE_MAX_ENTRIES', '10000')),
            'CULL_FREQUENCY': int(os.environ.get('CACHE_CULL_FREQUENCY', '4')),
        },
    },
    'throttle_fallback': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'filmfest-throttle-fallback',
        'OPTIONS': {'MAX_ENTRIES': 5000},
    },
}