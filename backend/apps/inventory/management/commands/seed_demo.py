"""Management command to seed deterministic multi-tenant demo data via record_movement()."""

import io
import random
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import models, transaction
from django.db.models import F, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.accounts.models import Company, Invitation, User
from apps.audit.models import AuditLog
from apps.inventory.models import (
    Category,
    Product,
    StockLevel,
    StockMovement,
    Supplier,
    Warehouse,
)
from apps.inventory.services import record_movement

DEMO_PASSWORD = "DemoPass123!"
RANDOM_SEED = 20261204

ACME_CATEGORIES = [
    "Electronics",
    "Fasteners",
    "Packaging",
    "Safety Gear",
    "Tools",
    "Consumables",
]

ACME_WAREHOUSES = [
    ("Central Hub", "WH-MAIN", "100 Harbor Blvd, Seattle, WA"),
    ("East Fulfillment", "WH-EAST", "450 Commerce Pkwy, Newark, NJ"),
    ("West Depot", "WH-WEST", "820 Logistics Way, Reno, NV"),
]

ACME_SUPPLIERS = [
    ("Apex Components Ltd", "Clara Vance", "orders@apexcomp.example", "555-0101"),
    ("Pacific Packaging Co", "David Kim", "sales@pacpack.example", "555-0102"),
    ("Nordic Tooling GmbH", "Lukas Lind", "supply@nordictool.example", "555-0103"),
    ("Vanguard Safety Supply", "Maya Brooks", "hello@vanguardsafe.example", "555-0104"),
]

# 30 realistic products across the 6 categories.
# Indices 24..29 (last 6) are kept at or below reorder_level for low-stock visibility.
ACME_PRODUCTS = [
    ("ELEC-101", "24V Industrial Power Supply", "Electronics", "pcs", "42.00", "75.00", 10),
    ("ELEC-102", "Optical Proximity Sensor", "Electronics", "pcs", "18.50", "34.00", 15),
    ("ELEC-103", "DIN Rail Terminal Block (10pk)", "Electronics", "pack", "9.25", "18.00", 20),
    ("ELEC-104", "Shielded Ethernet Patch 5m", "Electronics", "pcs", "6.40", "14.50", 25),
    ("ELEC-105", "Stepper Motor NEMA 23", "Electronics", "pcs", "31.00", "58.00", 8),
    ("FAST-201", "M8 Stainless Hex Bolt (100pk)", "Fasteners", "box", "11.00", "22.00", 20),
    ("FAST-202", "M8 Nylon Lock Nut (100pk)", "Fasteners", "box", "7.50", "15.00", 20),
    ("FAST-203", "M6 Socket Head Cap Screw (100pk)", "Fasteners", "box", "9.00", "18.50", 15),
    ("FAST-204", "Heavy Duty Anchor Bolt 12mm", "Fasteners", "pcs", "2.10", "4.50", 40),
    ("FAST-205", "Flat Washer Assortment Kit", "Fasteners", "kit", "14.00", "28.00", 10),
    ("PACK-301", "Corrugated Shipping Box 18x12x10", "Packaging", "pcs", "1.45", "3.20", 50),
    ("PACK-302", "Heavy-Duty Packing Tape 48mm", "Packaging", "roll", "2.20", "4.90", 40),
    ("PACK-303", "Stretch Pallet Wrap 500mm", "Packaging", "roll", "13.50", "26.00", 12),
    ("PACK-304", "Anti-Static Bubble Pouch", "Packaging", "pack", "16.00", "32.00", 15),
    ("PACK-305", "Thermal Shipping Labels (1000)", "Packaging", "roll", "8.75", "17.50", 18),
    ("SAFE-401", "Cut-Resistant Work Gloves L", "Safety Gear", "pair", "5.80", "12.00", 25),
    ("SAFE-402", "ANSI Z87 Safety Goggles", "Safety Gear", "pcs", "7.20", "15.50", 20),
    ("SAFE-403", "High-Visibility Vest XL", "Safety Gear", "pcs", "9.60", "21.00", 15),
    ("SAFE-404", "Steel-Toe Safety Boots 10", "Safety Gear", "pair", "54.00", "98.00", 6),
    ("TOOL-501", "Digital Torque Wrench 3/8in", "Tools", "pcs", "68.00", "129.00", 5),
    ("TOOL-502", "Precision Hex Key Set", "Tools", "set", "19.00", "38.00", 10),
    ("TOOL-503", "Cordless Impact Driver Kit", "Tools", "kit", "112.00", "199.00", 4),
    ("CONS-601", "Synthetic Gear Lubricant 1L", "Consumables", "bottle", "14.20", "27.50", 12),
    ("CONS-602", "Isopropyl Electronics Cleaner", "Consumables", "can", "6.80", "14.00", 15),
    # Low-stock cohort (6 products intentionally kept <= reorder_level)
    ("ELEC-106", "PLC Relay Module 8-Ch", "Electronics", "pcs", "48.00", "89.00", 25),
    ("FAST-206", "Titanium Flange Stud M10", "Fasteners", "pcs", "4.80", "9.50", 30),
    ("PACK-306", "Reinforced Kraft Gummed Tape", "Packaging", "roll", "4.10", "8.90", 20),
    ("SAFE-405", "N95 Particulate Respirator (20pk)", "Safety Gear", "box", "21.00", "39.00", 18),
    ("TOOL-504", "Laser Distance Meter 50m", "Tools", "pcs", "44.00", "85.00", 12),
    ("CONS-603", "Thermal Paste Syringe 10g", "Consumables", "pcs", "7.90", "16.00", 15),
]

