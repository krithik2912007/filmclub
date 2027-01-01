from rest_framework.permissions import BasePermission


def is_coordinator_only(user) -> bool:
    """Return True when user is a scoped EVENT_COORDINATOR (without higher Admin/staff flags)."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or user.is_staff:
        return False
    return getattr(user, 'role', '') == 'EVENT_COORDINATOR'


def get_coordinator_event_ids(user) -> list[int]:
    """Return all Event primary keys assigned to the coordinator."""
    if not user or not user.is_authenticated:
        return []
    return list(user.coordinated_events.values_list('id', flat=True))


class IsAnyOperationsAdmin(BasePermission):
    """Allow Super Admin, Finance Admin, Event Coordinator, Technical Admin, or staff."""

    ALLOWED_ROLES = {'SUPER_ADMIN', 'FINANCE_ADMIN', 'EVENT_COORDINATOR', 'TECH_ADMIN'}

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser or user.is_staff:
            return True
        return getattr(user, 'role', '') in self.ALLOWED_ROLES


class IsEventAdmin(BasePermission):
    """Allow Super Admin, Event Coordinator, Technical Admin, or Django staff to manage events."""

    ALLOWED_ROLES = {'SUPER_ADMIN', 'EVENT_COORDINATOR', 'TECH_ADMIN'}

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser or user.is_staff:
            return True
        return getattr(user, 'role', '') in self.ALLOWED_ROLES


class IsFinanceAdmin(BasePermission):
    """Allow Finance Admin, Super Admin, Technical Admin, or staff to inspect finance and run reconciliations."""

    ALLOWED_ROLES = {'SUPER_ADMIN', 'FINANCE_ADMIN', 'TECH_ADMIN'}

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser or user.is_staff:
            return True
        return getattr(user, 'role', '') in self.ALLOWED_ROLES


class IsSuperOrTechAdmin(BasePermission):
    """
    Restrict user role management, site settings, ops health, and outbox flushing strictly to
    Super Admin and Technical Admin (or Django superuser). Bare `is_staff=True` accounts are
    intentionally excluded to preserve least-privilege separation.
    """

    ALLOWED_ROLES = {'SUPER_ADMIN', 'TECH_ADMIN'}

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        return getattr(user, 'role', '') in self.ALLOWED_ROLES


class IsAdminOnly(BasePermission):
    """Restrict admin-only operational actions (e.g. ticket revocation) to Admin/Technical roles."""

    ALLOWED_ROLES = {'SUPER_ADMIN', 'TECH_ADMIN'}

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser or user.is_staff:
            return True
        return getattr(user, 'role', '') in self.ALLOWED_ROLES


class IsCheckInStaff(BasePermission):
    """Allow Volunteers, Event Coordinators, Technical Admins, Super Admins, or staff to scan passes."""

    ALLOWED_ROLES = {'VOLUNTEER', 'EVENT_COORDINATOR', 'TECH_ADMIN', 'SUPER_ADMIN'}

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser or user.is_staff:
            return True
        return getattr(user, 'role', '') in self.ALLOWED_ROLES