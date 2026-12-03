"""Core serializer utilities for tenant-safe foreign-key resolution."""

from rest_framework import serializers


class TenantScopedPrimaryKeyRelatedField(serializers.PrimaryKeyRelatedField):
    """PrimaryKeyRelatedField that restricts lookups to the caller's company.

    If a client submits an ID belonging to another tenant, validation fails
    against the scoped queryset instead of leaking existence or linking
    cross-tenant records.
    """

    def get_queryset(self):
        queryset = super().get_queryset()
        request = self.context.get("request")
        if queryset is None or request is None:
            return queryset.none() if queryset is not None else None

        user = getattr(request, "user", None)
        company = getattr(user, "company", None) if user and user.is_authenticated else None
        if company is None:
            return queryset.none()

        return queryset.filter(company=company)
