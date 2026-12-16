import pytest


@pytest.fixture(autouse=True)
def _default_test_email_provider(settings):
    """Ensure tests never accidentally send real external emails from .env unless explicitly testing a provider."""
    settings.EMAIL_PROVIDER = 'console'
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
