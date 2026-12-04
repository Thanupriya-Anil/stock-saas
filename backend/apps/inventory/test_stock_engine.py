"""Phase 4 tests: stock engine, WAC, atomicity, concurrency, immutability, RBAC, reconcile."""

import io
import threading
from decimal import Decimal

import pytest
from django.core.management import CommandError, call_command
from django.db import connections
from rest_framework.test import APIClient

from apps.accounts.models import Company, User
from apps.audit.models import AuditLog
from apps.inventory.exceptions import ImmutableLedgerError, InsufficientStockError
from apps.inventory.models import Product, StockLevel, StockMovement, Supplier, Warehouse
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
def stock_env(db):
    company_a = Company.objects.create(name="Stock Co A", slug="stock-co-a")
    company_b = Company.objects.create(name="Stock Co B", slug="stock-co-b")

    admin_a = _user(company_a, "admin@sa.test", User.Role.ADMIN)
    mgr_a = _user(company_a, "mgr@sa.test", User.Role.MANAGER)
    staff_a = _user(company_a, "staff@sa.test", User.Role.STAFF)
    mgr_b = _user(company_b, "mgr@sb.test", User.Role.MANAGER)

    prod_a = Product.objects.create(
        company=company_a, sku="ITEM-01", name="Widget A", cost_price=Decimal("50.00")
    )
    prod_b = Product.objects.create(
        company=company_b, sku="ITEM-01", name="Widget B", cost_price=Decimal("50.00")
    )

    wh_a1 = Warehouse.objects.create(company=company_a, name="WH One", code="W1")
    wh_a2 = Warehouse.objects.create(company=company_a, name="WH Two", code="W2")
    wh_b1 = Warehouse.objects.create(company=company_b, name="WH Beta", code="WB")

    sup_a = Supplier.objects.create(company=company_a, name="Supplier A")
    sup_b = Supplier.objects.create(company=company_b, name="Supplier B")

    return {
        "company_a": company_a,
        "company_b": company_b,
        "admin_a": admin_a,
        "mgr_a": mgr_a,
        "staff_a": staff_a,
        "mgr_b": mgr_b,
        "prod_a": prod_a,
        "prod_b": prod_b,
        "wh_a1": wh_a1,
        "wh_a2": wh_a2,
        "wh_b1": wh_b1,
        "sup_a": sup_a,
        "sup_b": sup_b,
    }


@pytest.mark.django_db
def test_weighted_average_cost_on_inflows_outflows_and_transfers(stock_env):
    c = stock_env["company_a"]
    u = stock_env["mgr_a"]
    p = stock_env["prod_a"]
    w1 = stock_env["wh_a1"]
    w2 = stock_env["wh_a2"]

    # 10 @ 100 -> avg_cost = 100.0000
    record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=p,
        to_warehouse=w1,
        quantity=Decimal("10"),
        unit_cost=Decimal("100"),
    )
    sl1 = StockLevel.objects.get(company=c, product=p, warehouse=w1)
    assert sl1.quantity == Decimal("10.000")
    assert sl1.avg_cost == Decimal("100.0000")

    # 10 @ 120 -> avg_cost = (10*100 + 10*120) / 20 = 110.0000
    record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=p,
        to_warehouse=w1,
        quantity=Decimal("10"),
        unit_cost=Decimal("120"),
    )
    sl1.refresh_from_db()
    assert sl1.quantity == Decimal("20.000")
    assert sl1.avg_cost == Decimal("110.0000")

    # Sale of 5 does not change avg_cost and records movement at 110.0000
    sale = record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.SALE_OUT,
        product=p,
        from_warehouse=w1,
        quantity=Decimal("5"),
    )
    sl1.refresh_from_db()
    assert sl1.quantity == Decimal("15.000")
    assert sl1.avg_cost == Decimal("110.0000")
    assert sale.unit_cost == Decimal("110.0000")

    # Seed w2 with 5 @ 80, then transfer 5 from w1 (@ 110) -> w2 avg_cost becomes 95.0000
    record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=p,
        to_warehouse=w2,
        quantity=Decimal("5"),
        unit_cost=Decimal("80"),
    )
    transfer = record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.TRANSFER,
        product=p,
        from_warehouse=w1,
        to_warehouse=w2,
        quantity=Decimal("5"),
    )
    sl1.refresh_from_db()
    sl2 = StockLevel.objects.get(company=c, product=p, warehouse=w2)
    assert transfer.unit_cost == Decimal("110.0000")
    assert sl1.quantity == Decimal("10.000")
    assert sl1.avg_cost == Decimal("110.0000")
    assert sl2.quantity == Decimal("10.000")
    assert sl2.avg_cost == Decimal("95.0000")

    assert AuditLog.objects.filter(company=c, entity_type="StockMovement").count() == 5


