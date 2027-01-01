import hashlib
import hmac
import secrets
from datetime import timedelta
from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.db import models, transaction
from django.utils import timezone


class UserManager(BaseUserManager):
    def create_user(self, email: str, password: str | None = None, **extra_fields):
        if not email:
            raise ValueError('Email address is required.')
        normalized = self.normalize_email(email).strip().lower()
        user = self.model(email=normalized, **extra_fields)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_verified', True)
        extra_fields.setdefault('role', User.Role.SUPER_ADMIN)
        if not extra_fields.get('is_staff') or not extra_fields.get('is_superuser'):
            raise ValueError('Superuser must have is_staff=True and is_superuser=True.')
        return self.create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    class Role(models.TextChoices):
        PARTICIPANT = 'PARTICIPANT', 'Participant'
        VOLUNTEER = 'VOLUNTEER', 'Volunteer'
        EVENT_COORDINATOR = 'EVENT_COORDINATOR', 'Event Coordinator'
        FINANCE_ADMIN = 'FINANCE_ADMIN', 'Finance Admin'
        TECH_ADMIN = 'TECH_ADMIN', 'Technical Admin'
        SUPER_ADMIN = 'SUPER_ADMIN', 'Super Admin'

    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=150, blank=True, default='')
    phone = models.CharField(max_length=24, blank=True, default='')
    role = models.CharField(max_length=32, choices=Role.choices, default=Role.PARTICIPANT)
    google_sub = models.CharField(max_length=128, unique=True, null=True, blank=True)
    is_verified = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        indexes = [
            models.Index(fields=['email']),
            models.Index(fields=['role']),
        ]

    def __str__(self) -> str:
        return self.email


class OTPChallenge(models.Model):
    class Purpose(models.TextChoices):
        SIGNUP_VERIFY = 'SIGNUP_VERIFY', 'Signup Verification'
        LOGIN_OTP = 'LOGIN_OTP', 'Login OTP'
        PASSWORD_RESET = 'PASSWORD_RESET', 'Password Reset'

    MAX_ATTEMPTS = 5
    EXPIRY_MINUTES = 5
    RESEND_COOLDOWN_SECONDS = 45

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='otp_challenges',
    )
    email = models.EmailField()
    purpose = models.CharField(max_length=24, choices=Purpose.choices)
    code_hash = models.CharField(max_length=128)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    consumed_at = models.DateTimeField(null=True, blank=True)
    last_sent_at = models.DateTimeField(auto_now_add=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['email', 'purpose', 'created_at']),
        ]

    @staticmethod
    def hash_code(email: str, purpose: str, raw_code: str) -> str:
        secret = settings.SECRET_KEY.encode('utf-8')
        msg = f'{email.strip().lower()}:{purpose}:{raw_code.strip()}'.encode('utf-8')
        return hmac.new(secret, msg, hashlib.sha256).hexdigest()

    @classmethod
    def generate_raw_code(cls) -> str:
        return f'{secrets.randbelow(1_000_000):06d}'

    @classmethod
    def issue(
        cls,
        *,
        user,
        email: str,
        purpose: str,
        enforce_cooldown: bool = False,
    ) -> tuple['OTPChallenge', str]:
        normalized = email.strip().lower()
        raw_code = cls.generate_raw_code()
        now = timezone.now()
        with transaction.atomic():
            if user is not None:
                User.objects.select_for_update().filter(pk=user.pk).exists()
            locked_challenges = list(
                cls.objects.select_for_update()
                .filter(email=normalized, purpose=purpose)
                .order_by('-created_at')[:10]
            )
            if enforce_cooldown and locked_challenges:
                latest = locked_challenges[0]
                if (now - latest.last_sent_at) < timedelta(seconds=cls.RESEND_COOLDOWN_SECONDS):
                    raise ValueError(
                        f'Please wait {cls.RESEND_COOLDOWN_SECONDS} seconds before requesting another code.'
                    )

            # Invalidate any prior unconsumed challenges for same email/purpose
            cls.objects.filter(email=normalized, purpose=purpose, consumed_at__isnull=True).update(
                consumed_at=now
            )
            challenge = cls.objects.create(
                user=user,
                email=normalized,
                purpose=purpose,
                code_hash=cls.hash_code(normalized, purpose, raw_code),
                expires_at=now + timedelta(minutes=cls.EXPIRY_MINUTES),
                last_sent_at=now,
            )
            return challenge, raw_code

    @classmethod
    def verify_and_consume_for(cls, *, email: str, purpose: str, raw_code: str):
        """Atomically lock, verify, and consume the latest active OTP challenge for email+purpose."""
        normalized = email.strip().lower()
        now = timezone.now()
        with transaction.atomic():
            challenge = (
                cls.objects.select_for_update()
                .filter(email=normalized, purpose=purpose, consumed_at__isnull=True)
                .order_by('-created_at')
                .first()
            )
            if not challenge:
                return None
            if challenge.verify_and_consume(raw_code):
                return challenge.user
            return None

    def verify_and_consume(self, raw_code: str) -> bool:
        now = timezone.now()
        with transaction.atomic():
            locked = (
                OTPChallenge.objects.select_for_update()
                .filter(pk=self.pk)
                .first()
            )
            if not locked:
                return False
            if locked.consumed_at is not None or locked.expires_at <= now or locked.attempts >= self.MAX_ATTEMPTS:
                return False

            expected = self.hash_code(locked.email, locked.purpose, raw_code)
            if hmac.compare_digest(locked.code_hash, expected):
                locked.consumed_at = now
                locked.save(update_fields=['consumed_at'])
                self.consumed_at = now
                return True

            locked.attempts += 1
            update_fields = ['attempts']
            if locked.attempts >= self.MAX_ATTEMPTS:
                locked.consumed_at = now
                update_fields.append('consumed_at')
            locked.save(update_fields=update_fields)
            self.attempts = locked.attempts
            self.consumed_at = locked.consumed_at
            return False


class PasswordResetToken(models.Model):
    """Single-use hashed token for email link-based password recovery."""

    EXPIRY_MINUTES = 15

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='password_reset_tokens',
    )
    token_hash = models.CharField(max_length=64, db_index=True)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    @staticmethod
    def hash_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.strip().encode('utf-8')).hexdigest()

    @classmethod
    def issue(cls, *, user) -> tuple['PasswordResetToken', str]:
        now = timezone.now()
        raw_token = secrets.token_urlsafe(32)
        cls.objects.filter(user=user, consumed_at__isnull=True).update(consumed_at=now)
        record = cls.objects.create(
            user=user,
            token_hash=cls.hash_token(raw_token),
            expires_at=now + timedelta(minutes=cls.EXPIRY_MINUTES),
        )
        return record, raw_token

    @classmethod
    def verify_and_consume(cls, raw_token: str):
        token_hash = cls.hash_token(raw_token)
        now = timezone.now()
        with transaction.atomic():
            record = (
                cls.objects.select_for_update()
                .filter(token_hash=token_hash, consumed_at__isnull=True, expires_at__gt=now)
                .first()
            )
            if not record:
                return None
            record.consumed_at = now
            record.save(update_fields=['consumed_at'])
            return record.user
