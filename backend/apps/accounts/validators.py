import re
from django.contrib.auth.password_validation import validate_password as django_validate_password
from django.core.exceptions import ValidationError


def validate_strong_password(password: str, user=None) -> str:
    """Enforce consistent strong password requirements across registration and reset."""
    errors: list[str] = []
    if len(password) < 8:
        errors.append('Password must be at least 8 characters long.')
    if not re.search(r'[A-Z]', password):
        errors.append('Password must include at least one uppercase letter.')
    if not re.search(r'[a-z]', password):
        errors.append('Password must include at least one lowercase letter.')
    if not re.search(r'\d', password):
        errors.append('Password must include at least one number.')
    if not re.search(r'[^A-Za-z0-9]', password):
        errors.append('Password must include at least one special character.')

    if errors:
        raise ValidationError(errors)

    django_validate_password(password, user=user)
    return password
