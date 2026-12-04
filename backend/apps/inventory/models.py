"""Inventory domain models (catalog, warehouses, suppliers).

StockLevel and StockMovement ledger models are intentionally deferred to Phase 4.
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from apps.core.models import TenantModel, TenantQuerySet
from apps.inventory.exceptions import ImmutableLedgerError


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


class StockLevel(TenantModel):
    """Denormalized current on-hand quantity and weighted average cost per product & warehouse.

    NOTE: No CHECK (quantity >= 0) constraint at the DB level because negative stock
    is controlled per-tenant via Company.allow_negative_stock.
    """

    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="stock_levels",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="stock_levels",
    )
    quantity = models.DecimalField(
        max_digits=14,
        decimal_places=3,
        default=Decimal("0.000"),
    )
    avg_cost = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        default=Decimal("0.0000"),
    )

    class Meta:
        ordering = ["product__sku", "warehouse__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "product", "warehouse"],
                name="uniq_stocklevel_company_product_warehouse",
            )
        ]

    def __str__(self) -> str:
        return f"{self.product_id}@{self.warehouse_id}: {self.quantity}"


class ImmutableMovementQuerySet(TenantQuerySet):
    """Blocks bulk update/delete on StockMovement so the ledger stays append-only."""

    def update(self, **kwargs):
        raise ImmutableLedgerError("StockMovement records are immutable and cannot be updated.")

    def delete(self):
        raise ImmutableLedgerError("StockMovement records are immutable and cannot be deleted.")


class StockMovement(TenantModel):
    """Immutable append-only ledger of every stock movement."""

    class MovementType(models.TextChoices):
        PURCHASE_IN = "PURCHASE_IN", "Purchase In"
        SALE_OUT = "SALE_OUT", "Sale Out"
        TRANSFER = "TRANSFER", "Transfer"
        ADJUSTMENT = "ADJUSTMENT", "Adjustment"
        RETURN = "RETURN", "Return"

    type = models.CharField(max_length=20, choices=MovementType.choices)
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="stock_movements",
    )
    from_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="outgoing_movements",
        null=True,
        blank=True,
    )
    to_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="incoming_movements",
        null=True,
        blank=True,
    )
    quantity = models.DecimalField(
        max_digits=14,
        decimal_places=3,
        validators=[MinValueValidator(Decimal("0.001"))],
    )
    unit_cost = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        default=Decimal("0.0000"),
        validators=[MinValueValidator(Decimal("0.0000"))],
    )
    reference_no = models.CharField(max_length=100, blank=True, default="")
    note = models.TextField(blank=True, default="")
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.PROTECT,
        related_name="stock_movements",
        null=True,
        blank=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="stock_movements",
    )

    objects = ImmutableMovementQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["company", "created_at"], name="idx_movement_company_created"),
            models.Index(fields=["company", "product"], name="idx_movement_company_product"),
            models.Index(fields=["company", "type"], name="idx_movement_company_type"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=Decimal("0.000")),
                name="chk_stockmovement_quantity_gt_0",
            )
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding or self.pk is not None:
            raise ImmutableLedgerError(
                "StockMovement records are immutable and cannot be modified."
            )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ImmutableLedgerError("StockMovement records are immutable and cannot be deleted.")

    def __str__(self) -> str:
        return f"{self.type} {self.quantity} x {self.product_id}"
