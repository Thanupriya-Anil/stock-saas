"""Tenant-scoped ViewSets for catalog, warehouses, suppliers, stock levels, and movements."""

from rest_framework import permissions

from apps.core.permissions import IsManagerOrReadOnlyForStaff, IsStaffOrAbove
from apps.core.views import TenantViewSet
from apps.inventory.filters import ProductFilter, StockLevelFilter, StockMovementFilter
from apps.inventory.models import (
    Category,
    Product,
    StockLevel,
    StockMovement,
    Supplier,
    Warehouse,
)
from apps.inventory.permissions import StockMovementPermission
from apps.inventory.serializers import (
    CategorySerializer,
    ProductSerializer,
    StockLevelSerializer,
    StockMovementSerializer,
    SupplierSerializer,
    WarehouseSerializer,
)


class CategoryViewSet(TenantViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    permission_classes = [permissions.IsAuthenticated, IsManagerOrReadOnlyForStaff]
    search_fields = ["name"]
    ordering_fields = ["name", "created_at"]
    ordering = ["name"]


class ProductViewSet(TenantViewSet):
    queryset = Product.objects.select_related("category").all()
    serializer_class = ProductSerializer
    permission_classes = [permissions.IsAuthenticated, IsManagerOrReadOnlyForStaff]
    filterset_class = ProductFilter
    search_fields = ["sku", "name", "barcode"]
    ordering_fields = [
        "sku",
        "name",
        "cost_price",
        "selling_price",
        "reorder_level",
        "created_at",
    ]
    ordering = ["name", "sku"]


class WarehouseViewSet(TenantViewSet):
    queryset = Warehouse.objects.all()
    serializer_class = WarehouseSerializer
    permission_classes = [permissions.IsAuthenticated, IsManagerOrReadOnlyForStaff]
    filterset_fields = ["is_active"]
    search_fields = ["name", "code", "address"]
    ordering_fields = ["name", "code", "created_at"]
    ordering = ["name"]


class SupplierViewSet(TenantViewSet):
    queryset = Supplier.objects.all()
    serializer_class = SupplierSerializer
    permission_classes = [permissions.IsAuthenticated, IsManagerOrReadOnlyForStaff]
    filterset_fields = ["is_active"]
    search_fields = ["name", "contact_name", "email", "phone"]
    ordering_fields = ["name", "created_at"]
    ordering = ["name"]


class StockMovementViewSet(TenantViewSet):
    """Append-only stock movement ledger endpoint (create, list, retrieve only)."""

    queryset = StockMovement.objects.select_related(
        "product",
        "from_warehouse",
        "to_warehouse",
        "supplier",
        "created_by",
    ).all()
    serializer_class = StockMovementSerializer
    permission_classes = [permissions.IsAuthenticated, StockMovementPermission]
    http_method_names = ["get", "post", "head", "options"]
    filterset_class = StockMovementFilter
    search_fields = ["reference_no"]
    ordering_fields = ["created_at"]
    ordering = ["-created_at", "-id"]


class StockLevelViewSet(TenantViewSet):
    """Read-only current stock levels per product and warehouse."""

    queryset = StockLevel.objects.select_related("product", "warehouse").all()
    serializer_class = StockLevelSerializer
    permission_classes = [permissions.IsAuthenticated, IsStaffOrAbove]
    http_method_names = ["get", "head", "options"]
    filterset_class = StockLevelFilter
    ordering_fields = ["quantity", "avg_cost", "updated_at"]
    ordering = ["product__sku", "warehouse__name"]