@pytest.mark.django_db
def test_transfer_atomicity_rolls_back_both_stock_levels_on_mid_transfer_failure(
    stock_env, monkeypatch
):
    c = stock_env["company_a"]
    u = stock_env["mgr_a"]
    p = stock_env["prod_a"]
    w1 = stock_env["wh_a1"]
    w2 = stock_env["wh_a2"]

    record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=p,
        to_warehouse=w1,
        quantity=Decimal("10"),
        unit_cost=Decimal("50"),
    )
    record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=p,
        to_warehouse=w2,
        quantity=Decimal("3"),
        unit_cost=Decimal("40"),
    )
    before_movements = StockMovement.objects.count()

    original_save = StockLevel.save
    save_calls = {"count": 0}

    def fail_on_second_save(self, *args, **kwargs):
        save_calls["count"] += 1
        if save_calls["count"] == 2:
            raise RuntimeError("Simulated crash after source deduction")
        return original_save(self, *args, **kwargs)

    monkeypatch.setattr(StockLevel, "save", fail_on_second_save)

    with pytest.raises(RuntimeError, match="Simulated crash after source deduction"):
        record_movement(
            company=c,
            user=u,
            type=StockMovement.MovementType.TRANSFER,
            product=p,
            from_warehouse=w1,
            to_warehouse=w2,
            quantity=Decimal("4"),
        )

    assert StockLevel.objects.get(company=c, product=p, warehouse=w1).quantity == Decimal("10.000")
    assert StockLevel.objects.get(company=c, product=p, warehouse=w2).quantity == Decimal("3.000")
    assert StockMovement.objects.count() == before_movements


@pytest.mark.django_db
def test_negative_stock_rejected_when_disallowed_and_allowed_when_enabled(stock_env):
    c = stock_env["company_a"]
    u = stock_env["staff_a"]
    p = stock_env["prod_a"]
    w1 = stock_env["wh_a1"]
    client = _client(u)

    record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=p,
        to_warehouse=w1,
        quantity=Decimal("5"),
        unit_cost=Decimal("10"),
    )

    rejected = client.post(
        "/api/v1/movements/",
        {
            "type": StockMovement.MovementType.SALE_OUT,
            "product": p.id,
            "from_warehouse": w1.id,
            "quantity": "6.000",
        },
        format="json",
    )
    assert rejected.status_code == 409
    err = rejected.json()["error"]
    assert err["code"] == "insufficient_stock"
    assert err["details"] == {"available": "5.000", "requested": "6.000"}

    c.allow_negative_stock = True
    c.save(update_fields=["allow_negative_stock"])

    allowed = client.post(
        "/api/v1/movements/",
        {
            "type": StockMovement.MovementType.SALE_OUT,
            "product": p.id,
            "from_warehouse": w1.id,
            "quantity": "6.000",
        },
        format="json",
    )
    assert allowed.status_code == 201
    assert StockLevel.objects.get(company=c, product=p, warehouse=w1).quantity == Decimal("-1.000")

    # Receiving 6 @ 20 when old_qty < 0 (and final qty >= 0) uses incoming cost without dividing by 0
    inflow = record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=p,
        to_warehouse=w1,
        quantity=Decimal("1"),
        unit_cost=Decimal("20"),
    )
    assert inflow.unit_cost == Decimal("20.0000")
    sl = StockLevel.objects.get(company=c, product=p, warehouse=w1)
    assert sl.quantity == Decimal("0.000")
    assert sl.avg_cost == Decimal("20.0000")


