"""Tenant-safe django-filter FilterSets for inventory and report endpoints."""

import django_filters
from django import forms
from django.db.models import Q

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


class StockSummaryFilter(django_filters.FilterSet):
    warehouse = django_filters.ModelChoiceFilter(
        queryset=tenant_queryset_for(Warehouse),
    )
    category = django_filters.ModelChoiceFilter(
        field_name="product__category",
        queryset=tenant_queryset_for(Category),
    )
    product = django_filters.ModelChoiceFilter(
        queryset=tenant_queryset_for(Product),
    )

    class Meta:
        model = StockLevel
        fields = ["warehouse", "category", "product"]


class LowStockFilter(django_filters.FilterSet):
    category = django_filters.ModelChoiceFilter(
        queryset=tenant_queryset_for(Category),
    )

    class Meta:
        model = Product
        fields = ["category"]


class MovementReportForm(forms.Form):
    def clean(self):
        cleaned = super().clean()
        date_from = cleaned.get("date_from")
        date_to = cleaned.get("date_to")
        if date_from and date_to and date_from > date_to:
            self.add_error("date_from", "date_from cannot be after date_to.")
        return cleaned


class MovementReportFilter(StockMovementFilter):
    """Extends StockMovementFilter with date_from/date_to and a combined warehouse filter."""

    warehouse = django_filters.ModelChoiceFilter(
        queryset=tenant_queryset_for(Warehouse),
        method="filter_warehouse",
    )
    date_from = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    date_to = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")

    class Meta(StockMovementFilter.Meta):
        form = MovementReportForm
        fields = [
            "type",
            "product",
            "warehouse",
            "from_warehouse",
            "to_warehouse",
            "date_from",
            "date_to",
            "created_at",
        ]

    def filter_warehouse(self, queryset, name, value):
        return queryset.filter(Q(from_warehouse=value) | Q(to_warehouse=value))


class ValuationFilter(django_filters.FilterSet):
    warehouse = django_filters.ModelChoiceFilter(
        queryset=tenant_queryset_for(Warehouse),
    )
    category = django_filters.ModelChoiceFilter(
        field_name="product__category",
        queryset=tenant_queryset_for(Category),
    )

    class Meta:
        model = StockLevel
        fields = ["warehouse", "category"]
