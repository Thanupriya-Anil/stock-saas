"""Serializers for categories, products, warehouses, suppliers, stock levels, and movements."""

from rest_framework import serializers

from apps.core.serializers import TenantScopedPrimaryKeyRelatedField
from apps.inventory.models import (
    Category,
    Product,
    StockLevel,
    StockMovement,
    Supplier,
    Warehouse,
)
from apps.inventory.services import record_movement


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


class StockLevelSerializer(serializers.ModelSerializer):
    product_sku = serializers.CharField(source="product.sku", read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)

    class Meta:
        model = StockLevel
        fields = (
            "id",
            "product",
            "product_sku",
            "product_name",
            "warehouse",
            "warehouse_name",
            "quantity",
            "avg_cost",
            "updated_at",
        )
        read_only_fields = fields


class StockMovementSerializer(serializers.ModelSerializer):
    product = TenantScopedPrimaryKeyRelatedField(queryset=Product.objects.all())
    from_warehouse = TenantScopedPrimaryKeyRelatedField(
        queryset=Warehouse.objects.all(),
        required=False,
        allow_null=True,
    )
    to_warehouse = TenantScopedPrimaryKeyRelatedField(
        queryset=Warehouse.objects.all(),
        required=False,
        allow_null=True,
    )
    supplier = TenantScopedPrimaryKeyRelatedField(
        queryset=Supplier.objects.all(),
        required=False,
        allow_null=True,
    )
    unit_cost = serializers.DecimalField(
        max_digits=14,
        decimal_places=4,
        required=False,
        allow_null=True,
    )
    product_sku = serializers.CharField(source="product.sku", read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)
    from_warehouse_name = serializers.CharField(
        source="from_warehouse.name", read_only=True, default=None
    )
    to_warehouse_name = serializers.CharField(
        source="to_warehouse.name", read_only=True, default=None
    )
    supplier_name = serializers.CharField(source="supplier.name", read_only=True, default=None)
    created_by_email = serializers.CharField(source="created_by.email", read_only=True)

    class Meta:
        model = StockMovement
        fields = (
            "id",
            "type",
            "product",
            "product_sku",
            "product_name",
            "from_warehouse",
            "from_warehouse_name",
            "to_warehouse",
            "to_warehouse_name",
            "quantity",
            "unit_cost",
            "reference_no",
            "note",
            "supplier",
            "supplier_name",
            "created_by",
            "created_by_email",
            "created_at",
        )
        read_only_fields = (
            "id",
            "product_sku",
            "product_name",
            "from_warehouse_name",
            "to_warehouse_name",
            "supplier_name",
            "created_by",
            "created_by_email",
            "created_at",
        )

    def create(self, validated_data):
        request = self.context["request"]
        return record_movement(
            company=validated_data["company"],
            user=request.user,
            type=validated_data["type"],
            product=validated_data["product"],
            quantity=validated_data["quantity"],
            from_warehouse=validated_data.get("from_warehouse"),
            to_warehouse=validated_data.get("to_warehouse"),
            unit_cost=validated_data.get("unit_cost"),
            supplier=validated_data.get("supplier"),
            reference_no=validated_data.get("reference_no", ""),
            note=validated_data.get("note", ""),
        )
