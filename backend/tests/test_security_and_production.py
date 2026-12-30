from concurrent.futures import ThreadPoolExecutor
import importlib
import os
from unittest.mock import patch

import pytest
from django.db import connections
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.events.models import Event


@pytest.mark.django_db
def test_csrf_endpoint_provides_json_token_for_split_origin_clients():
    client = APIClient()
    resp = client.get('/api/auth/csrf/')
    assert resp.status_code == 200
    body = resp.json()
    assert body.get('csrfToken')
    assert len(body['csrfToken']) >= 32
    assert 'csrftoken' in resp.cookies


@pytest.mark.django_db
def test_all_protected_endpoints_reject_unauthenticated_requests():
    anon = APIClient()
    protected_gets = [
        '/api/bookings/mine/',
        '/api/checkin/stats/',
        '/api/admin/events/',
        '/api/admin/bookings/',
        '/api/admin/bookings/export.csv',
        '/api/admin/finance/summary/',
        '/api/admin/users/',
        '/api/admin/outbox/',
        '/api/admin/audit-logs/',
    ]
    for path in protected_gets:
        resp = anon.get(path)
        assert resp.status_code in {401, 403}, f'{path} returned {resp.status_code}'

    protected_posts = [
        ('/api/bookings/', {'event_slug': 'x', 'members': []}),
        ('/api/payments/orders/', {'booking_id': '00000000-0000-0000-0000-000000000000'}),
        ('/api/payments/verify/', {'razorpay_order_id': 'x', 'razorpay_payment_id': 'y', 'razorpay_signature': 'z'}),
        ('/api/payments/free-confirm/', {'booking_id': '00000000-0000-0000-0000-000000000000'}),
        ('/api/checkin/lookup/', {'ticket_code': 'FF27-TKT-000000'}),
        ('/api/checkin/admit/', {'ticket_code': 'FF27-TKT-000000'}),
        ('/api/admin/payments/reconcile/', {}),
        ('/api/admin/outbox/flush/', {}),
    ]
    for path, payload in protected_posts:
        resp = anon.post(path, payload, format='json')
        assert resp.status_code in {401, 403}, f'{path} returned {resp.status_code}'


@pytest.mark.django_db(transaction=True)
def test_burst_ten_concurrent_bookings_on_capacity_three_never_oversells():
    event = Event.objects.create(
        slug='burst-cap-3',
        official_name='BURST EVENT',
        short_name='Burst',
        code='BR3',
        category='Load Test',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=10000,
        capacity=3,
        is_published=True,
        is_registration_open=True,
    )
    users = [
        User.objects.create_user(
            email=f'burst{i}@rec.edu',
            password='StrongPassword2027!',
            full_name=f'Burst User {i}',
            phone=f'98765000{i:02d}',
            is_verified=True,
        )
        for i in range(10)
    ]

    def _book(idx: int) -> int:
        connections.close_all()
        try:
            u = users[idx]
            cli = APIClient()
            cli.force_authenticate(user=u)
            resp = cli.post(
                '/api/bookings/',
                {
                    'event_slug': event.slug,
                    'members': [
                        {
                            'full_name': u.full_name,
                            'email': u.email,
                            'phone': u.phone,
                            'college': 'REC',
                            'year_of_study': 'IV Year',
                            'is_leader': True,
                        }
                    ],
                },
                format='json',
            )
            return resp.status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(_book, range(10)))

    assert results.count(201) == 3
    assert results.count(409) == 7
    assert Booking.objects.filter(event=event, status=Booking.Status.PENDING_PAYMENT).count() == 3


def test_production_settings_hardening_guards():
    with patch.dict(os.environ, {'SECRET_KEY': ''}, clear=False):
        with pytest.raises(RuntimeError, match='SECRET_KEY'):
            import config.settings.production as prod_mod
            importlib.reload(prod_mod)

    with patch.dict(
        os.environ,
        {
            'SECRET_KEY': 'unit-test-only-long-random-production-secret-key-2027',
            'CROSS_SITE_COOKIES': 'true',
        },
        clear=False,
    ):
        import config.settings.production as prod_mod
        importlib.reload(prod_mod)
        assert prod_mod.DEBUG is False
        assert prod_mod.SESSION_COOKIE_SECURE is True
        assert prod_mod.CSRF_COOKIE_SECURE is True
        assert prod_mod.SESSION_COOKIE_SAMESITE == 'None'
        assert prod_mod.CSRF_COOKIE_SAMESITE == 'None'
        assert prod_mod.X_FRAME_OPTIONS == 'DENY'
        assert prod_mod.SECURE_HSTS_SECONDS == 31536000


