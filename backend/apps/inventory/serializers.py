"""Serializers for categories, products, warehouses, and suppliers."""

from rest_framework import serializers

from apps.core.serializers import TenantScopedPrimaryKeyRelatedField
from apps.inventory.models import Category, Product, Supplier, Warehouse


def _validate_unique_for_company(serializer, model, field_name: str, value: str, label: str) -> str:
    """Enforce per-company uniqueness cleanly so API callers get 400 instead of 500."""
    cleaned = value.strip()
    request = serializer.context.get("request")
    company = getattr(getattr(request, "user", None), "company", None)
    if company is not None:
        qs = model.objects.filter(company=company, **{field_name: cleaned})
        if serializer.instance is not None:
            qs = qs.exclude(pk=serializer.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(
                f"{label} '{cleaned}' already exists in your company."
            )
    return cleaned


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ("id", "name", "created_at", "updated_at")
        read_only_fields = ("id", "created_at", "updated_at")

    def validate_name(self, value: str) -> str:
        return _validate_unique_for_company(self, Category, "name", value, "Category")


class ProductSerializer(serializers.ModelSerializer):
    category = TenantScopedPrimaryKeyRelatedField(
        queryset=Category.objects.all(),
        required=False,
        allow_null=True,
    )
    category_name = serializers.CharField(source="category.name", read_only=True, default=None)

    class Meta:
        model = Product
        fields = (
            "id",
            "sku",
            "name",
            "category",
            "category_name",
            "unit_of_measure",
            "cost_price",
            "selling_price",
            "reorder_level",
            "barcode",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "category_name", "created_at", "updated_at")

    def validate_sku(self, value: str) -> str:
        return _validate_unique_for_company(self, Product, "sku", value, "SKU")


class WarehouseSerializer(serializers.ModelSerializer):
    class Meta:
        model = Warehouse
        fields = ("id", "name", "code", "address", "is_active", "created_at", "updated_at")
        read_only_fields = ("id", "created_at", "updated_at")

    def validate_name(self, value: str) -> str:
        return _validate_unique_for_company(self, Warehouse, "name", value, "Warehouse")


class SupplierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Supplier
        fields = (
            "id",
            "name",
            "contact_name",
            "email",
            "phone",
            "address",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")
