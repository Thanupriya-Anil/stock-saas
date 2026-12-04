"""Stock engine service layer.

All inventory quantity and weighted-average cost mutations flow through
`record_movement()`. No view, serializer, or task may write StockLevel directly.
"""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from apps.accounts.models import Company
from apps.audit.services import record_audit_log
from apps.inventory.exceptions import InsufficientStockError
from apps.inventory.models import StockLevel, StockMovement

QTY_QUANT = Decimal("0.001")
COST_QUANT = Decimal("0.0001")
ZERO_QTY = Decimal("0.000")
ZERO_COST = Decimal("0.0000")


def _to_decimal(value, field_name: str) -> Decimal:
    if isinstance(value, float):
        raise ValidationError({field_name: ["Use Decimal or string values, not float."]})
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError({field_name: ["Invalid decimal value."]}) from exc


def _validate_entities_and_rules(
    *,
    company,
    type: str,
    product,
    qty: Decimal,
    from_warehouse,
    to_warehouse,
    unit_cost,
    supplier,
) -> Decimal | None:
    if type not in StockMovement.MovementType.values:
        raise ValidationError({"type": [f"Unsupported movement type '{type}'."]})

    if qty <= ZERO_QTY:
        raise ValidationError({"quantity": ["Quantity must be greater than 0."]})

    if product.company_id != company.id:
        raise ValidationError({"product": ["Product does not belong to this company."]})
    if not product.is_active:
        raise ValidationError({"product": ["Inactive product cannot be moved."]})

    for field_name, wh in (("from_warehouse", from_warehouse), ("to_warehouse", to_warehouse)):
        if wh is not None:
            if wh.company_id != company.id:
                raise ValidationError({field_name: ["Warehouse does not belong to this company."]})
            if not wh.is_active:
                raise ValidationError({field_name: ["Inactive warehouse cannot be used."]})

    if supplier is not None and supplier.company_id != company.id:
        raise ValidationError({"supplier": ["Supplier does not belong to this company."]})

    parsed_cost: Decimal | None = None
    if unit_cost is not None:
        parsed_cost = _to_decimal(unit_cost, "unit_cost").quantize(
            COST_QUANT, rounding=ROUND_HALF_UP
        )
        if parsed_cost < ZERO_COST:
            raise ValidationError({"unit_cost": ["Unit cost cannot be negative."]})

    if type == StockMovement.MovementType.PURCHASE_IN:
        if to_warehouse is None:
            raise ValidationError({"to_warehouse": ["Destination warehouse is required."]})
        if from_warehouse is not None:
            raise ValidationError(
                {"from_warehouse": ["Source warehouse must be empty for PURCHASE_IN."]}
            )
        if parsed_cost is None:
            raise ValidationError({"unit_cost": ["Unit cost is required for PURCHASE_IN."]})

    elif type == StockMovement.MovementType.SALE_OUT:
        if from_warehouse is None:
            raise ValidationError({"from_warehouse": ["Source warehouse is required."]})
        if to_warehouse is not None:
            raise ValidationError(
                {"to_warehouse": ["Destination warehouse must be empty for SALE_OUT."]}
            )
        if supplier is not None:
            raise ValidationError({"supplier": ["Supplier is not valid for SALE_OUT."]})

    elif type == StockMovement.MovementType.TRANSFER:
        if from_warehouse is None or to_warehouse is None:
            raise ValidationError(
                {"non_field_errors": ["Both from_warehouse and to_warehouse are required."]}
            )
        if from_warehouse.id == to_warehouse.id:
            raise ValidationError(
                {"to_warehouse": ["Source and destination warehouses must differ."]}
            )
        if supplier is not None:
            raise ValidationError({"supplier": ["Supplier is not valid for TRANSFER."]})

    elif type == StockMovement.MovementType.ADJUSTMENT:
        if (from_warehouse is None) == (to_warehouse is None):
            raise ValidationError(
                {
                    "non_field_errors": [
                        "ADJUSTMENT requires exactly one of from_warehouse or to_warehouse."
                    ]
                }
            )
        if supplier is not None:
            raise ValidationError({"supplier": ["Supplier is not valid for ADJUSTMENT."]})

    elif type == StockMovement.MovementType.RETURN:
        if (from_warehouse is None) == (to_warehouse is None):
            raise ValidationError(
                {
                    "non_field_errors": [
                        "RETURN requires exactly one of from_warehouse or to_warehouse."
                    ]
                }
            )
        if to_warehouse is not None and supplier is not None:
            raise ValidationError(
                {"supplier": ["Supplier is only valid when returning stock from a warehouse."]}
            )

    return parsed_cost