def test_razorpay_test_mode_only_guard_rejects_live_keys(settings):
    from apps.payments.gateway import GatewayConfigurationError, get_razorpay_credentials

    settings.RAZORPAY_TEST_MODE_ONLY = True
    settings.RAZORPAY_KEY_ID = 'rzp_live_blocked_example'
    settings.RAZORPAY_KEY_SECRET = 'some_secret'
    with pytest.raises(GatewayConfigurationError, match='Test Mode credentials'):
        get_razorpay_credentials()

    settings.RAZORPAY_KEY_ID = 'rzp_test_preview_safe'
    assert get_razorpay_credentials() == ('rzp_test_preview_safe', 'some_secret')


def test_production_cloudinary_storage_activated_only_when_configured():
    base_env = {
        'SECRET_KEY': 'unit-test-only-long-random-production-secret-key-2027',
        'CLOUDINARY_URL': '',
        'CLOUDINARY_CLOUD_NAME': '',
        'CLOUDINARY_API_KEY': '',
        'CLOUDINARY_API_SECRET': '',
    }
    with patch.dict(os.environ, base_env, clear=False):
        import config.settings.production as prod_mod
        importlib.reload(prod_mod)
        assert prod_mod.STORAGES['default']['BACKEND'] == 'django.core.files.storage.FileSystemStorage'

    with patch.dict(
        os.environ,
        {
            **base_env,
            'CLOUDINARY_URL': 'cloudinary://1234567890:sample_api_secret@demo_cloud',
        },
        clear=False,
    ):
        import config.settings.production as prod_mod
        importlib.reload(prod_mod)
        assert prod_mod.STORAGES['default']['BACKEND'] == 'cloudinary_storage.storage.MediaCloudinaryStorage'
        assert prod_mod.STORAGES['staticfiles']['BACKEND'] == 'whitenoise.storage.CompressedStaticFilesStorage'
        assert prod_mod.CLOUDINARY_STORAGE == {
            'CLOUD_NAME': 'demo_cloud',
            'API_KEY': '1234567890',
            'API_SECRET': 'sample_api_secret',
            'SECURE': True,
        }
        assert 'cloudinary_storage' in prod_mod.INSTALLED_APPS
        assert 'cloudinary' in prod_mod.INSTALLED_APPS


