from datetime import timedelta
from urllib.parse import quote
from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.audit.services import log_audit_event
from apps.notifications.models import EmailOutbox
from apps.notifications.services import _send_via_provider
from common.permissions import IsSuperOrTechAdmin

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
    outbox = EmailOutbox.objects.create(
        recipient_email=email,
        subject=subject,
        body_text='[OTP code dispatched directly; redacted from outbox archive]',
        template_key=purpose,
        attempts=1,
    )
    try:
        msg_id = _send_via_provider(recipient_email=email, subject=subject, body_text=body)
        outbox.status = EmailOutbox.Status.SENT
        outbox.provider_message_id = msg_id
        outbox.sent_at = timezone.now()
        outbox.save(update_fields=['status', 'provider_message_id', 'sent_at', 'updated_at'])
    except Exception as exc:
        outbox.status = EmailOutbox.Status.FAILED
        outbox.last_error = str(exc)[:500]
        outbox.save(update_fields=['status', 'last_error', 'updated_at'])


def send_password_reset_link_email(*, email: str, raw_token: str) -> None:
    reset_url = f'{settings.FRONTEND_URL}/?reset_token={quote(raw_token)}'
    subject = 'FILM FEST 2027 — Password reset link'
    body = (
        'We received a request to reset your FILM FEST 2027 password.\n\n'
        f'Open this single-use link within {PasswordResetToken.EXPIRY_MINUTES} minutes to set a new password:\n'
        f'{reset_url}\n\n'
        'If you did not request a password reset, you can safely ignore this email.'
    )
    outbox = EmailOutbox.objects.create(
        recipient_email=email,
        subject=subject,
        body_text='[Password reset link dispatched directly; redacted from outbox archive]',
        template_key='PASSWORD_RESET_LINK',
        attempts=1,
    )
    try:
        msg_id = _send_via_provider(recipient_email=email, subject=subject, body_text=body)
        outbox.status = EmailOutbox.Status.SENT
        outbox.provider_message_id = msg_id
        outbox.sent_at = timezone.now()
        outbox.save(update_fields=['status', 'provider_message_id', 'sent_at', 'updated_at'])
    except Exception as exc:
        outbox.status = EmailOutbox.Status.FAILED
        outbox.last_error = str(exc)[:500]
        outbox.save(update_fields=['status', 'last_error', 'updated_at'])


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


class CsrfTokenView(APIView):
    permission_classes = [AllowAny]

    @method_decorator(ensure_csrf_cookie)
    def get(self, request):
        return Response({'detail': 'CSRF cookie set.', 'csrfToken': get_token(request)})


class SignupView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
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


class OTPSendView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'otp_send'

    def post(self, request):
        serializer = OTPSendSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = serializer.validated_data['email'].strip().lower()
        purpose = serializer.validated_data['purpose']

        latest = OTPChallenge.objects.filter(email=email, purpose=purpose).first()
        if latest and (timezone.now() - latest.last_sent_at) < timedelta(
            seconds=OTPChallenge.RESEND_COOLDOWN_SECONDS
        ):
            return Response(
                {'detail': f'Please wait {OTPChallenge.RESEND_COOLDOWN_SECONDS} seconds before requesting another code.'},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        user = User.objects.filter(email=email, is_active=True).first()
        if user:
            _, raw_code = OTPChallenge.issue(user=user, email=email, purpose=purpose)
            send_otp_email(email=email, raw_code=raw_code, purpose=purpose)

        # Generic non-enumerating response
        return Response({
            'detail': 'If the account is eligible, a verification code has been sent.',
            'expires_in_seconds': OTPChallenge.EXPIRY_MINUTES * 60,
            'resend_cooldown_seconds': OTPChallenge.RESEND_COOLDOWN_SECONDS,
        })


class OTPVerifyView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'otp_verify'

    def post(self, request):
        serializer = OTPVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = serializer.validated_data['email'].strip().lower()
        code = serializer.validated_data['code'].strip()
        purpose = serializer.validated_data['purpose']

        challenge = (
            OTPChallenge.objects.select_related('user')
            .filter(email=email, purpose=purpose, consumed_at__isnull=True)
            .order_by('-created_at')
            .first()
        )
        if not challenge or not challenge.verify_and_consume(code):
            return Response(
                {'detail': 'Invalid or expired verification code.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = challenge.user
        if not user or not user.is_active:
            return Response({'detail': 'Invalid or expired verification code.'}, status=status.HTTP_400_BAD_REQUEST)

        if not user.is_verified:
            user.is_verified = True
            user.save(update_fields=['is_verified', 'updated_at'])

        login(request, user)
        return Response({'authenticated': True, 'user': UserPublicSerializer(user).data})


class PasswordResetView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'otp_verify'

    def post(self, request):
        serializer = PasswordResetSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = serializer.validated_data['email'].strip().lower()
        code = serializer.validated_data['code'].strip()
        new_password = serializer.validated_data['new_password']

        challenge = (
            OTPChallenge.objects.select_related('user')
            .filter(
                email=email,
                purpose=OTPChallenge.Purpose.PASSWORD_RESET,
                consumed_at__isnull=True,
            )
            .order_by('-created_at')
            .first()
        )
        if not challenge or not challenge.verify_and_consume(code) or not challenge.user:
            return Response(
                {'detail': 'Invalid or expired reset code.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = challenge.user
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
            reason='Password reset via OTP verification',
        )
        return Response({'detail': 'Password updated successfully. You may now sign in.'})


class PasswordResetRequestView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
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


class PasswordResetConfirmView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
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


class LoginView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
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


class RoleUpdateSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=User.Role.choices)
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')


class AdminUserListView(APIView):
    permission_classes = [IsSuperOrTechAdmin]

    def get(self, request):
        q = (request.query_params.get('q') or '').strip()
        qs = User.objects.all().order_by('role', 'email')
        if q:
            qs = qs.filter(email__icontains=q) | qs.filter(full_name__icontains=q)
        return Response(UserPublicSerializer(qs[:100], many=True).data)


class AdminUserRoleUpdateView(APIView):
    permission_classes = [IsSuperOrTechAdmin]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'admin_write'

    def patch(self, request, user_id):
        target_user = get_object_or_404(User, pk=user_id)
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
        return Response(UserPublicSerializer(target_user).data)
