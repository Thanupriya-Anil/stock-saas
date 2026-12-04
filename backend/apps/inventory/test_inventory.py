"""Phase 3 tests: inventory CRUD, tenant 404 isolation, FK scoping, SKU uniqueness, RBAC, OpenAPI."""

from decimal import Decimal

import pytest
from django.db import models
from rest_framework import serializers
from rest_framework.test import APIClient

from apps.accounts.models import Company, User
from apps.inventory.models import Category, Product, Supplier, Warehouse
from apps.inventory.serializers import ProductSerializer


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
def two_tenants(db):
    company_a = Company.objects.create(name="Alpha Supply", slug="alpha-supply")
    company_b = Company.objects.create(name="Beta Supply", slug="beta-supply")

    admin_a = _user(company_a, "admin@alpha.test", User.Role.ADMIN)
    mgr_a = _user(company_a, "mgr@alpha.test", User.Role.MANAGER)
    staff_a = _user(company_a, "staff@alpha.test", User.Role.STAFF)
    mgr_b = _user(company_b, "mgr@beta.test", User.Role.MANAGER)

    cat_a = Category.objects.create(company=company_a, name="Fasteners")
    cat_b = Category.objects.create(company=company_b, name="Fasteners")

    prod_a = Product.objects.create(
        company=company_a,
        sku="BOLT-01",
        name="Hex Bolt",
        category=cat_a,
        cost_price=Decimal("1.50"),
    )
    prod_b = Product.objects.create(
        company=company_b,
        sku="BOLT-01",
        name="Beta Bolt",
        category=cat_b,
        cost_price=Decimal("2.00"),
    )

    wh_a = Warehouse.objects.create(company=company_a, name="Main Hub", code="MH1")
    wh_b = Warehouse.objects.create(company=company_b, name="Beta Hub", code="BH1")

    sup_a = Supplier.objects.create(company=company_a, name="SteelWorks")
    sup_b = Supplier.objects.create(company=company_b, name="BetaSteel")

    return {
        "company_a": company_a,
        "company_b": company_b,
        "admin_a": admin_a,
        "mgr_a": mgr_a,
        "staff_a": staff_a,
        "mgr_b": mgr_b,
        "cat_a": cat_a,
        "cat_b": cat_b,
        "prod_a": prod_a,
        "prod_b": prod_b,
        "wh_a": wh_a,
        "wh_b": wh_b,
        "sup_a": sup_a,
        "sup_b": sup_b,
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "resource,a_key,b_key,payload",
    [
        ("categories", "cat_a", "cat_b", {"name": "Updated Cat"}),
        ("products", "prod_a", "prod_b", {"name": "Updated Prod"}),
        ("warehouses", "wh_a", "wh_b", {"name": "Updated WH"}),
        ("suppliers", "sup_a", "sup_b", {"name": "Updated Sup"}),
    ],
)
def test_cross_tenant_returns_404_for_list_detail_update_and_delete(
    two_tenants, resource, a_key, b_key, payload
):
    client_a = _client(two_tenants["mgr_a"])
    obj_a = two_tenants[a_key]
    obj_b = two_tenants[b_key]

    list_res = client_a.get(f"/api/v1/{resource}/")
    assert list_res.status_code == 200
    ids = {item["id"] for item in list_res.json()["results"]}
    assert ids == {obj_a.id}

    detail_res = client_a.get(f"/api/v1/{resource}/{obj_b.id}/")
    assert detail_res.status_code == 404
    assert detail_res.json()["error"]["code"] == "not_found"

    patch_res = client_a.patch(f"/api/v1/{resource}/{obj_b.id}/", payload, format="json")
    assert patch_res.status_code == 404
    assert patch_res.json()["error"]["code"] == "not_found"

    del_res = client_a.delete(f"/api/v1/{resource}/{obj_b.id}/")
    assert del_res.status_code == 404
    assert del_res.json()["error"]["code"] == "not_found"
    assert type(obj_b).objects.filter(id=obj_b.id).exists()


