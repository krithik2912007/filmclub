from typing import Any
from .models import AuditLog


def log_audit_event(
    *,
    actor,
    action: str,
    target_type: str,
    target_id: str | int,
    reason: str = '',
    metadata: dict[str, Any] | None = None,
) -> AuditLog:
    """Create a structured audit log entry for administrative or sensitive actions."""
    return AuditLog.objects.create(
        actor=actor if getattr(actor, 'is_authenticated', False) else None,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        reason=reason,
        metadata=metadata or {},
    )
