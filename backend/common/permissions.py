from rest_framework.permissions import BasePermission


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
    """Allow Finance Admin, Super Admin, Technical Admin, or staff to process refunds and reconciliations."""

    ALLOWED_ROLES = {'SUPER_ADMIN', 'FINANCE_ADMIN', 'TECH_ADMIN'}

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser or user.is_staff:
            return True
        return getattr(user, 'role', '') in self.ALLOWED_ROLES


class IsSuperOrTechAdmin(BasePermission):
    """Restrict user role management and outbox flushing to Super Admin and Technical Admin."""

    ALLOWED_ROLES = {'SUPER_ADMIN', 'TECH_ADMIN'}

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser:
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