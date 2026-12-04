"""Tenant-safe django-filter FilterSets for inventory endpoints."""

import django_filters

from apps.core.filters import tenant_queryset_for
from apps.inventory.models import Category, Product


class ProductFilter(django_filters.FilterSet):
    category = django_filters.ModelChoiceFilter(
        queryset=tenant_queryset_for(Category),
    )

    class Meta:
        model = Product
        fields = ["category", "is_active"]
