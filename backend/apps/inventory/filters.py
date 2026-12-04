"""Tenant-safe django-filter FilterSets for inventory endpoints."""

import django_filters

from apps.core.filters import tenant_queryset_for
from apps.inventory.models import Category, Product, StockLevel, StockMovement, Warehouse


class ProductFilter(django_filters.FilterSet):
    category = django_filters.ModelChoiceFilter(
        queryset=tenant_queryset_for(Category),
    )

    class Meta:
        model = Product
        fields = ["category", "is_active"]


class StockMovementFilter(django_filters.FilterSet):
    product = django_filters.ModelChoiceFilter(
        queryset=tenant_queryset_for(Product),
    )
    from_warehouse = django_filters.ModelChoiceFilter(
        queryset=tenant_queryset_for(Warehouse),
    )
    to_warehouse = django_filters.ModelChoiceFilter(
        queryset=tenant_queryset_for(Warehouse),
    )
    created_at = django_filters.DateFromToRangeFilter()

    class Meta:
        model = StockMovement
        fields = ["type", "product", "from_warehouse", "to_warehouse", "created_at"]


class StockLevelFilter(django_filters.FilterSet):
    product = django_filters.ModelChoiceFilter(
        queryset=tenant_queryset_for(Product),
    )
    warehouse = django_filters.ModelChoiceFilter(
        queryset=tenant_queryset_for(Warehouse),
    )

    class Meta:
        model = StockLevel
        fields = ["product", "warehouse"]
