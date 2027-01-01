import os
from pathlib import Path
import dj_database_url
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(BASE_DIR / '.env')
load_dotenv(BASE_DIR.parent / '.env')

SECRET_KEY = os.environ.get('SECRET_KEY', 'dev-only-insecure-fallback-change-me')
DEBUG = os.environ.get('DEBUG', 'False').lower() == 'true'

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',')
    if host.strip()
]

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'corsheaders',
    'rest_framework',
    'apps.accounts',
    'apps.events',
    'apps.bookings',
    'apps.payments',
    'apps.tickets',
    'apps.notifications',
    'apps.audit',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware' if not DEBUG else 'django.middleware.common.CommonMiddleware',
    'common.observability.RequestObservabilityMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

DATABASE_URL = os.environ.get('DATABASE_URL')
DB_SSL_REQUIRE = os.environ.get('DB_SSL_REQUIRE', 'false').lower() == 'true'
if DATABASE_URL:
    DATABASES = {
        'default': dj_database_url.parse(DATABASE_URL, conn_max_age=60, ssl_require=DB_SSL_REQUIRE),
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ.get('POSTGRES_DB', 'filmfest2027_dev'),
            'USER': os.environ.get('POSTGRES_USER', 'filmfest_user'),
            'PASSWORD': os.environ.get('POSTGRES_PASSWORD', 'filmfest_dev_pass'),
            'HOST': os.environ.get('POSTGRES_HOST', 'localhost'),
            'PORT': os.environ.get('POSTGRES_PORT', '5432'),
        }
    }

AUTH_USER_MODEL = 'accounts.User'

PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.Argon2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher',
]

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Kolkata'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = Path(os.environ.get('MEDIA_ROOT', str(BASE_DIR / 'media')))

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

CORS_ALLOW_CREDENTIALS = True
CORS_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get('CORS_ALLOWED_ORIGINS', 'http://localhost:5173,http://127.0.0.1:5173').split(',')
    if origin.strip()
]
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get('CSRF_TRUSTED_ORIGINS', 'http://localhost:5173,http://127.0.0.1:5173').split(',')
    if origin.strip()
]

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'

CACHE_DB_TABLE = os.environ.get('CACHE_DB_TABLE', 'django_cache').strip() or 'django_cache'
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.db.DatabaseCache',
        'LOCATION': CACHE_DB_TABLE,
        'OPTIONS': {
            'MAX_ENTRIES': int(os.environ.get('CACHE_MAX_ENTRIES', '10000')),
            'CULL_FREQUENCY': int(os.environ.get('CACHE_CULL_FREQUENCY', '4')),
        },
    },
    'throttle_fallback': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'filmfest-throttle-fallback',
        'OPTIONS': {
            'MAX_ENTRIES': 5000,
        },
    },
}

_raw_num_proxies = os.environ.get('DRF_NUM_PROXIES', '').strip()
DRF_NUM_PROXIES = int(_raw_num_proxies) if _raw_num_proxies.isdigit() else None

THROTTLE_FAIL_CLOSED_SCOPES = frozenset({
    'login',
    'google_login',
    'otp_send',
    'otp_verify',
    'password_reset',
    'password_reset_confirm',
})

GOOGLE_OAUTH_CLIENT_ID = os.environ.get('GOOGLE_OAUTH_CLIENT_ID', '').strip()
GOOGLE_ALLOWED_DOMAINS = tuple(
    domain.strip().lower().lstrip('@')
    for domain in os.environ.get('GOOGLE_ALLOWED_DOMAINS', 'rajalakshmi.edu.in').split(',')
    if domain.strip()
)

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.AllowAny',
    ],
    'DEFAULT_PAGINATION_CLASS': 'common.pagination.StandardPagination',
    'PAGE_SIZE': 50,
    'NUM_PROXIES': DRF_NUM_PROXIES,
    'DEFAULT_THROTTLE_RATES': {
        'login': '10/min',
        'google_login': '15/min',
        'otp_send': '5/min',
        'otp_verify': '10/min',
        'password_reset': '5/min',
        'password_reset_confirm': '10/min',
        'admin_write': '60/min',
        'booking_create': '20/min',
        'payment_action': '30/min',
        'payment_sync': '12/min',
        'checkin_scan': '120/min',
    },
}

RAZORPAY_KEY_ID = os.environ.get('RAZORPAY_KEY_ID', '').strip()
RAZORPAY_KEY_SECRET = os.environ.get('RAZORPAY_KEY_SECRET', '').strip()
RAZORPAY_WEBHOOK_SECRET = os.environ.get('RAZORPAY_WEBHOOK_SECRET', '').strip()
RAZORPAY_TEST_MODE_ONLY = os.environ.get('RAZORPAY_TEST_MODE_ONLY', 'false').lower() == 'true'

EMAIL_PROVIDER = os.environ.get('EMAIL_PROVIDER', 'console').strip().lower()
EMAIL_PROVIDER_API_KEY = os.environ.get('EMAIL_PROVIDER_API_KEY', '').strip()
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'noreply@filmclubrec.edu').strip()
EMAIL_ASYNC_DISPATCH_ONLY = os.environ.get('EMAIL_ASYNC_DISPATCH_ONLY', 'false').lower() == 'true'
EMAIL_PROVIDER_TIMEOUT_SECONDS = float(os.environ.get('EMAIL_PROVIDER_TIMEOUT_SECONDS', '5.0'))
INTERNAL_CRON_SECRET = os.environ.get('INTERNAL_CRON_SECRET', '').strip()
EMAIL_ALLOWED_RECIPIENTS = [
    entry.strip().lower()
    for entry in os.environ.get('EMAIL_ALLOWED_RECIPIENTS', '').split(',')
    if entry.strip()
]
OPS_ALERT_EMAILS = [
    entry.strip().lower()
    for entry in os.environ.get('OPS_ALERT_EMAILS', '').split(',')
    if entry.strip()
]
OPS_ALERT_COOLDOWN_MINUTES = max(
    1,
    int(os.environ.get('OPS_ALERT_COOLDOWN_MINUTES', '30') or '30'),
)
OPS_DB_ALERT_STATE_FILE = os.environ.get('OPS_DB_ALERT_STATE_FILE', '').strip()
APP_DISPLAY_NAME = os.environ.get('APP_DISPLAY_NAME', 'FILM FEST 2027').strip() or 'FILM FEST 2027'
FRONTEND_URL = os.environ.get('FRONTEND_URL', 'http://localhost:5173').strip().rstrip('/')
EMAIL_BACKEND = (
    'django.core.mail.backends.console.EmailBackend'
    if EMAIL_PROVIDER == 'console'
    else 'django.core.mail.backends.smtp.EmailBackend'
)

LOG_LEVEL = os.environ.get('LOG_LEVEL', 'INFO').strip().upper() or 'INFO'
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'filters': {
        'sensitive_redact': {
            '()': 'common.observability.SensitiveDataFilter',
        },
    },
    'formatters': {
        'json': {
            '()': 'common.observability.JsonLogFormatter',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'json',
            'filters': ['sensitive_redact'],
        },
    },
    'root': {
        'handlers': ['console'],
        'level': LOG_LEVEL,
    },
    'loggers': {
        'django.db.backends': {
            'handlers': ['console'],
            'level': 'WARNING',
            'propagate': False,
        },
        'django.request': {
            'handlers': ['console'],
            'level': 'WARNING',
            'propagate': False,
        },
        'filmfest': {
            'handlers': ['console'],
            'level': LOG_LEVEL,
            'propagate': False,
        },
    },
}