@pytest.mark.django_db
def test_auth_login_logout_otp_and_reset_enforce_csrf_and_trusted_origin(settings):
    """
    Phase SG-4A: Unauthenticated and authenticated state-changing auth endpoints
    reject missing/invalid CSRF tokens and untrusted HTTPS origins while preserving
    valid browser CSRF workflows matching frontend ensureCsrfCookie().
    """
    settings.CSRF_TRUSTED_ORIGINS = ['https://rec-film-fest-2027.onrender.com']
    settings.CORS_ALLOWED_ORIGINS = ['https://rec-film-fest-2027.onrender.com']

    user = User.objects.create_user(
        email='csrf.student@rec.edu',
        password='StrongPassword2027!',
        full_name='CSRF Test Student',
        phone='9876540001',
        role=User.Role.PARTICIPANT,
        is_verified=True,
    )

    from apps.accounts.models import OTPChallenge, PasswordResetToken

    # 1. Login without CSRF token -> rejected 403, session not created
    anon = APIClient(enforce_csrf_checks=True)
    res_no_csrf = anon.post(
        '/api/auth/login/',
        {'email': user.email, 'password': 'StrongPassword2027!'},
        format='json',
        HTTP_ORIGIN='https://rec-film-fest-2027.onrender.com',
    )
    assert res_no_csrf.status_code == 403
    assert anon.get('/api/auth/me/').json()['authenticated'] is False

    # 2. Obtain valid CSRF token, then test invalid CSRF token on login -> rejected 403
    csrf_token = anon.get('/api/auth/csrf/', HTTP_ORIGIN='https://rec-film-fest-2027.onrender.com').json()['csrfToken']
    res_bad_csrf = anon.post(
        '/api/auth/login/',
        {'email': user.email, 'password': 'StrongPassword2027!'},
        format='json',
        HTTP_ORIGIN='https://rec-film-fest-2027.onrender.com',
        HTTP_X_CSRFTOKEN='forged_or_mismatched_csrf_token_1234',
    )
    assert res_bad_csrf.status_code == 403
    assert anon.get('/api/auth/me/').json()['authenticated'] is False

    # 3. Untrusted HTTPS Origin even with matching CSRF token -> rejected 403
    res_bad_origin = anon.post(
        '/api/auth/login/',
        {'email': user.email, 'password': 'StrongPassword2027!'},
        format='json',
        HTTP_ORIGIN='https://evil.example.com',
        HTTP_X_CSRFTOKEN=csrf_token,
        secure=True,
    )
    assert res_bad_origin.status_code == 403
    assert anon.get('/api/auth/me/').json()['authenticated'] is False

    # 4. Anonymous logout without CSRF token -> rejected 403
    anon_no_cookie = APIClient(enforce_csrf_checks=True)
    assert (
        anon_no_cookie.post(
            '/api/auth/logout/',
            {},
            format='json',
            HTTP_ORIGIN='https://rec-film-fest-2027.onrender.com',
        ).status_code
        == 403
    )

    # 5. Valid CSRF token + trusted Origin -> login succeeds 200
    res_login_ok = anon.post(
        '/api/auth/login/',
        {'email': user.email, 'password': 'StrongPassword2027!'},
        format='json',
        HTTP_ORIGIN='https://rec-film-fest-2027.onrender.com',
        HTTP_X_CSRFTOKEN=csrf_token,
        secure=True,
    )
    assert res_login_ok.status_code == 200
    assert res_login_ok.json()['authenticated'] is True
    assert anon.get('/api/auth/me/').json()['authenticated'] is True

    # 6. Authenticated logout without CSRF token -> rejected 403 and session stays intact
    res_logout_no_csrf = anon.post(
        '/api/auth/logout/',
        {},
        format='json',
        HTTP_ORIGIN='https://rec-film-fest-2027.onrender.com',
        secure=True,
    )
    assert res_logout_no_csrf.status_code == 403
    assert anon.get('/api/auth/me/').json()['authenticated'] is True

    # 7. Authenticated logout with rotated CSRF token -> succeeds 200 and invalidates session
    rotated_csrf = anon.get('/api/auth/csrf/', HTTP_ORIGIN='https://rec-film-fest-2027.onrender.com').json()['csrfToken']
    res_logout_ok = anon.post(
        '/api/auth/logout/',
        {},
        format='json',
        HTTP_ORIGIN='https://rec-film-fest-2027.onrender.com',
        HTTP_X_CSRFTOKEN=rotated_csrf,
        secure=True,
    )
    assert res_logout_ok.status_code == 200
    assert res_logout_ok.json() == {'authenticated': False}
    assert anon.get('/api/auth/me/').json()['authenticated'] is False

    # 8. Unauthenticated OTP verify & password reset confirm also require valid CSRF token
    _, raw_otp = OTPChallenge.issue(user=user, email=user.email, purpose=OTPChallenge.Purpose.LOGIN_OTP)
    otp_cli = APIClient(enforce_csrf_checks=True)
    assert (
        otp_cli.post(
            '/api/auth/otp/verify/',
            {'email': user.email, 'code': raw_otp, 'purpose': OTPChallenge.Purpose.LOGIN_OTP},
            format='json',
            HTTP_ORIGIN='https://rec-film-fest-2027.onrender.com',
        ).status_code
        == 403
    )
    otp_csrf = otp_cli.get('/api/auth/csrf/', HTTP_ORIGIN='https://rec-film-fest-2027.onrender.com').json()['csrfToken']
    otp_ok = otp_cli.post(
        '/api/auth/otp/verify/',
        {'email': user.email, 'code': raw_otp, 'purpose': OTPChallenge.Purpose.LOGIN_OTP},
        format='json',
        HTTP_ORIGIN='https://rec-film-fest-2027.onrender.com',
        HTTP_X_CSRFTOKEN=otp_csrf,
    )
    assert otp_ok.status_code == 200
    assert otp_ok.json()['authenticated'] is True

    _, raw_reset = PasswordResetToken.issue(user=user)
    rst_cli = APIClient(enforce_csrf_checks=True)
    assert (
        rst_cli.post(
            '/api/auth/password-reset/confirm/',
            {
                'token': raw_reset,
                'new_password': 'AnotherStrongPassword2027!',
                'confirm_password': 'AnotherStrongPassword2027!',
            },
            format='json',
            HTTP_ORIGIN='https://rec-film-fest-2027.onrender.com',
        ).status_code
        == 403
    )
    rst_csrf = rst_cli.get('/api/auth/csrf/', HTTP_ORIGIN='https://rec-film-fest-2027.onrender.com').json()['csrfToken']
    rst_ok = rst_cli.post(
        '/api/auth/password-reset/confirm/',
        {
            'token': raw_reset,
            'new_password': 'AnotherStrongPassword2027!',
            'confirm_password': 'AnotherStrongPassword2027!',
        },
        format='json',
        HTTP_ORIGIN='https://rec-film-fest-2027.onrender.com',
        HTTP_X_CSRFTOKEN=rst_csrf,
    )
    assert rst_ok.status_code == 200
    assert otp_cli.get('/api/auth/me/').json()['authenticated'] is False
