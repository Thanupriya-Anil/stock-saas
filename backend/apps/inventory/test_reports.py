"""Phase 5 tests: reports, dashboard summary, DB aggregation, query counts, RBAC, isolation."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Company, User
from apps.inventory.models import Category, Product, StockMovement, Warehouse
from apps.inventory.services import record_movement


def _user(company: Company, email: str, role: str) -> User:
    return User.objects.create_user(
        email=email,
        password="Str0ngPass!23",
        full_name=email.split("@")[0].title(),
        company=company,
        role=role,
    )


def _client(user: User) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def report_env(db):
    company_a = Company.objects.create(name="Report Co A", slug="report-co-a")
    company_b = Company.objects.create(name="Report Co B", slug="report-co-b")

    admin_a = _user(company_a, "admin@ra.test", User.Role.ADMIN)
    mgr_a = _user(company_a, "mgr@ra.test", User.Role.MANAGER)
    staff_a = _user(company_a, "staff@ra.test", User.Role.STAFF)
    mgr_b = _user(company_b, "mgr@rb.test", User.Role.MANAGER)

    cat_hw = Category.objects.create(company=company_a, name="Hardware")
    cat_pkg = Category.objects.create(company=company_a, name="Packaging")
    cat_b = Category.objects.create(company=company_b, name="Beta Cat")

    wh_1 = Warehouse.objects.create(company=company_a, name="North WH", code="N1")
    wh_2 = Warehouse.objects.create(company=company_a, name="South WH", code="S1")
    wh_b = Warehouse.objects.create(company=company_b, name="Beta WH", code="B1")

    # P1: 10 @ 100 + 10 @ 120 in WH1 (= 20 @ 110 = 2,200.00), plus 5 @ 80 in WH2 (= 400.00)
    p1 = Product.objects.create(
        company=company_a,
        sku="SKU-001",
        name="Precision Bolt",
        category=cat_hw,
        reorder_level=30,
    )
    # P2: 3 @ 33.33 in WH1 (= 99.99), reorder_level = 3 (exact boundary -> low stock)
    p2 = Product.objects.create(
        company=company_a,
        sku="SKU-002",
        name="Cardboard Box",
        category=cat_pkg,
        reorder_level=3,
    )
    # P3: No StockLevel rows at all, reorder_level = 5 (0 <= 5 -> low stock)
    p3 = Product.objects.create(
        company=company_a,
        sku="SKU-003",
        name="Empty Bin Item",
        category=cat_hw,
        reorder_level=5,
    )
    # P4: Inactive product with 0 stock -> excluded from low-stock and active SKU count
    p4_inactive = Product.objects.create(
        company=company_a,
        sku="SKU-004",
        name="Retired Item",
        category=cat_hw,
        reorder_level=10,
        is_active=False,
    )
    # P5: Above reorder level (12 > 10) -> excluded from low-stock
    p5_healthy = Product.objects.create(
        company=company_a,
        sku="SKU-005",
        name="Healthy Stock Item",
        category=cat_hw,
        reorder_level=10,
    )

    # Beta tenant product & stock (must never leak into Company A)
    p_b = Product.objects.create(
        company=company_b,
        sku="BETA-1",
        name="Beta Item",
        category=cat_b,
        reorder_level=100,
    )

    record_movement(
        company=company_a,
        user=mgr_a,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=p1,
        to_warehouse=wh_1,
        quantity=Decimal("10"),
        unit_cost=Decimal("100"),
        reference_no="PO-1",
    )
    record_movement(
        company=company_a,
        user=mgr_a,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=p1,
        to_warehouse=wh_1,
        quantity=Decimal("10"),
        unit_cost=Decimal("120"),
        reference_no="PO-2",
    )
    record_movement(
        company=company_a,
        user=mgr_a,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=p1,
        to_warehouse=wh_2,
        quantity=Decimal("5"),
        unit_cost=Decimal("80"),
        reference_no="PO-3",
    )
    record_movement(
        company=company_a,
        user=mgr_a,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=p2,
        to_warehouse=wh_1,
        quantity=Decimal("3"),
        unit_cost=Decimal("33.33"),
        reference_no="PO-4",
    )
    record_movement(
        company=company_a,
        user=mgr_a,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=p5_healthy,
        to_warehouse=wh_1,
        quantity=Decimal("12"),
        unit_cost=Decimal("10"),
        reference_no="PO-5",
    )
    record_movement(
        company=company_b,
        user=mgr_b,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=p_b,
        to_warehouse=wh_b,
        quantity=Decimal("99"),
        unit_cost=Decimal("500"),
        reference_no="BETA-PO",
    )

    return {
        "company_a": company_a,
        "company_b": company_b,
        "admin_a": admin_a,
        "mgr_a": mgr_a,
        "staff_a": staff_a,
        "mgr_b": mgr_b,
        "cat_hw": cat_hw,
        "cat_pkg": cat_pkg,
        "cat_b": cat_b,
        "wh_1": wh_1,
        "wh_2": wh_2,
        "wh_b": wh_b,
        "p1": p1,
        "p2": p2,
        "p3": p3,
        "p4_inactive": p4_inactive,
        "p5_healthy": p5_healthy,
        "p_b": p_b,
    }


@pytest.mark.django_db
def test_stock_summary_and_valuation_exact_math_and_filters(report_env):
    client = _client(report_env["mgr_a"])

    # 1. Stock Summary across both warehouses
    res = client.get("/api/v1/reports/stock-summary/")
    assert res.status_code == 200
    data = res.json()
    assert data["count"] == 4  # (p1@wh1, p2@wh1, p5@wh1, p1@wh2)

    by_pair = {(row["warehouse"], row["product"]): row for row in data["results"]}
    p1_wh1 = by_pair[(report_env["wh_1"].id, report_env["p1"].id)]
    assert p1_wh1["quantity"] == "20.000"
    assert p1_wh1["avg_cost"] == "110.0000"
    assert p1_wh1["value"] == "2200.00"

    totals_by_wh = {wt["warehouse"]: wt for wt in data["warehouse_totals"]}
    # WH1 = 2200.00 + 99.99 + 120.00 = 2419.99 (qty 20 + 3 + 12 = 35)
    assert totals_by_wh[report_env["wh_1"].id]["total_quantity"] == "35.000"
    assert totals_by_wh[report_env["wh_1"].id]["total_value"] == "2419.99"
    # WH2 = 5 * 80 = 400.00
    assert totals_by_wh[report_env["wh_2"].id]["total_quantity"] == "5.000"
    assert totals_by_wh[report_env["wh_2"].id]["total_value"] == "400.00"

    # Filter stock-summary by warehouse + product
    wh1_p1 = client.get(
        f"/api/v1/reports/stock-summary/?warehouse={report_env['wh_1'].id}&product={report_env['p1'].id}"
    )
    assert wh1_p1.status_code == 200
    assert wh1_p1.json()["count"] == 1
    assert wh1_p1.json()["warehouse_totals"][0]["total_value"] == "2200.00"

    # Filter stock-summary by category (Packaging -> p2 only)
    cat_pkg_res = client.get(f"/api/v1/reports/stock-summary/?category={report_env['cat_pkg'].id}")
    assert cat_pkg_res.status_code == 200
    assert cat_pkg_res.json()["count"] == 1
    assert cat_pkg_res.json()["results"][0]["product_sku"] == "SKU-002"

    # 2. Inventory Valuation across all warehouses
    val_res = client.get("/api/v1/reports/valuation/")
    assert val_res.status_code == 200
    val_data = val_res.json()
    val_by_sku = {row["sku"]: row for row in val_data["results"]}

    # P1: 20@110 (2200) + 5@80 (400) = 25 units, total 2600.00, weighted_avg = 104.0000
    assert val_by_sku["SKU-001"]["total_quantity"] == "25.000"
    assert val_by_sku["SKU-001"]["total_value"] == "2600.00"
    assert val_by_sku["SKU-001"]["weighted_avg_cost"] == "104.0000"

    # Grand total = 2600.00 + 99.99 + 120.00 = 2819.99 (40.000 units)
    assert val_data["grand_total_quantity"] == "40.000"
    assert val_data["grand_total_value"] == "2819.99"

    # Valuation filtered to WH1: P1 should be 20 @ 110 = 2,200.00
    val_wh1 = client.get(f"/api/v1/reports/valuation/?warehouse={report_env['wh_1'].id}")
    assert val_wh1.status_code == 200
    wh1_p1_val = next(r for r in val_wh1.json()["results"] if r["sku"] == "SKU-001")
    assert wh1_p1_val["total_quantity"] == "20.000"
    assert wh1_p1_val["weighted_avg_cost"] == "110.0000"
    assert wh1_p1_val["total_value"] == "2200.00"


@pytest.mark.django_db
def test_low_stock_boundaries_inactive_exclusion_and_ordering(report_env):
    client = _client(report_env["mgr_a"])

    # Default ordering: -shortfall (p1 shortfall=5, p3 shortfall=5, p2 shortfall=0)
    res = client.get("/api/v1/reports/low-stock/?ordering=shortfall")
    assert res.status_code == 200
    results = res.json()["results"]
    skus = [r["sku"] for r in results]

    # Included: P2 (exact at reorder 3 <= 3), P1 (25 <= 30), P3 (no stock rows: 0 <= 5)
    # Excluded: P5 (12 > 10), P4 (inactive), BETA-1 (other tenant)
    assert skus == ["SKU-002", "SKU-001", "SKU-003"]
    by_sku = {r["sku"]: r for r in results}
    assert by_sku["SKU-002"]["total_quantity"] == "3.000"
    assert by_sku["SKU-002"]["shortfall"] == "0.000"
    assert by_sku["SKU-003"]["total_quantity"] == "0.000"
    assert by_sku["SKU-003"]["shortfall"] == "5.000"
    assert by_sku["SKU-001"]["total_quantity"] == "25.000"
    assert by_sku["SKU-001"]["shortfall"] == "5.000"

    # Category filter
    pkg_res = client.get(f"/api/v1/reports/low-stock/?category={report_env['cat_pkg'].id}")
    assert pkg_res.status_code == 200
    assert [r["sku"] for r in pkg_res.json()["results"]] == ["SKU-002"]


@pytest.mark.django_db
def test_movements_report_date_range_type_warehouse_and_invalid_dates(report_env):
    c = report_env["company_a"]
    u = report_env["mgr_a"]
    old_dt = timezone.now() - timedelta(days=10)

    with patch("django.utils.timezone.now", return_value=old_dt):
        record_movement(
            company=c,
            user=u,
            type=StockMovement.MovementType.TRANSFER,
            product=report_env["p1"],
            from_warehouse=report_env["wh_1"],
            to_warehouse=report_env["wh_2"],
            quantity=Decimal("1"),
            reference_no="OLD-TR-1",
        )

    client = _client(u)
    today_str = timezone.now().date().isoformat()
    old_str = old_dt.date().isoformat()

    # Date range selects only today's movements
    today_res = client.get(f"/api/v1/reports/movements/?date_from={today_str}&date_to={today_str}")
    assert today_res.status_code == 200
    refs = [r["reference_no"] for r in today_res.json()["results"]]
    assert "OLD-TR-1" not in refs
    assert refs[0] == "PO-5"  # newest first

    # Type + warehouse filter catches the backdated transfer on wh_2
    xfer_res = client.get(
        f"/api/v1/reports/movements/?type=TRANSFER&warehouse={report_env['wh_2'].id}&date_from={old_str}&date_to={old_str}"
    )
    assert xfer_res.status_code == 200
    assert xfer_res.json()["count"] == 1
    assert xfer_res.json()["results"][0]["reference_no"] == "OLD-TR-1"

    # date_from after date_to returns 400 in standard error envelope
    bad_dates = client.get(f"/api/v1/reports/movements/?date_from={today_str}&date_to={old_str}")
    assert bad_dates.status_code == 400
    err = bad_dates.json()["error"]
    assert err["code"] == "validation_error"
    assert "date_from" in err["details"]


@pytest.mark.django_db
def test_dashboard_summary_numbers_and_ten_most_recent_movements(report_env):
    c = report_env["company_a"]
    u = report_env["staff_a"]
    # Add 7 more movements so total in Company A = 12 (dashboard must cap at 10 newest)
    for i in range(7):
        record_movement(
            company=c,
            user=u,
            type=StockMovement.MovementType.SALE_OUT,
            product=report_env["p5_healthy"],
            from_warehouse=report_env["wh_1"],
            quantity=Decimal("1"),
            reference_no=f"SO-DASH-{i}",
        )

    # Remaining p5_healthy: 12 - 7 = 5 <= reorder_level(10), so low_stock_count becomes 4!
    # Value reduction: 7 * 10 = 70.00 -> total_stock_value = 2819.99 - 70.00 = 2749.99
    client = _client(u)
    res = client.get("/api/v1/dashboard/summary/")
    assert res.status_code == 200
    body = res.json()

    # Active SKUs: p1, p2, p3, p5_healthy = 4 (p4_inactive excluded)
    assert body["total_skus"] == 4
    assert body["total_stock_value"] == "2749.99"
    assert body["low_stock_count"] == 4
    assert len(body["recent_movements"]) == 10
    assert body["recent_movements"][0]["reference_no"] == "SO-DASH-6"
    assert all(m["reference_no"] != "BETA-PO" for m in body["recent_movements"])


@pytest.mark.django_db
def test_cross_tenant_isolation_and_role_matrix_on_reports_and_dashboard(report_env):
    # Role matrix: Staff gets 403 on reports and 200 on dashboard; Manager/Admin get 200 on all.
    report_urls = [
        "/api/v1/reports/stock-summary/",
        "/api/v1/reports/low-stock/",
        "/api/v1/reports/movements/",
        "/api/v1/reports/valuation/",
    ]

    staff_client = _client(report_env["staff_a"])
    for url in report_urls:
        r = staff_client.get(url)
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "permission_denied"
    assert staff_client.get("/api/v1/dashboard/summary/").status_code == 200

    for role_key in ("mgr_a", "admin_a"):
        c = _client(report_env[role_key])
        for url in [*report_urls, "/api/v1/dashboard/summary/"]:
            assert c.get(url).status_code == 200

    # Cross-tenant isolation: Company B sees only its own 1 product / 1 movement
    client_b = _client(report_env["mgr_b"])
    assert client_b.get("/api/v1/reports/stock-summary/").json()["count"] == 1
    assert client_b.get("/api/v1/reports/low-stock/").json()["count"] == 1
    assert client_b.get("/api/v1/reports/movements/").json()["count"] == 1
    val_b = client_b.get("/api/v1/reports/valuation/").json()
    assert val_b["count"] == 1
    assert val_b["grand_total_value"] == "49500.00"
    dash_b = client_b.get("/api/v1/dashboard/summary/").json()
    assert dash_b["total_skus"] == 1
    assert dash_b["total_stock_value"] == "49500.00"

    # Cross-tenant filter param in reports behaves identically to nonexistent ID (400)
    cross_filter = client_b.get(f"/api/v1/reports/stock-summary/?warehouse={report_env['wh_1'].id}")
    missing_filter = client_b.get("/api/v1/reports/stock-summary/?warehouse=999999")
    assert cross_filter.status_code == 400
    assert cross_filter.json() == missing_filter.json()


@pytest.mark.django_db
def test_report_and_dashboard_query_counts_are_constant_and_in_openapi(
    report_env, django_assert_num_queries
):
    client = _client(report_env["mgr_a"])

    # stock-summary: count + page rows + warehouse_totals GROUP BY = 3 queries
    with django_assert_num_queries(3):
        assert client.get("/api/v1/reports/stock-summary/").status_code == 200

    # low-stock: count + annotated products page = 2 queries
    with django_assert_num_queries(2):
        assert client.get("/api/v1/reports/low-stock/").status_code == 200

    # movements: count + select_related movements page = 2 queries
    with django_assert_num_queries(2):
        assert client.get("/api/v1/reports/movements/").status_code == 200

    # valuation: count + grouped products + grand aggregate = 3 queries
    with django_assert_num_queries(3):
        assert client.get("/api/v1/reports/valuation/").status_code == 200

    # dashboard: total_skus + total_stock_value + low_stock_count + recent_movements[:10] = 4 queries
    with django_assert_num_queries(4):
        assert client.get("/api/v1/dashboard/summary/").status_code == 200

    # OpenAPI schema lists all report & dashboard routes cleanly
    schema = APIClient().get("/api/schema/?format=json").json()
    for path in (
        "/api/v1/reports/stock-summary/",
        "/api/v1/reports/low-stock/",
        "/api/v1/reports/movements/",
        "/api/v1/reports/valuation/",
        "/api/v1/dashboard/summary/",
    ):
        assert path in schema["paths"]