LOW_STOCK_SKUS = {"ELEC-106", "FAST-206", "PACK-306", "SAFE-405", "TOOL-504", "CONS-603"}


class Command(BaseCommand):
    help = "Seed repeatable multi-tenant demo data via record_movement()."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete the two demo companies (Acme Traders & Globex Supplies) before seeding.",
        )

    def handle(self, *args, **options):
        if options["reset"]:
            self._reset_demo_tenants()

        acme, acme_users, acme_products, acme_whs, acme_sups = self._seed_acme_catalog()
        globex, globex_admin, globex_prods, globex_wh, globex_sup = self._seed_globex_catalog()

        if not StockMovement.objects.filter(
            company=acme, reference_no__startswith="DEMO-"
        ).exists():
            self._seed_acme_movements(acme, acme_users, acme_products, acme_whs, acme_sups)

        if not StockMovement.objects.filter(
            company=globex, reference_no__startswith="DEMO-"
        ).exists():
            self._seed_globex_movements(globex, globex_admin, globex_prods, globex_wh, globex_sup)

        reconcile_buf = io.StringIO()
        call_command("reconcile_stock", stdout=reconcile_buf)
        reconcile_msg = reconcile_buf.getvalue().strip()

        low_stock_count = (
            Product.objects.filter(company=acme, is_active=True)
            .annotate(total_qty=Coalesce(Sum("stock_levels__quantity"), Value(Decimal("0.000"))))
            .filter(total_qty__lte=F("reorder_level"))
            .count()
        )
        acme_movements_count = StockMovement.objects.filter(company=acme).count()

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Demo data seeded successfully."))
        self.stdout.write(f"Reconciliation: {reconcile_msg}")
        self.stdout.write("--- Acme Traders Summary ---")
        self.stdout.write(f"Users: {User.objects.filter(company=acme).count()}")
        self.stdout.write(f"Products: {Product.objects.filter(company=acme).count()}")
        self.stdout.write(f"Movements: {acme_movements_count}")
        self.stdout.write(f"Low-stock products: {low_stock_count}")
        self.stdout.write("--- Demo Credentials (password: DemoPass123!) ---")
        self.stdout.write("  Acme Admin   : admin@acme.test   / DemoPass123!")
        self.stdout.write("  Acme Manager : manager@acme.test / DemoPass123!")
        self.stdout.write("  Acme Staff   : staff@acme.test   / DemoPass123!")
        self.stdout.write("  Globex Admin : admin@globex.test / DemoPass123!")

    @transaction.atomic
    def _reset_demo_tenants(self):
        demo_companies = list(Company.objects.filter(slug__in=["acme-traders", "globex-supplies"]))
        if not demo_companies:
            return
        # Delete in dependency order; bypass Python-level immutability guard ONLY for --reset.
        AuditLog.objects.filter(company__in=demo_companies).delete()
        models.QuerySet.delete(StockMovement.objects.filter(company__in=demo_companies))
        StockLevel.objects.filter(company__in=demo_companies).delete()
        Product.objects.filter(company__in=demo_companies).delete()
        Category.objects.filter(company__in=demo_companies).delete()
        Warehouse.objects.filter(company__in=demo_companies).delete()
        Supplier.objects.filter(company__in=demo_companies).delete()
        Invitation.objects.filter(company__in=demo_companies).delete()
        User.objects.filter(company__in=demo_companies).delete()
        Company.objects.filter(id__in=[c.id for c in demo_companies]).delete()

    @transaction.atomic
    def _seed_acme_catalog(self):
        acme, _ = Company.objects.get_or_create(
            slug="acme-traders",
            defaults={
                "name": "Acme Traders",
                "allow_negative_stock": False,
                "currency": "USD",
            },
        )
        users = {}
        for email, full_name, role in (
            ("admin@acme.test", "Alex Rivera", User.Role.ADMIN),
            ("manager@acme.test", "Morgan Chen", User.Role.MANAGER),
            ("staff@acme.test", "Sam Patel", User.Role.STAFF),
        ):
            user, created = User.objects.get_or_create(
                email=email,
                defaults={
                    "full_name": full_name,
                    "company": acme,
                    "role": role,
                },
            )
            if created:
                user.set_password(DEMO_PASSWORD)
                user.save(update_fields=["password"])
            users[role] = user

        categories = {}
        for cat_name in ACME_CATEGORIES:
            cat, _ = Category.objects.get_or_create(company=acme, name=cat_name)
            categories[cat_name] = cat

        warehouses = []
        for name, code, address in ACME_WAREHOUSES:
            wh, _ = Warehouse.objects.get_or_create(
                company=acme,
                name=name,
                defaults={"code": code, "address": address},
            )
            warehouses.append(wh)

        suppliers = []
        for name, contact, email, phone in ACME_SUPPLIERS:
            sup, _ = Supplier.objects.get_or_create(
                company=acme,
                name=name,
                defaults={"contact_name": contact, "email": email, "phone": phone},
            )
            suppliers.append(sup)

        products = []
        for idx, (sku, name, cat_name, unit, cost, sell, reorder) in enumerate(ACME_PRODUCTS, 1):
            prod, _ = Product.objects.get_or_create(
                company=acme,
                sku=sku,
                defaults={
                    "name": name,
                    "category": categories[cat_name],
                    "unit_of_measure": unit,
                    "cost_price": Decimal(cost),
                    "selling_price": Decimal(sell),
                    "reorder_level": reorder,
                    "barcode": f"890100000{idx:03d}",
                },
            )
            products.append(prod)

        return acme, users, products, warehouses, suppliers

    @transaction.atomic
    def _seed_globex_catalog(self):
        globex, _ = Company.objects.get_or_create(
            slug="globex-supplies",
            defaults={
                "name": "Globex Supplies",
                "allow_negative_stock": False,
                "currency": "USD",
            },
        )
        admin, created = User.objects.get_or_create(
            email="admin@globex.test",
            defaults={
                "full_name": "Grace Vance",
                "company": globex,
                "role": User.Role.ADMIN,
            },
        )
        if created:
            admin.set_password(DEMO_PASSWORD)
            admin.save(update_fields=["password"])

        cat, _ = Category.objects.get_or_create(company=globex, name="Industrial")
        wh, _ = Warehouse.objects.get_or_create(
            company=globex,
            name="Globex Dock",
            defaults={"code": "GLX-1", "address": "99 Industrial Pkwy"},
        )
        sup, _ = Supplier.objects.get_or_create(
            company=globex,
            name="Globex Partner",
            defaults={"contact_name": "Hank Hill", "email": "vendor@globex.example"},
        )
        products = []
        for sku, name, cost, sell, reorder in (
            ("GLX-001", "Hydraulic Valve", "85.00", "145.00", 10),
            ("GLX-002", "Braided Hose 2m", "22.00", "40.00", 15),
            ("GLX-003", "Pressure Gauge", "19.50", "35.00", 8),
        ):
            prod, _ = Product.objects.get_or_create(
                company=globex,
                sku=sku,
                defaults={
                    "name": name,
                    "category": cat,
                    "unit_of_measure": "pcs",
                    "cost_price": Decimal(cost),
                    "selling_price": Decimal(sell),
                    "reorder_level": reorder,
                },
            )
            products.append(prod)

        return globex, admin, products, wh, sup

    def _seed_acme_movements(self, acme, users, products, warehouses, suppliers):
        rng = random.Random(RANDOM_SEED)
        base_now = timezone.now().replace(microsecond=0)

        healthy_products = [p for p in products if p.sku not in LOW_STOCK_SKUS]
        low_products = [p for p in products if p.sku in LOW_STOCK_SKUS]
        all_actors = [users[User.Role.ADMIN], users[User.Role.MANAGER], users[User.Role.STAFF]]
        mgr_or_admin = [users[User.Role.ADMIN], users[User.Role.MANAGER]]

        # Track in-memory warehouse balances so random outflows stay >= 0 chronologically.
        balances: dict[tuple[int, int], Decimal] = {
            (p.id, w.id): Decimal("0") for p in products for w in warehouses
        }
        seq = 0

        def emit(*, days_ago: int, hour: int, actor, mtype: str, prod, **kwargs):
            nonlocal seq
            seq += 1
            dt = base_now - timedelta(days=days_ago, hours=hour)
            with patch("django.utils.timezone.now", return_value=dt):
                record_movement(
                    company=acme,
                    user=actor,
                    type=mtype,
                    product=prod,
                    reference_no=f"DEMO-ACME-{seq:03d}",
                    **kwargs,
                )

        # 1) Seed initial PURCHASE_IN batches for healthy products (days 44..38) -> 30 movements
        for idx, prod in enumerate(healthy_products):
            wh = warehouses[idx % len(warehouses)]
            sup = suppliers[idx % len(suppliers)]
            qty = Decimal(rng.randint(35, 70))
            unit_cost = (prod.cost_price * Decimal(rng.choice(["0.95", "1.00", "1.05"]))).quantize(
                Decimal("0.01")
            )
            emit(
                days_ago=44 - (idx % 6),
                hour=rng.randint(1, 10),
                actor=rng.choice(all_actors),
                mtype=StockMovement.MovementType.PURCHASE_IN,
                prod=prod,
                to_warehouse=wh,
                supplier=sup,
                quantity=qty,
                unit_cost=unit_cost,
                note="Initial stock receipt",
            )
            balances[(prod.id, wh.id)] += qty

        # Extra restocks on first 6 healthy products -> 30 movements total in phase 1
        for idx in range(6):
            prod = healthy_products[idx]
            wh = warehouses[(idx + 1) % len(warehouses)]
            sup = suppliers[(idx + 1) % len(suppliers)]
            qty = Decimal(rng.randint(25, 45))
            emit(
                days_ago=39,
                hour=idx + 1,
                actor=users[User.Role.MANAGER],
                mtype=StockMovement.MovementType.PURCHASE_IN,
                prod=prod,
                to_warehouse=wh,
                supplier=sup,
                quantity=qty,
                unit_cost=prod.cost_price,
                note="Secondary hub stocking",
            )
            balances[(prod.id, wh.id)] += qty

        # 2) Seed small quantities for 4 of the 6 low-stock products (leaving 2 at 0 stock) -> 4 movements
        for idx, prod in enumerate(low_products[:4]):
            wh = warehouses[idx % len(warehouses)]
            qty = Decimal(max(1, prod.reorder_level // 3))
            emit(
                days_ago=37 - idx,
                hour=4,
                actor=users[User.Role.STAFF],
                mtype=StockMovement.MovementType.PURCHASE_IN,
                prod=prod,
                to_warehouse=wh,
                supplier=suppliers[idx % len(suppliers)],
                quantity=qty,
                unit_cost=prod.cost_price,
                note="Small initial batch",
            )
            balances[(prod.id, wh.id)] += qty

        # 3) Generate remaining 116 chronological movements (total = 150) across days 35..0
        target_total = 150
        remaining = target_total - seq
        for step in range(remaining):
            days_ago = max(0, 35 - int((step / remaining) * 35))
            hour = rng.randint(0, 12)
            prod = rng.choice(healthy_products)

            # Pick movement type weighted across all 5 types while keeping healthy SKUs > reorder_level
            roll = rng.random()
            total_prod_qty = sum(balances[(prod.id, w.id)] for w in warehouses)
            headroom = int(total_prod_qty) - prod.reorder_level - 1
            positive_whs = [w for w in warehouses if balances[(prod.id, w.id)] >= Decimal("4")]
            can_outflow = bool(positive_whs) and headroom >= 1

            if roll < 0.25 or not positive_whs:
                wh = rng.choice(warehouses)
                qty = Decimal(rng.randint(8, 25))
                cost_factor = Decimal(rng.choice(["0.92", "1.00", "1.08", "1.12"]))
                emit(
                    days_ago=days_ago,
                    hour=hour,
                    actor=rng.choice(all_actors),
                    mtype=StockMovement.MovementType.PURCHASE_IN,
                    prod=prod,
                    to_warehouse=wh,
                    supplier=rng.choice(suppliers),
                    quantity=qty,
                    unit_cost=(prod.cost_price * cost_factor).quantize(Decimal("0.01")),
                    note="Replenishment order",
                )
                balances[(prod.id, wh.id)] += qty

            elif roll < 0.62 and can_outflow:
                wh = rng.choice(positive_whs)
                avail = min(int(balances[(prod.id, wh.id)]), headroom)
                qty = Decimal(rng.randint(1, min(8, avail)))
                emit(
                    days_ago=days_ago,
                    hour=hour,
                    actor=rng.choice(all_actors),
                    mtype=StockMovement.MovementType.SALE_OUT,
                    prod=prod,
                    from_warehouse=wh,
                    quantity=qty,
                    note="Customer fulfillment",
                )
                balances[(prod.id, wh.id)] -= qty

            elif roll < 0.80:
                src = rng.choice(positive_whs)
                dst = rng.choice([w for w in warehouses if w.id != src.id])
                avail = int(balances[(prod.id, src.id)])
                qty = Decimal(rng.randint(1, min(10, avail)))
                emit(
                    days_ago=days_ago,
                    hour=hour,
                    actor=rng.choice(mgr_or_admin),
                    mtype=StockMovement.MovementType.TRANSFER,
                    prod=prod,
                    from_warehouse=src,
                    to_warehouse=dst,
                    quantity=qty,
                    note="Inter-warehouse rebalancing",
                )
                balances[(prod.id, src.id)] -= qty
                balances[(prod.id, dst.id)] += qty

            elif roll < 0.90:
                # ADJUSTMENT (cycle count up or down)
                if not can_outflow or rng.random() < 0.5:
                    wh = rng.choice(warehouses)
                    qty = Decimal(rng.randint(1, 5))
                    emit(
                        days_ago=days_ago,
                        hour=hour,
                        actor=rng.choice(mgr_or_admin),
                        mtype=StockMovement.MovementType.ADJUSTMENT,
                        prod=prod,
                        to_warehouse=wh,
                        quantity=qty,
                        unit_cost=prod.cost_price,
                        note="Cycle count surplus",
                    )
                    balances[(prod.id, wh.id)] += qty
                else:
                    wh = rng.choice(positive_whs)
                    avail = min(int(balances[(prod.id, wh.id)]), headroom)
                    qty = Decimal(rng.randint(1, min(3, avail)))
                    emit(
                        days_ago=days_ago,
                        hour=hour,
                        actor=rng.choice(mgr_or_admin),
                        mtype=StockMovement.MovementType.ADJUSTMENT,
                        prod=prod,
                        from_warehouse=wh,
                        quantity=qty,
                        note="Cycle count shrinkage",
                    )
                    balances[(prod.id, wh.id)] -= qty

            else:
                # RETURN (customer return into WH or supplier return out of WH)
                if not can_outflow or rng.random() < 0.6:
                    wh = rng.choice(warehouses)
                    qty = Decimal(rng.randint(1, 4))
                    emit(
                        days_ago=days_ago,
                        hour=hour,
                        actor=rng.choice(all_actors),
                        mtype=StockMovement.MovementType.RETURN,
                        prod=prod,
                        to_warehouse=wh,
                        quantity=qty,
                        unit_cost=prod.cost_price,
                        note="Customer RMA return",
                    )
                    balances[(prod.id, wh.id)] += qty
                else:
                    wh = rng.choice(positive_whs)
                    avail = min(int(balances[(prod.id, wh.id)]), headroom)
                    qty = Decimal(rng.randint(1, min(3, avail)))
                    emit(
                        days_ago=days_ago,
                        hour=hour,
                        actor=rng.choice(all_actors),
                        mtype=StockMovement.MovementType.RETURN,
                        prod=prod,
                        from_warehouse=wh,
                        supplier=rng.choice(suppliers),
                        quantity=qty,
                        note="Defective batch returned to supplier",
                    )
                    balances[(prod.id, wh.id)] -= qty

    def _seed_globex_movements(self, globex, admin, products, wh, sup):
        base_now = timezone.now().replace(microsecond=0)
        for idx, prod in enumerate(products, 1):
            dt = base_now - timedelta(days=10 - idx)
            with patch("django.utils.timezone.now", return_value=dt):
                record_movement(
                    company=globex,
                    user=admin,
                    type=StockMovement.MovementType.PURCHASE_IN,
                    product=prod,
                    to_warehouse=wh,
                    supplier=sup,
                    quantity=Decimal("20"),
                    unit_cost=prod.cost_price,
                    reference_no=f"DEMO-GLOBEX-{idx:03d}",
                    note="Globex opening stock",
                )
