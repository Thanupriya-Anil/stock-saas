"""Phase 5b tests: seed_demo command, idempotency, reconcile_stock, isolation, non-negative."""

import io
from decimal import Decimal

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounts.models import Company, User
from apps.inventory.models import (
    Category,
    Product,
    StockLevel,
    StockMovement,
    Supplier,
    Warehouse,
)


@pytest.mark.django_db
def test_seed_demo_is_idempotent_passes_reconcile_and_never_goes_negative():
    out1 = io.StringIO()
    call_command("seed_demo", stdout=out1)
    output1 = out1.getvalue()
    assert "Reconciliation passed" in output1
    assert "admin@acme.test" in output1

    acme = Company.objects.get(slug="acme-traders")
    globex = Company.objects.get(slug="globex-supplies")
    assert acme.allow_negative_stock is False

    # Verify expected Acme counts and coverage of all 5 movement types
    assert User.objects.filter(company=acme).count() == 3
    assert Warehouse.objects.filter(company=acme).count() == 3
    assert Category.objects.filter(company=acme).count() == 6
    assert Supplier.objects.filter(company=acme).count() == 4
    assert Product.objects.filter(company=acme).count() == 30
    assert StockMovement.objects.filter(company=acme).count() == 150

    seen_types = set(
        StockMovement.objects.filter(company=acme).values_list("type", flat=True).distinct()
    )
    assert seen_types == set(StockMovement.MovementType.values)

    # No negative StockLevel when allow_negative_stock is False
    assert not StockLevel.objects.filter(company=acme, quantity__lt=Decimal("0.000")).exists()
    assert not StockLevel.objects.filter(company=globex, quantity__lt=Decimal("0.000")).exists()

    # Passes reconcile_stock directly
    rec_out = io.StringIO()
    call_command("reconcile_stock", stdout=rec_out)
    assert "Reconciliation passed" in rec_out.getvalue()

    # Low-stock report has 5-6 products and Globex isolation holds via API
    acme_mgr = User.objects.get(email="manager@acme.test")
    globex_admin = User.objects.get(email="admin@globex.test")

    acme_client = APIClient()
    acme_client.force_authenticate(user=acme_mgr)
    low_res = acme_client.get("/api/v1/reports/low-stock/")
    assert low_res.status_code == 200
    assert 5 <= low_res.json()["count"] <= 6

    globex_client = APIClient()
    globex_client.force_authenticate(user=globex_admin)
    globex_prods = globex_client.get("/api/v1/products/")
    assert globex_prods.status_code == 200
    assert globex_prods.json()["count"] == 3
    assert all(p["sku"].startswith("GLX-") for p in globex_prods.json()["results"])

    # Idempotency: running a second time must not duplicate any rows
    out2 = io.StringIO()
    call_command("seed_demo", stdout=out2)
    assert Product.objects.filter(company=acme).count() == 30
    assert StockMovement.objects.filter(company=acme).count() == 150
    assert Product.objects.filter(company=globex).count() == 3
    assert StockMovement.objects.filter(company=globex).count() == 3


@pytest.mark.django_db
def test_seed_demo_reset_recreates_demo_tenants_without_touching_others():
    other = Company.objects.create(name="Unrelated Co", slug="unrelated-co")
    Product.objects.create(company=other, sku="KEEP-1", name="Keep Me")

    call_command("seed_demo", stdout=io.StringIO())
    acme_first_id = Company.objects.get(slug="acme-traders").id

    call_command("seed_demo", reset=True, stdout=io.StringIO())
    acme_second = Company.objects.get(slug="acme-traders")
    assert acme_second.id != acme_first_id
    assert StockMovement.objects.filter(company=acme_second).count() == 150
    assert Product.objects.filter(company=other, sku="KEEP-1").exists()