@transaction.atomic
def record_movement(
    *,
    company,
    user,
    type: str,
    product,
    quantity,
    from_warehouse=None,
    to_warehouse=None,
    unit_cost=None,
    supplier=None,
    reference_no: str = "",
    note: str = "",
) -> StockMovement:
    """Validate, lock, update StockLevel(s), append StockMovement, and audit atomically.

    IMPORTANT: This function is the ONLY code allowed to write StockLevel.
    """
    raw_qty = _to_decimal(quantity, "quantity")
    if raw_qty <= Decimal("0"):
        raise ValidationError({"quantity": ["Quantity must be greater than 0."]})
    qty = raw_qty.quantize(QTY_QUANT, rounding=ROUND_HALF_UP)

    parsed_cost = _validate_entities_and_rules(
        company=company,
        type=type,
        product=product,
        qty=qty,
        from_warehouse=from_warehouse,
        to_warehouse=to_warehouse,
        unit_cost=unit_cost,
        supplier=supplier,
    )

    # Ensure StockLevel rows exist before locking. Savepoints guard against concurrent
    # first-time get_or_create races hitting UniqueConstraint in PostgreSQL.
    warehouse_ids = sorted({wh.id for wh in (from_warehouse, to_warehouse) if wh is not None})
    for wh_id in warehouse_ids:
        try:
            with transaction.atomic():
                StockLevel.objects.get_or_create(
                    company=company,
                    product=product,
                    warehouse_id=wh_id,
                    defaults={"quantity": ZERO_QTY, "avg_cost": ZERO_COST},
                )
        except IntegrityError:
            pass

    # Lock StockLevel rows in ascending warehouse_id order so opposite concurrent
    # transfers (A->B and B->A) acquire locks in the same order and never deadlock.
    locked_levels = {
        level.warehouse_id: level
        for level in (
            StockLevel.objects.select_for_update()
            .filter(company=company, product=product, warehouse_id__in=warehouse_ids)
            .order_by("warehouse_id")
        )
    }

    movement_unit_cost = ZERO_COST

    if from_warehouse is not None:
        src = locked_levels[from_warehouse.id]
        new_src_qty = (src.quantity - qty).quantize(QTY_QUANT, rounding=ROUND_HALF_UP)
        allow_negative = Company.objects.values_list("allow_negative_stock", flat=True).get(
            pk=company.id
        )
        if new_src_qty < ZERO_QTY and not allow_negative:
            raise InsufficientStockError(available=src.quantity, requested=qty)

        movement_unit_cost = src.avg_cost
        src.quantity = new_src_qty
        src.save(update_fields=["quantity", "updated_at"])

    if to_warehouse is not None:
        dst = locked_levels[to_warehouse.id]
        if type == StockMovement.MovementType.TRANSFER:
            in_cost = movement_unit_cost
        elif parsed_cost is not None:
            in_cost = parsed_cost
        else:
            in_cost = dst.avg_cost if dst.avg_cost > ZERO_COST else product.cost_price

        movement_unit_cost = in_cost.quantize(COST_QUANT, rounding=ROUND_HALF_UP)

        old_qty = dst.quantity
        old_avg = dst.avg_cost
        new_dst_qty = (old_qty + qty).quantize(QTY_QUANT, rounding=ROUND_HALF_UP)

        if old_qty <= ZERO_QTY or new_dst_qty <= ZERO_QTY:
            new_avg = movement_unit_cost
        else:
            new_avg = (old_qty * old_avg + qty * movement_unit_cost) / new_dst_qty

        dst.quantity = new_dst_qty
        dst.avg_cost = new_avg.quantize(COST_QUANT, rounding=ROUND_HALF_UP)
        dst.save(update_fields=["quantity", "avg_cost", "updated_at"])

    movement = StockMovement.objects.create(
        company=company,
        type=type,
        product=product,
        from_warehouse=from_warehouse,
        to_warehouse=to_warehouse,
        quantity=qty,
        unit_cost=movement_unit_cost,
        reference_no=reference_no,
        note=note,
        supplier=supplier,
        created_by=user,
    )

    record_audit_log(
        company=company,
        actor=user,
        action=f"STOCK_MOVEMENT_{type}",
        entity_type="StockMovement",
        entity_id=movement.id,
        changes={
            "type": type,
            "product_id": product.id,
            "from_warehouse_id": from_warehouse.id if from_warehouse else None,
            "to_warehouse_id": to_warehouse.id if to_warehouse else None,
            "quantity": str(qty),
            "unit_cost": str(movement_unit_cost),
            "reference_no": reference_no,
        },
    )

    return movement
