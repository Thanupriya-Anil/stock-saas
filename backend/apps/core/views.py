"""Core ViewSet and health check endpoints."""

from rest_framework import permissions, status, viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView


class TenantMixin:
    """Shared helper to resolve and enforce the caller's single Company."""

    def get_company(self):
        user = getattr(self.request, "user", None)
        company = getattr(user, "company", None) if user and user.is_authenticated else None
        if company is None:
            raise PermissionDenied("User is not associated with a company.")
        return company


class TenantViewSet(TenantMixin, viewsets.ModelViewSet):
    """Base ModelViewSet enforcing strict single-company tenant isolation.

    1. `get_queryset()` filters every query (list, retrieve, update, destroy)
       to `request.user.company`. Because DRF's `get_object()` queries against
       this filtered queryset, any cross-tenant ID automatically returns 404
       (never 403), preventing attackers from probing record existence.
    2. `perform_create()` injects `company=request.user.company` server-side
       so clients never supply or spoof `company` in request payloads.
    """

    def get_queryset(self):
        queryset = super().get_queryset()
        return queryset.filter(company=self.get_company())

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())


class HealthCheckView(APIView):
    """Unauthenticated liveness probe for Docker / load balancers."""

    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        return Response({"status": "ok"}, status=status.HTTP_200_OK)
