from datetime import timedelta
from urllib.parse import quote
from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from google.auth.exceptions import GoogleAuthError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.services import log_audit_event
from apps.notifications.services import enqueue_sensitive_email
from common.permissions import IsSuperOrTechAdmin
from common.throttling import ResilientScopedRateThrottle

from .models import OTPChallenge, PasswordResetToken, User
from .validators import validate_strong_password


def send_otp_email(*, email: str, raw_code: str, purpose: str) -> None:
    subject_map = {
        OTPChallenge.Purpose.SIGNUP_VERIFY: 'FILM FEST 2027 — Verify your email address',
        OTPChallenge.Purpose.LOGIN_OTP: 'FILM FEST 2027 — Your one-time sign-in code',
        OTPChallenge.Purpose.PASSWORD_RESET: 'FILM FEST 2027 — Password reset verification code',
    }
    subject = subject_map.get(purpose, 'FILM FEST 2027 — Verification code')
    body = (
        f'Your FILM FEST 2027 verification code is: {raw_code}\n\n'
        f'This code expires in {OTPChallenge.EXPIRY_MINUTES} minutes and can be used once.\n'
        'If you did not request this, you can safely ignore this message.'
    )
    enqueue_sensitive_email(
        recipient_email=email,
        subject=subject,
        sensitive_body=body,
        template_key=purpose,
        expires_in_minutes=OTPChallenge.EXPIRY_MINUTES,
    )


def send_password_reset_link_email(*, email: str, raw_token: str) -> None:
    reset_url = f'{settings.FRONTEND_URL}/?reset_token={quote(raw_token)}'
    subject = 'FILM FEST 2027 — Password reset link'
    body = (
        'We received a request to reset your FILM FEST 2027 password.\n\n'
        f'Open this single-use link within {PasswordResetToken.EXPIRY_MINUTES} minutes to set a new password:\n'
        f'{reset_url}\n\n'
        'If you did not request a password reset, you can safely ignore this email.'
    )
    enqueue_sensitive_email(
        recipient_email=email,
        subject=subject,
        sensitive_body=body,
        template_key='PASSWORD_RESET_LINK',
        expires_in_minutes=PasswordResetToken.EXPIRY_MINUTES,
    )


def invalidate_user_sessions(user: User) -> None:
    """Terminate all active Django sessions belonging to a user after password reset."""
    target_uid = str(user.pk)
    for session in Session.objects.filter(expire_date__gt=timezone.now()):
        if str(session.get_decoded().get('_auth_user_id', '')) == target_uid:
            session.delete()


class UserPublicSerializer(serializers.ModelSerializer):
    is_event_admin = serializers.SerializerMethodField()
    is_finance_admin = serializers.SerializerMethodField()
    is_super_or_tech_admin = serializers.SerializerMethodField()
    is_operations_staff = serializers.SerializerMethodField()
    is_checkin_staff = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id',
            'email',
            'full_name',
            'phone',
            'role',
            'is_verified',
            'is_staff',
            'is_superuser',
            'is_event_admin',
            'is_finance_admin',
            'is_super_or_tech_admin',
            'is_operations_staff',
            'is_checkin_staff',
        ]

    def get_is_event_admin(self, obj: User) -> bool:
        return bool(
            obj.is_superuser
            or obj.is_staff
            or obj.role in {User.Role.SUPER_ADMIN, User.Role.EVENT_COORDINATOR, User.Role.TECH_ADMIN}
        )

    def get_is_finance_admin(self, obj: User) -> bool:
        return bool(
            obj.is_superuser
            or obj.is_staff
            or obj.role in {User.Role.SUPER_ADMIN, User.Role.FINANCE_ADMIN, User.Role.TECH_ADMIN}
        )

    def get_is_super_or_tech_admin(self, obj: User) -> bool:
        return bool(
            obj.is_superuser
            or obj.role in {User.Role.SUPER_ADMIN, User.Role.TECH_ADMIN}
        )

    def get_is_operations_staff(self, obj: User) -> bool:
        return bool(
            obj.is_superuser
            or obj.is_staff
            or obj.role
            in {
                User.Role.SUPER_ADMIN,
                User.Role.FINANCE_ADMIN,
                User.Role.EVENT_COORDINATOR,
                User.Role.TECH_ADMIN,
            }
        )

    def get_is_checkin_staff(self, obj: User) -> bool:
        return bool(
            obj.is_superuser
            or obj.is_staff
            or obj.role
            in {
                User.Role.VOLUNTEER,
                User.Role.EVENT_COORDINATOR,
                User.Role.TECH_ADMIN,
                User.Role.SUPER_ADMIN,
            }
        )


class SignupSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    phone = serializers.CharField(max_length=24, required=False, allow_blank=True, default='')
    password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_password(self, value: str) -> str:
        try:
            validate_strong_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages)) from exc
        return value


class OTPSendSerializer(serializers.Serializer):
    email = serializers.EmailField()
    purpose = serializers.ChoiceField(choices=OTPChallenge.Purpose.choices)


class OTPVerifySerializer(serializers.Serializer):
    email = serializers.EmailField()
    code = serializers.CharField(min_length=6, max_length=6)
    purpose = serializers.ChoiceField(
        choices=[OTPChallenge.Purpose.SIGNUP_VERIFY, OTPChallenge.Purpose.LOGIN_OTP],
        default=OTPChallenge.Purpose.SIGNUP_VERIFY,
    )


class PasswordResetSerializer(serializers.Serializer):
    email = serializers.EmailField()
    code = serializers.CharField(min_length=6, max_length=6)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_new_password(self, value: str) -> str:
        try:
            validate_strong_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages)) from exc
        return value


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetConfirmSerializer(serializers.Serializer):
    token = serializers.CharField(trim_whitespace=True, min_length=16, max_length=256)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)
    confirm_password = serializers.CharField(write_only=True, trim_whitespace=False, required=False)

    def validate(self, attrs):
        if 'confirm_password' in attrs and attrs['new_password'] != attrs['confirm_password']:
            raise serializers.ValidationError({'confirm_password': 'Passwords do not match.'})
        try:
            validate_strong_password(attrs['new_password'])
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'new_password': list(exc.messages)}) from exc
        return attrs


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class GoogleLoginSerializer(serializers.Serializer):
    # Strictly accept ONLY the Google ID token; never accept email, user_id, or role from client.
    credential = serializers.CharField(write_only=True, trim_whitespace=True, min_length=20, max_length=4096)


GOOGLE_VALID_ISSUERS = frozenset({'https://accounts.google.com', 'accounts.google.com'})


def _is_allowed_google_email_domain(email: str) -> bool:
    allowed = tuple(getattr(settings, 'GOOGLE_ALLOWED_DOMAINS', ('rajalakshmi.edu.in',)))
    if '*' in allowed:
        return True
    if not allowed or '@' not in email:
        return False
    domain = email.rsplit('@', 1)[1].strip().lower()
    return domain in allowed


def _verify_google_id_token(raw_token: str, expected_client_id: str) -> dict:
    """Verify Google ID token signature, audience, issuer, expiry, and email verification server-side."""
    claims = google_id_token.verify_oauth2_token(
        raw_token,
        google_requests.Request(),
        audience=expected_client_id,
    )
    issuer = str(claims.get('iss') or '').strip()
    if issuer not in GOOGLE_VALID_ISSUERS:
        raise ValueError('Invalid Google token issuer.')
    aud = str(claims.get('aud') or '').strip()
    if aud != expected_client_id:
        raise ValueError('Google token audience mismatch.')
    if not claims.get('sub'):
        raise ValueError('Google token missing subject identifier.')
    if claims.get('email_verified') is not True:
        raise ValueError('Google email address is not verified.')
    email = str(claims.get('email') or '').strip().lower()
    if not email or '@' not in email:
        raise ValueError('Google token missing email address.')
    return claims


class CsrfTokenView(APIView):
    permission_classes = [AllowAny]

    @method_decorator(ensure_csrf_cookie)
    def get(self, request):
        return Response({'detail': 'CSRF cookie set.', 'csrfToken': get_token(request)})


