"""Response serializers for inventory reports and dashboard summary (for OpenAPI & Decimal formatting)."""

from rest_framework import serializers

from apps.inventory.serializers import StockMovementSerializer


class StockSummaryRowSerializer(serializers.Serializer):
    warehouse = serializers.IntegerField(source="warehouse_id")
    warehouse_name = serializers.CharField(source="warehouse.name")
    warehouse_code = serializers.CharField(source="warehouse.code")
    product = serializers.IntegerField(source="product_id")
    product_sku = serializers.CharField(source="product.sku")
    product_name = serializers.CharField(source="product.name")
    category = serializers.IntegerField(source="product.category_id", allow_null=True)
    category_name = serializers.CharField(source="product.category.name", default=None)
    quantity = serializers.DecimalField(max_digits=14, decimal_places=3)
    avg_cost = serializers.DecimalField(max_digits=14, decimal_places=4)
    value = serializers.DecimalField(max_digits=18, decimal_places=2)


class WarehouseTotalSerializer(serializers.Serializer):
    warehouse = serializers.IntegerField(source="warehouse_id")
    warehouse_name = serializers.CharField(source="warehouse__name")
    warehouse_code = serializers.CharField(source="warehouse__code")
    total_quantity = serializers.DecimalField(max_digits=14, decimal_places=3)
    total_value = serializers.DecimalField(max_digits=18, decimal_places=2)


class StockSummaryResponseSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = StockSummaryRowSerializer(many=True)
    warehouse_totals = WarehouseTotalSerializer(many=True)


class LowStockRowSerializer(serializers.Serializer):
    product = serializers.IntegerField(source="id")
    sku = serializers.CharField()
    name = serializers.CharField()
    category = serializers.IntegerField(source="category_id", allow_null=True)
    category_name = serializers.CharField(source="category.name", default=None)
    unit_of_measure = serializers.CharField()
    total_quantity = serializers.DecimalField(max_digits=14, decimal_places=3)
    reorder_level = serializers.IntegerField()
    shortfall = serializers.DecimalField(max_digits=14, decimal_places=3)


class LowStockResponseSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = LowStockRowSerializer(many=True)


class ValuationRowSerializer(serializers.Serializer):
    product = serializers.IntegerField(source="product_id")
    sku = serializers.CharField(source="product__sku")
    name = serializers.CharField(source="product__name")
    category = serializers.IntegerField(source="product__category_id", allow_null=True)
    category_name = serializers.CharField(source="product__category__name", default=None)
    total_quantity = serializers.DecimalField(max_digits=14, decimal_places=3)
    weighted_avg_cost = serializers.DecimalField(max_digits=14, decimal_places=4)
    total_value = serializers.DecimalField(max_digits=18, decimal_places=2)


class ValuationResponseSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = ValuationRowSerializer(many=True)
    grand_total_quantity = serializers.DecimalField(max_digits=14, decimal_places=3)
    grand_total_value = serializers.DecimalField(max_digits=18, decimal_places=2)


class DashboardSummarySerializer(serializers.Serializer):
    total_skus = serializers.IntegerField()
    total_stock_value = serializers.DecimalField(max_digits=18, decimal_places=2)
    low_stock_count = serializers.IntegerField()
    recent_movements = StockMovementSerializer(many=True)
