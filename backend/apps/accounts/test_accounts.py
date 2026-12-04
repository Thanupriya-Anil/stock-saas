"""Phase 2 tests: signup atomicity, JWT claims, invites, RBAC matrix, tenant isolation, audit, throttling."""

from datetime import timedelta

import pytest
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APIRequestFactory
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.models import Company, Invitation, User
from apps.audit.models import AuditLog
from apps.core.permissions import IsAdmin, IsManagerOrAbove, IsStaffOrAbove


@pytest.fixture(autouse=True)
def clear_throttle_cache():
    cache.clear()
    yield
    cache.clear()


def _create_tenant_user(
    *,
    company: Company,
    email: str,
    role: str = User.Role.STAFF,
    password: str = "Str0ngPass!23",
    is_active: bool = True,
) -> User:
    return User.objects.create_user(
        email=email,
        password=password,
        full_name=email.split("@")[0].title(),
        company=company,
        role=role,
        is_active=is_active,
    )


def _auth_client(user: User) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.mark.django_db
def test_signup_creates_company_and_first_admin_with_jwt():
    client = APIClient()
    response = client.post(
        "/api/v1/auth/signup/",
        {
            "company_name": "Northstar Logistics",
            "full_name": "Nora Admin",
            "email": "nora@northstar.test",
            "password": "ComplexPassword!99",
        },
        format="json",
    )
    assert response.status_code == 201
    body = response.json()
    assert body["user"]["role"] == User.Role.ADMIN
    assert body["user"]["company"]["name"] == "Northstar Logistics"
    assert "access" in body and "refresh" in body

    token = AccessToken(body["access"])
    assert token["role"] == User.Role.ADMIN
    assert token["company_id"] == body["user"]["company"]["id"]


