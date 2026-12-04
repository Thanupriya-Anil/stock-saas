"""Tenant-scoped CRUD ViewSets for inventory catalog, warehouses, and suppliers."""

from rest_framework import permissions

from apps.core.permissions import IsManagerOrReadOnlyForStaff
from apps.core.views import TenantViewSet
from apps.inventory.filters import ProductFilter
from apps.inventory.models import Category, Product, Supplier, Warehouse
from apps.inventory.serializers import (
    CategorySerializer,
    ProductSerializer,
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