@pytest.mark.django_db(transaction=True)
def test_concurrent_sales_only_one_succeeds_never_goes_negative():
    company = Company.objects.create(name="Race Co", slug="race-co", allow_negative_stock=False)
    user = _user(company, "race@co.test", User.Role.STAFF)
    product = Product.objects.create(company=company, sku="RACE-1", name="Race Item")
    wh = Warehouse.objects.create(company=company, name="Race WH", code="RW1")

    record_movement(
        company=company,
        user=user,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=product,
        to_warehouse=wh,
        quantity=Decimal("5"),
        unit_cost=Decimal("10"),
    )

    barrier = threading.Barrier(2)
    results: list[str] = []
    lock = threading.Lock()

    def sell_last_five():
        connections.close_all()
        try:
            barrier.wait(timeout=5)
            record_movement(
                company=company,
                user=user,
                type=StockMovement.MovementType.SALE_OUT,
                product=product,
                from_warehouse=wh,
                quantity=Decimal("5"),
            )
            with lock:
                results.append("ok")
        except InsufficientStockError:
            with lock:
                results.append("insufficient")
        finally:
            connections.close_all()

    t1 = threading.Thread(target=sell_last_five)
    t2 = threading.Thread(target=sell_last_five)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert sorted(results) == ["insufficient", "ok"]
    sl = StockLevel.objects.get(company=company, product=product, warehouse=wh)
    assert sl.quantity == Decimal("0.000")


@pytest.mark.django_db(transaction=True)
def test_opposite_concurrent_transfers_complete_without_deadlock():
    company = Company.objects.create(name="Transfer Co", slug="transfer-co")
    user = _user(company, "xfer@co.test", User.Role.MANAGER)
    product = Product.objects.create(company=company, sku="XFER-1", name="Transfer Item")
    wh_a = Warehouse.objects.create(company=company, name="WH A", code="A")
    wh_b = Warehouse.objects.create(company=company, name="WH B", code="B")

    record_movement(
        company=company,
        user=user,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=product,
        to_warehouse=wh_a,
        quantity=Decimal("50"),
        unit_cost=Decimal("10"),
    )
    record_movement(
        company=company,
        user=user,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=product,
        to_warehouse=wh_b,
        quantity=Decimal("50"),
        unit_cost=Decimal("10"),
    )

    errors: list[Exception] = []

    def run_direction(src, dst, barrier):
        connections.close_all()
        try:
            barrier.wait(timeout=5)
            record_movement(
                company=company,
                user=user,
                type=StockMovement.MovementType.TRANSFER,
                product=product,
                from_warehouse=src,
                to_warehouse=dst,
                quantity=Decimal("1"),
            )
        except Exception as exc:  # pragma: no cover
            errors.append(exc)
        finally:
            connections.close_all()

    for _ in range(5):
        barrier = threading.Barrier(2)
        t_ab = threading.Thread(target=run_direction, args=(wh_a, wh_b, barrier))
        t_ba = threading.Thread(target=run_direction, args=(wh_b, wh_a, barrier))
        t_ab.start()
        t_ba.start()
        t_ab.join(timeout=10)
        t_ba.join(timeout=10)

    assert errors == []
    qty_a = StockLevel.objects.get(company=company, product=product, warehouse=wh_a).quantity
    qty_b = StockLevel.objects.get(company=company, product=product, warehouse=wh_b).quantity
    assert qty_a + qty_b == Decimal("100.000")


@pytest.mark.django_db
def test_movement_immutability_in_api_and_orm(stock_env):
    c = stock_env["company_a"]
    u = stock_env["mgr_a"]
    movement = record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=stock_env["prod_a"],
        to_warehouse=stock_env["wh_a1"],
        quantity=Decimal("5"),
        unit_cost=Decimal("10"),
    )

    client = _client(u)
    for method in (client.put, client.patch, client.delete):
        res = method(f"/api/v1/movements/{movement.id}/", {"note": "edit"}, format="json")
        assert res.status_code == 405
        assert res.json()["error"]["code"] == "method_not_allowed"

    with pytest.raises(ImmutableLedgerError):
        movement.note = "tamper"
        movement.save()

    with pytest.raises(ImmutableLedgerError):
        movement.delete()

    with pytest.raises(ImmutableLedgerError):
        StockMovement.objects.filter(id=movement.id).update(note="tamper")

    with pytest.raises(ImmutableLedgerError):
        StockMovement.objects.filter(id=movement.id).delete()