@pytest.mark.django_db
def test_cross_tenant_foreign_key_in_payload_is_rejected(two_tenants):
    client_a = _client(two_tenants["mgr_a"])
    cat_b = two_tenants["cat_b"]
    prod_a = two_tenants["prod_a"]

    create_res = client_a.post(
        "/api/v1/products/",
        {
            "sku": "CROSS-01",
            "name": "Cross Category Product",
            "category": cat_b.id,
            "company": two_tenants["company_b"].id,
        },
        format="json",
    )
    assert create_res.status_code == 400
    body = create_res.json()
    assert body["error"]["code"] == "validation_error"
    assert "category" in body["error"]["details"]

    patch_res = client_a.patch(
        f"/api/v1/products/{prod_a.id}/",
        {"category": cat_b.id},
        format="json",
    )
    assert patch_res.status_code == 400
    assert patch_res.json()["error"]["code"] == "validation_error"


@pytest.mark.django_db
def test_sku_uniqueness_is_per_company(two_tenants):
    client_a = _client(two_tenants["mgr_a"])
    client_b = _client(two_tenants["mgr_b"])

    # Both tenants already have BOLT-01; creating another identical SKU across tenants works.
    res_a = client_a.post(
        "/api/v1/products/",
        {"sku": "SHARED-99", "name": "Shared A", "category": two_tenants["cat_a"].id},
        format="json",
    )
    res_b = client_b.post(
        "/api/v1/products/",
        {"sku": "SHARED-99", "name": "Shared B", "category": two_tenants["cat_b"].id},
        format="json",
    )
    assert res_a.status_code == 201
    assert res_b.status_code == 201

    # Duplicate SKU within the same company fails cleanly with 400.
    dup_a = client_a.post(
        "/api/v1/products/",
        {"sku": "SHARED-99", "name": "Duplicate A"},
        format="json",
    )
    assert dup_a.status_code == 400
    assert dup_a.json()["error"]["code"] == "validation_error"

    # Updating the same product with its own SKU succeeds.
    ok_patch = client_a.patch(
        f"/api/v1/products/{res_a.json()['id']}/",
        {"sku": "SHARED-99", "name": "Shared A Renamed"},
        format="json",
    )
    assert ok_patch.status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize(
    "resource,a_key,create_payload,patch_payload",
    [
        ("categories", "cat_a", {"name": "Safety"}, {"name": "Safety Gear"}),
        (
            "products",
            "prod_a",
            {"sku": "NEW-1", "name": "New Item"},
            {"name": "Renamed Item"},
        ),
        ("warehouses", "wh_a", {"name": "East Dock", "code": "ED1"}, {"code": "ED2"}),
        ("suppliers", "sup_a", {"name": "New Vendor"}, {"phone": "555-0100"}),
    ],
)
def test_role_matrix_staff_readonly_manager_and_admin_write(
    two_tenants, resource, a_key, create_payload, patch_payload
):
    existing_id = two_tenants[a_key].id

    # Staff: read-only
    staff_client = _client(two_tenants["staff_a"])
    assert staff_client.get(f"/api/v1/{resource}/").status_code == 200
    assert staff_client.get(f"/api/v1/{resource}/{existing_id}/").status_code == 200

    for res in (
        staff_client.post(f"/api/v1/{resource}/", create_payload, format="json"),
        staff_client.patch(f"/api/v1/{resource}/{existing_id}/", patch_payload, format="json"),
        staff_client.delete(f"/api/v1/{resource}/{existing_id}/"),
    ):
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "permission_denied"

    # Manager: create, edit, delete
    mgr_client = _client(two_tenants["mgr_a"])
    mgr_create = mgr_client.post(f"/api/v1/{resource}/", create_payload, format="json")
    assert mgr_create.status_code == 201
    created_id = mgr_create.json()["id"]
    assert (
        mgr_client.patch(
            f"/api/v1/{resource}/{created_id}/", patch_payload, format="json"
        ).status_code
        == 200
    )
    assert mgr_client.delete(f"/api/v1/{resource}/{created_id}/").status_code == 204

    # Admin: create, edit, delete
    admin_client = _client(two_tenants["admin_a"])
    adm_create = admin_client.post(f"/api/v1/{resource}/", create_payload, format="json")
    assert adm_create.status_code == 201
    adm_id = adm_create.json()["id"]
    assert (
        admin_client.patch(
            f"/api/v1/{resource}/{adm_id}/", patch_payload, format="json"
        ).status_code
        == 200
    )
    assert admin_client.delete(f"/api/v1/{resource}/{adm_id}/").status_code == 204