@pytest.mark.django_db
def test_signup_atomicity_rolls_back_company_on_user_creation_failure(monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("Simulated user insert failure")

    monkeypatch.setattr(User.objects, "create_user", explode)

    client = APIClient()
    with pytest.raises(RuntimeError, match="Simulated user insert failure"):
        client.post(
            "/api/v1/auth/signup/",
            {
                "company_name": "Rollback Corp",
                "full_name": "Bob",
                "email": "bob@rollback.test",
                "password": "ComplexPassword!99",
            },
            format="json",
        )

    assert Company.objects.filter(name="Rollback Corp").count() == 0
    assert User.objects.filter(email="bob@rollback.test").count() == 0


@pytest.mark.django_db
def test_login_and_refresh_include_custom_claims_and_15min_access_lifetime():
    company = Company.objects.create(name="Apex Co", slug="apex-co")
    _create_tenant_user(company=company, email="mgr@apex.test", role=User.Role.MANAGER)

    client = APIClient()
    login_res = client.post(
        "/api/v1/auth/login/",
        {"email": "mgr@apex.test", "password": "Str0ngPass!23"},
        format="json",
    )
    assert login_res.status_code == 200
    login_data = login_res.json()

    access = AccessToken(login_data["access"])
    assert access["role"] == User.Role.MANAGER
    assert access["company_id"] == company.id
    assert access["exp"] - access["iat"] == 15 * 60

    refresh_res = client.post(
        "/api/v1/auth/refresh/",
        {"refresh": login_data["refresh"]},
        format="json",
    )
    assert refresh_res.status_code == 200
    refreshed_access = AccessToken(refresh_res.json()["access"])
    assert refreshed_access["role"] == User.Role.MANAGER
    assert refreshed_access["company_id"] == company.id


@pytest.mark.django_db
@pytest.mark.parametrize(
    "role,expected_admin,expected_manager,expected_staff",
    [
        (User.Role.ADMIN, True, True, True),
        (User.Role.MANAGER, False, True, True),
        (User.Role.STAFF, False, False, True),
    ],
)
def test_role_permission_matrix(role, expected_admin, expected_manager, expected_staff):
    company = Company.objects.create(name="Matrix Co", slug="matrix-co")
    user = _create_tenant_user(company=company, email=f"{role.lower()}@matrix.test", role=role)

    factory = APIRequestFactory()
    request = factory.get("/")
    request.user = user

    assert IsAdmin().has_permission(request, None) is expected_admin
    assert IsManagerOrAbove().has_permission(request, None) is expected_manager
    assert IsStaffOrAbove().has_permission(request, None) is expected_staff

    client = _auth_client(user)
    me_res = client.get("/api/v1/auth/me/")
    assert me_res.status_code == 200

    users_res = client.get("/api/v1/users/")
    invites_res = client.get("/api/v1/invitations/")
    expected_status = 200 if expected_admin else 403
    assert users_res.status_code == expected_status
    assert invites_res.status_code == expected_status


@pytest.mark.django_db
def test_tenant_isolation_on_users_and_invitations_returns_404():
    company_a = Company.objects.create(name="Tenant A", slug="tenant-a")
    company_b = Company.objects.create(name="Tenant B", slug="tenant-b")

    admin_a = _create_tenant_user(company=company_a, email="admin@a.test", role=User.Role.ADMIN)
    user_b = _create_tenant_user(company=company_b, email="staff@b.test", role=User.Role.STAFF)
    invite_b = Invitation.objects.create(
        company=company_b,
        email="new@b.test",
        role=User.Role.STAFF,
        token="secret-b-token",
        expires_at=timezone.now() + timedelta(days=2),
    )

    client_a = _auth_client(admin_a)

    list_res = client_a.get("/api/v1/users/")
    assert list_res.status_code == 200
    returned_ids = {u["id"] for u in list_res.json()["results"]}
    assert returned_ids == {admin_a.id}

    # Cross-tenant detail, role update, deactivate, and invite lookups must return 404 (never 403).
    assert client_a.get(f"/api/v1/users/{user_b.id}/").status_code == 404
    assert (
        client_a.patch(
            f"/api/v1/users/{user_b.id}/", {"role": User.Role.ADMIN}, format="json"
        ).status_code
        == 404
    )
    assert client_a.post(f"/api/v1/users/{user_b.id}/deactivate/").status_code == 404
    assert client_a.get(f"/api/v1/invitations/{invite_b.id}/").status_code == 404


@pytest.mark.django_db
def test_invite_flow_valid_reused_and_expired(capsys):
    company = Company.objects.create(name="Invite Co", slug="invite-co")
    admin = _create_tenant_user(company=company, email="admin@invite.test", role=User.Role.ADMIN)
    client = _auth_client(admin)

    create_res = client.post(
        "/api/v1/invitations/",
        {"email": "hire@invite.test", "role": User.Role.MANAGER},
        format="json",
    )
    assert create_res.status_code == 201
    token = create_res.json()["token"]
    captured = capsys.readouterr()
    assert token in captured.out

    anon = APIClient()
    accept_res = anon.post(
        "/api/v1/auth/accept-invite/",
        {"token": token, "password": "ComplexPassword!99", "full_name": "New Manager"},
        format="json",
    )
    assert accept_res.status_code == 201
    created_user = User.objects.get(email="hire@invite.test")
    assert created_user.company_id == company.id
    assert created_user.role == User.Role.MANAGER
    assert Invitation.objects.get(token=token).accepted_at is not None

    # Reusing an accepted token must fail.
    reuse_res = anon.post(
        "/api/v1/auth/accept-invite/",
        {"token": token, "password": "ComplexPassword!99"},
        format="json",
    )
    assert reuse_res.status_code == 400
    assert reuse_res.json()["error"]["code"] == "validation_error"

    # Expired token must fail.
    expired_invite = Invitation.objects.create(
        company=company,
        email="late@invite.test",
        role=User.Role.STAFF,
        token="expired-token-123",
        expires_at=timezone.now() - timedelta(minutes=1),
    )
    expired_res = anon.post(
        "/api/v1/auth/accept-invite/",
        {"token": expired_invite.token, "password": "ComplexPassword!99"},
        format="json",
    )
    assert expired_res.status_code == 400
    assert not User.objects.filter(email="late@invite.test").exists()


@pytest.mark.django_db
def test_role_change_and_deactivation_write_audit_logs():
    company = Company.objects.create(name="Audit Co", slug="audit-co")
    admin = _create_tenant_user(company=company, email="admin@audit.test", role=User.Role.ADMIN)
    staff = _create_tenant_user(company=company, email="staff@audit.test", role=User.Role.STAFF)
    client = _auth_client(admin)

    role_res = client.patch(
        f"/api/v1/users/{staff.id}/",
        {"role": User.Role.MANAGER},
        format="json",
    )
    assert role_res.status_code == 200
    assert role_res.json()["role"] == User.Role.MANAGER

    role_log = AuditLog.objects.get(company=company, action="USER_ROLE_CHANGED")
    assert role_log.actor_id == admin.id
    assert role_log.entity_type == "User"
    assert role_log.entity_id == str(staff.id)
    assert role_log.changes == {"role": {"from": User.Role.STAFF, "to": User.Role.MANAGER}}

    deactivate_res = client.post(f"/api/v1/users/{staff.id}/deactivate/")
    assert deactivate_res.status_code == 200
    assert deactivate_res.json()["is_active"] is False

    deact_log = AuditLog.objects.get(company=company, action="USER_DEACTIVATED")
    assert deact_log.actor_id == admin.id
    assert deact_log.entity_id == str(staff.id)
    assert deact_log.changes == {"is_active": {"from": True, "to": False}}

    # Admin cannot deactivate themselves.
    self_deact = client.post(f"/api/v1/users/{admin.id}/deactivate/")
    assert self_deact.status_code == 400


@pytest.mark.django_db
def test_auth_endpoints_enforce_scoped_rate_throttle(settings):
    # Override DRF throttle rates for this test and reset cached rate map on the throttle class.
    from rest_framework.throttling import ScopedRateThrottle

    original_rates = ScopedRateThrottle.THROTTLE_RATES
    with override_settings(
        REST_FRAMEWORK={
            **settings.REST_FRAMEWORK,
            "DEFAULT_THROTTLE_RATES": {"auth": "2/min"},
        }
    ):
        ScopedRateThrottle.THROTTLE_RATES = {"auth": "2/min"}
        try:
            client = APIClient()
            for _ in range(2):
                res = client.post(
                    "/api/v1/auth/login/",
                    {"email": "nobody@test.com", "password": "wrong"},
                    format="json",
                )
                assert res.status_code == 401

            throttled = client.post(
                "/api/v1/auth/login/",
                {"email": "nobody@test.com", "password": "wrong"},
                format="json",
            )
            assert throttled.status_code == 429
            assert throttled.json()["error"]["code"] == "rate_limited"
        finally:
            ScopedRateThrottle.THROTTLE_RATES = original_rates


@pytest.mark.django_db
def test_deactivated_user_cannot_login_or_refresh():
    company = Company.objects.create(name="Lockout Co", slug="lockout-co")
    user = _create_tenant_user(company=company, email="user@lockout.test", role=User.Role.STAFF)

    anon = APIClient()
    login_res = anon.post(
        "/api/v1/auth/login/",
        {"email": "user@lockout.test", "password": "Str0ngPass!23"},
        format="json",
    )
    assert login_res.status_code == 200
    refresh_token = login_res.json()["refresh"]

    user.is_active = False
    user.save(update_fields=["is_active"])

    blocked_login = anon.post(
        "/api/v1/auth/login/",
        {"email": "user@lockout.test", "password": "Str0ngPass!23"},
        format="json",
    )
    assert blocked_login.status_code == 401
    assert blocked_login.json()["error"]["code"] == "authentication_error"

    blocked_refresh = anon.post(
        "/api/v1/auth/refresh/",
        {"refresh": refresh_token},
        format="json",
    )
    assert blocked_refresh.status_code == 401
    assert blocked_refresh.json()["error"]["code"] == "authentication_error"


@pytest.mark.django_db
def test_last_active_admin_cannot_be_demoted_or_deactivated():
    company = Company.objects.create(name="Sole Admin Co", slug="sole-admin-co")
    admin = _create_tenant_user(company=company, email="sole@admin.test", role=User.Role.ADMIN)
    client = _auth_client(admin)

    demote_res = client.patch(
        f"/api/v1/users/{admin.id}/",
        {"role": User.Role.MANAGER},
        format="json",
    )
    assert demote_res.status_code == 400
    assert demote_res.json()["error"]["code"] == "validation_error"

    deact_patch = client.patch(
        f"/api/v1/users/{admin.id}/",
        {"is_active": False},
        format="json",
    )
    assert deact_patch.status_code == 400

    deact_action = client.post(f"/api/v1/users/{admin.id}/deactivate/")
    assert deact_action.status_code == 400

    admin.refresh_from_db()
    assert admin.role == User.Role.ADMIN
    assert admin.is_active is True


@pytest.mark.django_db
def test_patch_user_cannot_change_company():
    company_a = Company.objects.create(name="Comp A", slug="comp-a")
    company_b = Company.objects.create(name="Comp B", slug="comp-b")
    admin_a = _create_tenant_user(company=company_a, email="admin@compa.test", role=User.Role.ADMIN)
    staff_a = _create_tenant_user(company=company_a, email="staff@compa.test", role=User.Role.STAFF)

    client = _auth_client(admin_a)
    res = client.patch(
        f"/api/v1/users/{staff_a.id}/",
        {"company": company_b.id, "role": User.Role.MANAGER, "full_name": "Hacked"},
        format="json",
    )
    assert res.status_code == 200
    staff_a.refresh_from_db()
    assert staff_a.company_id == company_a.id
    assert staff_a.role == User.Role.MANAGER
    assert staff_a.full_name != "Hacked"


@pytest.mark.django_db
def test_duplicate_email_on_signup_and_accept_invite_returns_400():
    company = Company.objects.create(name="Dup Co", slug="dup-co")
    _create_tenant_user(company=company, email="taken@dup.test", role=User.Role.ADMIN)

    anon = APIClient()
    dup_signup = anon.post(
        "/api/v1/auth/signup/",
        {
            "company_name": "Other Co",
            "full_name": "Dup",
            "email": "TAKEN@dup.test",
            "password": "ComplexPassword!99",
        },
        format="json",
    )
    assert dup_signup.status_code == 400
    assert dup_signup.json()["error"]["code"] == "validation_error"

    invite = Invitation.objects.create(
        company=company,
        email="taken@dup.test",
        role=User.Role.STAFF,
        token="dup-email-token",
        expires_at=timezone.now() + timedelta(days=1),
    )
    dup_accept = anon.post(
        "/api/v1/auth/accept-invite/",
        {"token": invite.token, "password": "ComplexPassword!99"},
        format="json",
    )
    assert dup_accept.status_code == 400
    assert dup_accept.json()["error"]["code"] == "validation_error"


@pytest.mark.django_db
def test_company_settings_admin_only_and_audits_allow_negative_stock():
    company_a = Company.objects.create(name="Settings A", slug="settings-a")
    company_b = Company.objects.create(name="Settings B", slug="settings-b")
    admin_a = _create_tenant_user(company=company_a, email="admin@sa.test", role=User.Role.ADMIN)
    mgr_a = _create_tenant_user(company=company_a, email="mgr@sa.test", role=User.Role.MANAGER)
    staff_a = _create_tenant_user(company=company_a, email="staff@sa.test", role=User.Role.STAFF)

    assert _auth_client(mgr_a).get("/api/v1/company/settings/").status_code == 403
    assert _auth_client(staff_a).get("/api/v1/company/settings/").status_code == 403
    assert (
        _auth_client(mgr_a)
        .patch("/api/v1/company/settings/", {"allow_negative_stock": True}, format="json")
        .status_code
        == 403
    )

    admin_client = _auth_client(admin_a)
    get_res = admin_client.get("/api/v1/company/settings/")
    assert get_res.status_code == 200
    assert get_res.json()["id"] == company_a.id
    assert get_res.json()["allow_negative_stock"] is False

    patch_res = admin_client.patch(
        "/api/v1/company/settings/",
        {"allow_negative_stock": True},
        format="json",
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["allow_negative_stock"] is True

    company_a.refresh_from_db()
    company_b.refresh_from_db()
    assert company_a.allow_negative_stock is True
    assert company_b.allow_negative_stock is False

    log = AuditLog.objects.get(company=company_a, action="COMPANY_SETTINGS_UPDATED")
    assert log.actor_id == admin_a.id
    assert log.entity_type == "Company"
    assert log.entity_id == str(company_a.id)
    assert log.changes == {"allow_negative_stock": {"from": False, "to": True}}