@method_decorator(csrf_protect, name='dispatch')
class SignupView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'otp_send'

    def post(self, request):
        serializer = SignupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = serializer.validated_data['email'].strip().lower()
        full_name = serializer.validated_data['full_name'].strip()
        phone = serializer.validated_data['phone'].strip()
        password = serializer.validated_data['password']

        existing = User.objects.filter(email=email).first()
        if existing:
            if not existing.is_verified:
                existing.full_name = full_name
                existing.phone = phone
                existing.set_password(password)
                existing.save(update_fields=['full_name', 'phone', 'password', 'updated_at'])
                _, raw_code = OTPChallenge.issue(
                    user=existing,
                    email=email,
                    purpose=OTPChallenge.Purpose.SIGNUP_VERIFY,
                )
                send_otp_email(email=email, raw_code=raw_code, purpose=OTPChallenge.Purpose.SIGNUP_VERIFY)
            # Prevent email enumeration: return generic verification-required message
            return Response(
                {
                    'detail': 'Verification code sent if the email is eligible for registration.',
                    'verification_required': True,
                    'expires_in_seconds': OTPChallenge.EXPIRY_MINUTES * 60,
                    'resend_cooldown_seconds': OTPChallenge.RESEND_COOLDOWN_SECONDS,
                },
                status=status.HTTP_201_CREATED,
            )

        user = User.objects.create_user(
            email=email,
            password=password,
            full_name=full_name,
            phone=phone,
            role=User.Role.PARTICIPANT,
            is_verified=False,
        )
        _, raw_code = OTPChallenge.issue(
            user=user,
            email=email,
            purpose=OTPChallenge.Purpose.SIGNUP_VERIFY,
        )
        send_otp_email(email=email, raw_code=raw_code, purpose=OTPChallenge.Purpose.SIGNUP_VERIFY)
        return Response(
            {
                'detail': 'Verification code sent if the email is eligible for registration.',
                'verification_required': True,
                'expires_in_seconds': OTPChallenge.EXPIRY_MINUTES * 60,
                'resend_cooldown_seconds': OTPChallenge.RESEND_COOLDOWN_SECONDS,
            },
            status=status.HTTP_201_CREATED,
        )


@method_decorator(csrf_protect, name='dispatch')
class OTPSendView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'otp_send'

    def post(self, request):
        serializer = OTPSendSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = serializer.validated_data['email'].strip().lower()
        purpose = serializer.validated_data['purpose']

        user = User.objects.filter(email=email, is_active=True).first()
        if user:
            try:
                _, raw_code = OTPChallenge.issue(
                    user=user,
                    email=email,
                    purpose=purpose,
                    enforce_cooldown=True,
                )
            except ValueError as exc:
                return Response({'detail': str(exc)}, status=status.HTTP_429_TOO_MANY_REQUESTS)
            send_otp_email(email=email, raw_code=raw_code, purpose=purpose)

        # Generic non-enumerating response
        return Response({
            'detail': 'If the account is eligible, a verification code has been sent.',
            'expires_in_seconds': OTPChallenge.EXPIRY_MINUTES * 60,
            'resend_cooldown_seconds': OTPChallenge.RESEND_COOLDOWN_SECONDS,
        })


