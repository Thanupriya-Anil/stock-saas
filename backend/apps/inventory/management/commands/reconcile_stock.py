"""Management command to verify StockLevel quantities against the StockMovement ledger."""

from collections import defaultdict
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Sum

from apps.inventory.models import StockLevel, StockMovement

ZERO_QTY = Decimal("0.000")


class Command(BaseCommand):
    help = "Recompute each StockLevel quantity from StockMovement and report any mismatches."

    def handle(self, *args, **options):
        expected: dict[tuple[int, int, int], Decimal] = defaultdict(lambda: ZERO_QTY)

        inflows = (
            StockMovement.objects.filter(to_warehouse__isnull=False)
            .values("company_id", "product_id", "to_warehouse_id")
            .annotate(total=Sum("quantity"))
        )
        for row in inflows:
            key = (row["company_id"], row["product_id"], row["to_warehouse_id"])
            expected[key] += row["total"] or ZERO_QTY

        outflows = (
            StockMovement.objects.filter(from_warehouse__isnull=False)
            .values("company_id", "product_id", "from_warehouse_id")
            .annotate(total=Sum("quantity"))
        )
        for row in outflows:
            key = (row["company_id"], row["product_id"], row["from_warehouse_id"])
            expected[key] -= row["total"] or ZERO_QTY

        actual: dict[tuple[int, int, int], Decimal] = {}
        for level in StockLevel.objects.all().values_list(
            "company_id", "product_id", "warehouse_id", "quantity"
        ):
            company_id, product_id, warehouse_id, quantity = level
            actual[(company_id, product_id, warehouse_id)] = quantity

        all_keys = sorted(set(expected.keys()) | set(actual.keys()))
        mismatches = 0

        for key in all_keys:
            company_id, product_id, warehouse_id = key
            ledger_qty = expected.get(key, ZERO_QTY).quantize(ZERO_QTY)
            level_qty = actual.get(key, ZERO_QTY).quantize(ZERO_QTY)
            if ledger_qty != level_qty:
                mismatches += 1
                self.stdout.write(
                    f"MISMATCH company={company_id} product={product_id} "
                    f"warehouse={warehouse_id}: stock_level={level_qty} ledger={ledger_qty}"
                )

        if mismatches:
            raise CommandError(
                f"Stock reconciliation found {mismatches} mismatched row(s).",
                returncode=1,
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Reconciliation passed: {len(all_keys)} stock level row(s) match the ledger."
            )
        )
