"""Inventory-specific RBAC permissions for stock movements."""

from rest_framework.permissions import SAFE_METHODS, BasePermission

from apps.accounts.models import User
from apps.core.permissions import _user_has_role
from apps.inventory.models import StockMovement

MANAGER_ONLY_MOVEMENTS = {
    StockMovement.MovementType.TRANSFER,
    StockMovement.MovementType.ADJUSTMENT,
}


class StockMovementPermission(BasePermission):
    """Any active member can read; Staff can record IN/OUT/RETURN; Manager/Admin for TRANSFER/ADJUSTMENT."""

    message = "TRANSFER and ADJUSTMENT movements require Manager or Admin role."

    def has_permission(self, request, view) -> bool:
        if request.method in SAFE_METHODS:
            return _user_has_role(
                request,
                (User.Role.ADMIN, User.Role.MANAGER, User.Role.STAFF),
            )

        if not _user_has_role(
            request,
            (User.Role.ADMIN, User.Role.MANAGER, User.Role.STAFF),
        ):
            return False

        movement_type = request.data.get("type") if hasattr(request, "data") else None
        if movement_type in MANAGER_ONLY_MOVEMENTS:
            return _user_has_role(request, (User.Role.ADMIN, User.Role.MANAGER))
        return True