@pytest.mark.django_db
def test_cross_tenant_isolation_for_movements_and_stock_levels(stock_env):
    movement_b = record_movement(
        company=stock_env["company_b"],
        user=stock_env["mgr_b"],
        type=StockMovement.MovementType.PURCHASE_IN,
        product=stock_env["prod_b"],
        to_warehouse=stock_env["wh_b1"],
        quantity=Decimal("8"),
        unit_cost=Decimal("15"),
    )
    level_b = StockLevel.objects.get(company=stock_env["company_b"], product=stock_env["prod_b"])

    client_a = _client(stock_env["mgr_a"])

    # Another company's movement / stock level detail -> 404, list excludes them
    assert client_a.get("/api/v1/movements/").json()["count"] == 0
    assert client_a.get(f"/api/v1/movements/{movement_b.id}/").status_code == 404
    assert client_a.get("/api/v1/stock-levels/").json()["count"] == 0
    assert client_a.get(f"/api/v1/stock-levels/{level_b.id}/").status_code == 404

    # Cross-tenant FKs in movement payload rejected with 400
    bad_prod = client_a.post(
        "/api/v1/movements/",
        {
            "type": StockMovement.MovementType.PURCHASE_IN,
            "product": stock_env["prod_b"].id,
            "to_warehouse": stock_env["wh_a1"].id,
            "quantity": "2",
            "unit_cost": "10",
        },
        format="json",
    )
    assert bad_prod.status_code == 400
    assert bad_prod.json()["error"]["code"] == "validation_error"

    bad_wh = client_a.post(
        "/api/v1/movements/",
        {
            "type": StockMovement.MovementType.PURCHASE_IN,
            "product": stock_env["prod_a"].id,
            "to_warehouse": stock_env["wh_b1"].id,
            "quantity": "2",
            "unit_cost": "10",
        },
        format="json",
    )
    assert bad_wh.status_code == 400

    bad_sup = client_a.post(
        "/api/v1/movements/",
        {
            "type": StockMovement.MovementType.PURCHASE_IN,
            "product": stock_env["prod_a"].id,
            "to_warehouse": stock_env["wh_a1"].id,
            "supplier": stock_env["sup_b"].id,
            "quantity": "2",
            "unit_cost": "10",
        },
        format="json",
    )
    assert bad_sup.status_code == 400