@method_decorator(csrf_protect, name='dispatch')
class OTPVerifyView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'otp_verify'

    def post(self, request):
        serializer = OTPVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = serializer.validated_data['email'].strip().lower()
        code = serializer.validated_data['code'].strip()
        purpose = serializer.validated_data['purpose']

        user = OTPChallenge.verify_and_consume_for(email=email, purpose=purpose, raw_code=code)
        if not user or not user.is_active:
            return Response(
                {'detail': 'Invalid or expired verification code.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            locked_user = User.objects.select_for_update().get(pk=user.pk)
            if not locked_user.is_verified:
                locked_user.is_verified = True
                locked_user.save(update_fields=['is_verified', 'updated_at'])

        login(request, locked_user)
        return Response({'authenticated': True, 'user': UserPublicSerializer(locked_user).data})


@method_decorator(csrf_protect, name='dispatch')
class PasswordResetView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'otp_verify'

    def post(self, request):
        serializer = PasswordResetSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = serializer.validated_data['email'].strip().lower()
        code = serializer.validated_data['code'].strip()
        new_password = serializer.validated_data['new_password']

        user = OTPChallenge.verify_and_consume_for(
            email=email,
            purpose=OTPChallenge.Purpose.PASSWORD_RESET,
            raw_code=code,
        )
        if not user or not user.is_active:
            return Response(
                {'detail': 'Invalid or expired reset code.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            locked_user = User.objects.select_for_update().get(pk=user.pk)
            locked_user.set_password(new_password)
            if not locked_user.is_verified:
                locked_user.is_verified = True
            locked_user.save(update_fields=['password', 'is_verified', 'updated_at'])
        invalidate_user_sessions(locked_user)
        log_audit_event(
            actor=user,
            action='PASSWORD_RESET_COMPLETED',
            target_type='User',
            target_id=user.id,
            reason='Password reset via OTP verification',
        )
        return Response({'detail': 'Password updated successfully. You may now sign in.'})


@method_decorator(csrf_protect, name='dispatch')
class PasswordResetRequestView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'password_reset'

    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email'].strip().lower()
        user = User.objects.filter(email=email, is_active=True).first()
        if user:
            _, raw_token = PasswordResetToken.issue(user=user)
            send_password_reset_link_email(email=email, raw_token=raw_token)
            log_audit_event(
                actor=None,
                action='PASSWORD_RESET_REQUESTED',
                target_type='User',
                target_id=user.id,
                reason='Password reset link dispatched',
            )
        return Response({
            'detail': 'If an account with that email exists, a secure password reset link has been sent.',
            'expires_in_seconds': PasswordResetToken.EXPIRY_MINUTES * 60,
        })


@method_decorator(csrf_protect, name='dispatch')
class PasswordResetConfirmView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'password_reset_confirm'

    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        raw_token = serializer.validated_data['token']
        new_password = serializer.validated_data['new_password']

        user = PasswordResetToken.verify_and_consume(raw_token)
        if not user or not user.is_active:
            return Response(
                {'detail': 'This password reset link is invalid or has expired.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user.set_password(new_password)
        if not user.is_verified:
            user.is_verified = True
        user.save(update_fields=['password', 'is_verified', 'updated_at'])
        invalidate_user_sessions(user)
        log_audit_event(
            actor=user,
            action='PASSWORD_RESET_COMPLETED',
            target_type='User',
            target_id=user.id,
            reason='Password reset via single-use email link',
        )
        return Response({'detail': 'Password updated successfully. Please sign in with your new password.'})


@method_decorator(csrf_protect, name='dispatch')
class LoginView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'login'

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email'].strip().lower()
        password = serializer.validated_data['password']

        user = authenticate(request, username=email, password=password)
        if not user or not user.is_active:
            return Response(
                {'detail': 'Invalid email or password.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        if not user.is_verified and not (user.is_staff or user.is_superuser):
            return Response(
                {
                    'detail': 'Please verify your email address with the OTP code before signing in.',
                    'verification_required': True,
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        login(request, user)
        return Response({'authenticated': True, 'user': UserPublicSerializer(user).data})


@method_decorator(csrf_protect, name='dispatch')
class GoogleLoginView(APIView):
    """Verify Google ID token server-side and issue a standard Django session cookie."""

    permission_classes = [AllowAny]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'google_login'

    def post(self, request):
        expected_client_id = (getattr(settings, 'GOOGLE_OAUTH_CLIENT_ID', '') or '').strip()
        if not expected_client_id or 'replace-with' in expected_client_id.lower():
            return Response(
                {'detail': 'Google Sign-In is not configured on the server yet.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        serializer = GoogleLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        raw_token = serializer.validated_data['credential']

        try:
            claims = _verify_google_id_token(raw_token, expected_client_id)
        except (ValueError, GoogleAuthError):
            return Response(
                {'detail': 'Invalid or expired Google sign-in token. Please try again.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        google_sub = str(claims['sub']).strip()
        email = str(claims['email']).strip().lower()
        google_name = str(claims.get('name') or '').strip()[:150]

        if not _is_allowed_google_email_domain(email):
            allowed = tuple(getattr(settings, 'GOOGLE_ALLOWED_DOMAINS', ('rajalakshmi.edu.in',)))
            domain_label = ', '.join(f'@{d}' for d in allowed) if allowed else 'authorized college domains'
            return Response(
                {
                    'detail': (
                        f'Google Sign-In is restricted to {domain_label} email accounts. '
                        'Please use your college Google account or sign in with email OTP.'
                    )
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        linked_existing = False
        created_new = False

        try:
            with transaction.atomic():
                user = User.objects.select_for_update().filter(google_sub=google_sub).first()
                if user is None:
                    existing_by_email = User.objects.select_for_update().filter(email=email).first()
                    if existing_by_email is not None:
                        if not existing_by_email.is_active:
                            return Response(
                                {'detail': 'This account is inactive. Please contact the organizers.'},
                                status=status.HTTP_403_FORBIDDEN,
                            )
                        if existing_by_email.google_sub and existing_by_email.google_sub != google_sub:
                            return Response(
                                {
                                    'detail': (
                                        'This email is already linked to a different Google account. '
                                        'Please sign in using email OTP or contact the organizers.'
                                    )
                                },
                                status=status.HTTP_409_CONFLICT,
                            )
                        existing_by_email.google_sub = google_sub
                        update_fields = ['google_sub', 'updated_at']
                        if not existing_by_email.is_verified:
                            existing_by_email.is_verified = True
                            update_fields.append('is_verified')
                        if not existing_by_email.full_name and google_name:
                            existing_by_email.full_name = google_name
                            update_fields.append('full_name')
                        # Strictly preserve role, is_staff, is_superuser, phone, bookings, payments, tickets.
                        existing_by_email.save(update_fields=update_fields)
                        user = existing_by_email
                        linked_existing = True
                    else:
                        user = User.objects.create_user(
                            email=email,
                            password=None,
                            full_name=google_name,
                            role=User.Role.PARTICIPANT,
                            is_verified=True,
                            is_staff=False,
                            is_superuser=False,
                            google_sub=google_sub,
                        )
                        created_new = True
                else:
                    if not user.is_active:
                        return Response(
                            {'detail': 'This account is inactive. Please contact the organizers.'},
                            status=status.HTTP_403_FORBIDDEN,
                        )
                    # Note: do NOT overwrite email/role if changed externally; enforce domain check on token email above.
                    if not user.is_verified:
                        user.is_verified = True
                        user.save(update_fields=['is_verified', 'updated_at'])
        except IntegrityError:
            return Response(
                {'detail': 'Could not complete Google Sign-In due to a concurrent update. Please retry.'},
                status=status.HTTP_409_CONFLICT,
            )

        login(request, user)
        log_audit_event(
            actor=user,
            action='GOOGLE_LOGIN_LINKED' if linked_existing else 'GOOGLE_LOGIN_SUCCESS',
            target_type='User',
            target_id=user.id,
            reason='Linked verified Google identity to existing account'
            if linked_existing
            else ('Created participant account via Google Sign-In' if created_new else 'Signed in via Google'),
            metadata={'linked_existing': linked_existing, 'created_new': created_new},
        )
        return Response({'authenticated': True, 'user': UserPublicSerializer(user).data})


@method_decorator(csrf_protect, name='dispatch')
class LogoutView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        logout(request)
        return Response({'authenticated': False})


class MeView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        if not request.user or not request.user.is_authenticated:
            return Response({'authenticated': False, 'user': None})
        return Response({'authenticated': True, 'user': UserPublicSerializer(request.user).data})


class AdminUserSerializer(UserPublicSerializer):
    coordinated_events = serializers.SerializerMethodField()

    class Meta(UserPublicSerializer.Meta):
        fields = [*UserPublicSerializer.Meta.fields, 'coordinated_events']

    def get_coordinated_events(self, obj: User) -> list[dict[str, object]]:
        return [
            {
                'id': ev.id,
                'slug': ev.slug,
                'official_name': ev.official_name,
            }
            for ev in obj.coordinated_events.all()
        ]


class RoleUpdateSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=User.Role.choices)
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')


class AdminUserListView(APIView):
    permission_classes = [IsSuperOrTechAdmin]

    def get(self, request):
        q = (request.query_params.get('q') or '').strip()
        qs = User.objects.prefetch_related('coordinated_events').order_by('role', 'email')
        if q:
            qs = qs.filter(email__icontains=q) | qs.filter(full_name__icontains=q)
        wants_pagination = 'page' in request.query_params or 'page_size' in request.query_params
        if wants_pagination:
            try:
                page = max(1, int(request.query_params.get('page', 1)))
            except (TypeError, ValueError):
                page = 1
            try:
                page_size = min(100, max(1, int(request.query_params.get('page_size', 25))))
            except (TypeError, ValueError):
                page_size = 25
            total = qs.count()
            offset = (page - 1) * page_size
            items = list(qs[offset : offset + page_size])
            return Response(
                {
                    'count': total,
                    'page': page,
                    'page_size': page_size,
                    'results': AdminUserSerializer(items, many=True).data,
                }
            )
        return Response(AdminUserSerializer(qs[:100], many=True).data)


class AdminUserRoleUpdateView(APIView):
    permission_classes = [IsSuperOrTechAdmin]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'admin_write'

    def patch(self, request, user_id):
        target_user = get_object_or_404(User.objects.prefetch_related('coordinated_events'), pk=user_id)
        serializer = RoleUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        new_role = serializer.validated_data['role']
        if target_user.id == request.user.id and new_role not in {User.Role.SUPER_ADMIN, User.Role.TECH_ADMIN}:
            return Response(
                {'detail': 'You cannot demote your own Super/Tech Admin privileges.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        old_role = target_user.role
        target_user.role = new_role
        target_user.save(update_fields=['role', 'updated_at'])

        log_audit_event(
            actor=request.user,
            action='USER_ROLE_UPDATED',
            target_type='User',
            target_id=str(target_user.id),
            reason=serializer.validated_data['reason'],
            metadata={
                'email': target_user.email,
                'old_role': old_role,
                'previous_role': old_role,
                'new_role': new_role,
            },
        )
        return Response(AdminUserSerializer(target_user).data)
