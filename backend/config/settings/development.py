from .base import *  # noqa: F403

DEBUG = True
SECRET_KEY = os.environ.get('SECRET_KEY', 'local-dev-insecure-secret-key-do-not-use-in-prod')  # noqa: F405
EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