@pytest.mark.django_db
def test_role_matrix_for_movement_types(stock_env):
    p = stock_env["prod_a"]
    w1 = stock_env["wh_a1"]
    w2 = stock_env["wh_a2"]

    staff_client = _client(stock_env["staff_a"])
    mgr_client = _client(stock_env["mgr_a"])
    admin_client = _client(stock_env["admin_a"])

    # Staff can PURCHASE_IN, SALE_OUT, RETURN
    assert (
        staff_client.post(
            "/api/v1/movements/",
            {
                "type": StockMovement.MovementType.PURCHASE_IN,
                "product": p.id,
                "to_warehouse": w1.id,
                "quantity": "10",
                "unit_cost": "5",
            },
            format="json",
        ).status_code
        == 201
    )
    assert (
        staff_client.post(
            "/api/v1/movements/",
            {
                "type": StockMovement.MovementType.SALE_OUT,
                "product": p.id,
                "from_warehouse": w1.id,
                "quantity": "2",
            },
            format="json",
        ).status_code
        == 201
    )
    assert (
        staff_client.post(
            "/api/v1/movements/",
            {
                "type": StockMovement.MovementType.RETURN,
                "product": p.id,
                "to_warehouse": w1.id,
                "quantity": "1",
            },
            format="json",
        ).status_code
        == 201
    )

    # Staff cannot TRANSFER or ADJUST
    for forbidden_payload in (
        {
            "type": StockMovement.MovementType.TRANSFER,
            "product": p.id,
            "from_warehouse": w1.id,
            "to_warehouse": w2.id,
            "quantity": "1",
        },
        {
            "type": StockMovement.MovementType.ADJUSTMENT,
            "product": p.id,
            "to_warehouse": w1.id,
            "quantity": "1",
        },
    ):
        res = staff_client.post("/api/v1/movements/", forbidden_payload, format="json")
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "permission_denied"

    # Manager and Admin can TRANSFER and ADJUST
    assert (
        mgr_client.post(
            "/api/v1/movements/",
            {
                "type": StockMovement.MovementType.TRANSFER,
                "product": p.id,
                "from_warehouse": w1.id,
                "to_warehouse": w2.id,
                "quantity": "2",
            },
            format="json",
        ).status_code
        == 201
    )
    assert (
        admin_client.post(
            "/api/v1/movements/",
            {
                "type": StockMovement.MovementType.ADJUSTMENT,
                "product": p.id,
                "from_warehouse": w2.id,
                "quantity": "1",
            },
            format="json",
        ).status_code
        == 201
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "payload_fn",
    [
        # SALE_OUT with to_warehouse
        lambda e: {
            "type": StockMovement.MovementType.SALE_OUT,
            "product": e["prod_a"].id,
            "from_warehouse": e["wh_a1"].id,
            "to_warehouse": e["wh_a2"].id,
            "quantity": "1",
        },
        # PURCHASE_IN without unit_cost
        lambda e: {
            "type": StockMovement.MovementType.PURCHASE_IN,
            "product": e["prod_a"].id,
            "to_warehouse": e["wh_a1"].id,
            "quantity": "1",
        },
        # TRANSFER with same warehouse
        lambda e: {
            "type": StockMovement.MovementType.TRANSFER,
            "product": e["prod_a"].id,
            "from_warehouse": e["wh_a1"].id,
            "to_warehouse": e["wh_a1"].id,
            "quantity": "1",
        },
        # ADJUSTMENT with both warehouses
        lambda e: {
            "type": StockMovement.MovementType.ADJUSTMENT,
            "product": e["prod_a"].id,
            "from_warehouse": e["wh_a1"].id,
            "to_warehouse": e["wh_a2"].id,
            "quantity": "1",
        },
        # RETURN with neither warehouse
        lambda e: {
            "type": StockMovement.MovementType.RETURN,
            "product": e["prod_a"].id,
            "quantity": "1",
        },
        # Quantity <= 0
        lambda e: {
            "type": StockMovement.MovementType.PURCHASE_IN,
            "product": e["prod_a"].id,
            "to_warehouse": e["wh_a1"].id,
            "quantity": "0",
            "unit_cost": "5",
        },
    ],
)
def test_invalid_movement_type_combinations_return_400(stock_env, payload_fn):
    client = _client(stock_env["mgr_a"])
    res = client.post("/api/v1/movements/", payload_fn(stock_env), format="json")
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "validation_error"


@pytest.mark.django_db
def test_reconcile_stock_passes_after_movements_and_fails_on_drift(stock_env):
    c = stock_env["company_a"]
    u = stock_env["mgr_a"]
    p = stock_env["prod_a"]
    w1 = stock_env["wh_a1"]
    w2 = stock_env["wh_a2"]

    record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.PURCHASE_IN,
        product=p,
        to_warehouse=w1,
        quantity=Decimal("20"),
        unit_cost=Decimal("10"),
        reference_no="PO-100",
    )
    record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.TRANSFER,
        product=p,
        from_warehouse=w1,
        to_warehouse=w2,
        quantity=Decimal("7"),
        reference_no="TR-200",
    )
    record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.SALE_OUT,
        product=p,
        from_warehouse=w2,
        quantity=Decimal("3"),
        reference_no="SO-300",
    )
    record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.RETURN,
        product=p,
        to_warehouse=w2,
        quantity=Decimal("1"),
        reference_no="RET-400",
    )
    record_movement(
        company=c,
        user=u,
        type=StockMovement.MovementType.ADJUSTMENT,
        product=p,
        from_warehouse=w1,
        quantity=Decimal("2"),
        reference_no="ADJ-500",
    )

    out = io.StringIO()
    call_command("reconcile_stock", stdout=out)
    assert "Reconciliation passed" in out.getvalue()

    # Verify movement search & filters work
    client = _client(u)
    search_res = client.get("/api/v1/movements/?search=TR-200")
    assert search_res.status_code == 200
    assert search_res.json()["count"] == 1
    assert search_res.json()["results"][0]["type"] == StockMovement.MovementType.TRANSFER

    # Simulate StockLevel drift and verify reconcile_stock fails with exit code 1
    StockLevel.objects.filter(company=c, product=p, warehouse=w1).update(
        quantity=Decimal("999.000")
    )
    err_out = io.StringIO()
    with pytest.raises(CommandError) as exc_info:
        call_command("reconcile_stock", stdout=err_out)
    assert exc_info.value.returncode == 1
    assert "MISMATCH" in err_out.getvalue()
