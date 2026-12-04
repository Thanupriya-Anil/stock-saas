"""Inventory domain models (catalog, warehouses, suppliers).

StockLevel and StockMovement ledger models are intentionally deferred to Phase 4.
"""

from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models

from apps.core.models import TenantModel


class Category(TenantModel):
    """Product category scoped and unique per company."""

    name = models.CharField(max_length=120)

    class Meta:
        verbose_name_plural = "categories"
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "name"],
                name="uniq_category_company_name",
            )
        ]

    def __str__(self) -> str:
        return self.name


class Product(TenantModel):
    """Catalog SKU item whose SKU is unique within a company (shared DB composite constraint)."""

    sku = models.CharField(max_length=64)
    name = models.CharField(max_length=200)
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name="products",
        null=True,
        blank=True,
    )
    unit_of_measure = models.CharField(max_length=32, default="pcs")
    cost_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    selling_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    reorder_level = models.IntegerField(default=0, validators=[MinValueValidator(0)])
    barcode = models.CharField(max_length=64, blank=True, default="")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "sku"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "sku"],
                name="uniq_product_company_sku",
            )
        ]

    def __str__(self) -> str:
        return f"{self.sku} - {self.name}"


class Warehouse(TenantModel):
    """Physical or logical stock location, unique by name per company."""

    name = models.CharField(max_length=150)
    code = models.CharField(max_length=32, blank=True, default="")
    address = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "name"],
                name="uniq_warehouse_company_name",
            )
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.code})" if self.code else self.name


class Supplier(TenantModel):
    """Vendor / supplier record scoped to a company."""

    name = models.CharField(max_length=150)
    contact_name = models.CharField(max_length=150, blank=True, default="")
    email = models.EmailField(blank=True, default="")
    phone = models.CharField(max_length=32, blank=True, default="")
    address = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name
