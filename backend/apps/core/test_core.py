"""Phase 1 smoke tests for health check, OpenAPI docs, and tenant base classes."""

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Company, User
from apps.core.views import TenantViewSet


@pytest.mark.django_db
def test_health_check_returns_ok():
    client = APIClient()
    response = client.get("/api/v1/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.django_db
def test_openapi_docs_accessible():
    client = APIClient()
    response = client.get("/api/docs/")
    assert response.status_code == 200


@pytest.mark.django_db
def test_tenant_viewset_get_company():
    company_a = Company.objects.create(name="Alpha Corp", slug="alpha-corp")
    user_a = User.objects.create_user(
        email="alice@alpha.test", password="pass1234", full_name="Alice", company=company_a
    )

    view = TenantViewSet()

    class DummyRequest:
        user = user_a

    view.request = DummyRequest()
    assert view.get_company() == company_a
