"""Role-based access control (RBAC) permissions for tenant endpoints."""

from rest_framework.permissions import SAFE_METHODS, BasePermission

from apps.accounts.models import User


def _user_has_role(request, allowed_roles: tuple[str, ...]) -> bool:
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated or not user.is_active:
        return False
    # Every tenant endpoint requires the user to belong to a company.
    if user.company_id is None:
        return False
    return user.role in allowed_roles


class IsAdmin(BasePermission):
    """Allow access only to active company Admins."""

    message = "Admin role is required for this action."

    def has_permission(self, request, view) -> bool:
        return _user_has_role(request, (User.Role.ADMIN,))


class IsManagerOrAbove(BasePermission):
    """Allow access to active Managers and Admins."""

    message = "Manager or Admin role is required for this action."

    def has_permission(self, request, view) -> bool:
        return _user_has_role(request, (User.Role.ADMIN, User.Role.MANAGER))


class IsStaffOrAbove(BasePermission):
    """Allow access to any active tenant member (Staff, Manager, or Admin)."""

    message = "Active company membership is required."

    def has_permission(self, request, view) -> bool:
        return _user_has_role(
            request,
            (User.Role.ADMIN, User.Role.MANAGER, User.Role.STAFF),
        )


class IsManagerOrReadOnlyForStaff(BasePermission):
    """Staff can read; only Manager or Admin can create, edit, or delete."""

    message = "Manager or Admin role is required to modify this resource."

    def has_permission(self, request, view) -> bool:
        if request.method in SAFE_METHODS:
            return _user_has_role(
                request,
                (User.Role.ADMIN, User.Role.MANAGER, User.Role.STAFF),
            )
        return _user_has_role(request, (User.Role.ADMIN, User.Role.MANAGER))