@pytest.mark.django_db
def test_filtering_search_ordering_protected_delete_and_openapi_jwt_scheme(two_tenants):
    client_a = _client(two_tenants["mgr_a"])
    cat_a = two_tenants["cat_a"]

    Product.objects.create(
        company=two_tenants["company_a"],
        sku="NUT-02",
        name="Lock Nut",
        category=cat_a,
        cost_price="5.00",
        is_active=False,
    )

    search_res = client_a.get("/api/v1/products/?search=NUT-02")
    assert search_res.status_code == 200
    assert search_res.json()["count"] == 1
    assert search_res.json()["results"][0]["sku"] == "NUT-02"

    filter_res = client_a.get("/api/v1/products/?is_active=true&ordering=-cost_price")
    assert filter_res.status_code == 200
    assert [p["sku"] for p in filter_res.json()["results"]] == ["BOLT-01"]

    # Deleting a category that still has products returns normalized 409 error envelope.
    del_cat = client_a.delete(f"/api/v1/categories/{cat_a.id}/")
    assert del_cat.status_code == 409
    assert set(del_cat.json()["error"].keys()) == {"code", "message", "details"}
    assert del_cat.json()["error"]["code"] == "conflict"

    # OpenAPI schema exposes JWT Bearer auth and lists all SimpleRouter endpoints.
    anon = APIClient()
    schema_res = anon.get("/api/schema/?format=json")
    assert schema_res.status_code == 200
    schema = schema_res.json()
    assert "jwtAuth" in schema["components"]["securitySchemes"]
    assert schema["components"]["securitySchemes"]["jwtAuth"]["scheme"] == "bearer"
    for expected_path in (
        "/api/v1/categories/",
        "/api/v1/products/",
        "/api/v1/warehouses/",
        "/api/v1/suppliers/",
        "/api/v1/users/",
        "/api/v1/invitations/",
    ):
        assert expected_path in schema["paths"]
    assert anon.get("/api/docs/").status_code == 200


@pytest.mark.django_db
def test_product_category_filter_blocks_cross_tenant_enumeration(two_tenants):
    client_b = _client(two_tenants["mgr_b"])
    cat_a = two_tenants["cat_a"]
    cat_b = two_tenants["cat_b"]

    res_other = client_b.get(f"/api/v1/products/?category={cat_a.id}")
    res_missing = client_b.get("/api/v1/products/?category=999999")

    assert res_other.status_code == 400
    assert res_missing.status_code == 400
    assert res_other.json() == res_missing.json()
    assert res_other.json()["error"]["code"] == "validation_error"

    res_own = client_b.get(f"/api/v1/products/?category={cat_b.id}")
    assert res_own.status_code == 200
    assert [item["id"] for item in res_own.json()["results"]] == [two_tenants["prod_b"].id]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "field,bad_value",
    [
        ("cost_price", "-0.01"),
        ("selling_price", "-1.00"),
        ("reorder_level", -1),
    ],
)
def test_negative_price_and_reorder_level_rejected_on_create_and_update(
    two_tenants, field, bad_value
):
    client_a = _client(two_tenants["mgr_a"])
    prod_a = two_tenants["prod_a"]
    prod_a.refresh_from_db()

    assert isinstance(Product._meta.get_field("cost_price"), models.DecimalField)
    assert isinstance(Product._meta.get_field("selling_price"), models.DecimalField)
    assert isinstance(ProductSerializer().fields["cost_price"], serializers.DecimalField)
    assert isinstance(ProductSerializer().fields["selling_price"], serializers.DecimalField)
    assert isinstance(prod_a.cost_price, Decimal)
    assert isinstance(prod_a.selling_price, Decimal)

    create_payload = {
        "sku": "NEG-CHECK-1",
        "name": "Negative Check",
        field: bad_value,
    }
    create_res = client_a.post("/api/v1/products/", create_payload, format="json")
    assert create_res.status_code == 400
    create_err = create_res.json()["error"]
    assert create_err["code"] == "validation_error"
    assert field in create_err["details"]

    patch_res = client_a.patch(
        f"/api/v1/products/{prod_a.id}/",
        {field: bad_value},
        format="json",
    )
    assert patch_res.status_code == 400
    patch_err = patch_res.json()["error"]
    assert patch_err["code"] == "validation_error"
    assert field in patch_err["details"]
