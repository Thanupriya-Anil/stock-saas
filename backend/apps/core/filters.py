"""Reusable tenant-scoping helpers for django-filter FilterSets."""


def tenant_queryset_for(model):
    """Return a callable queryset factory for ModelChoiceFilter scoped to request.user.company.

    Prevents cross-tenant ID enumeration via query parameters (e.g. ?category=<other_id>):
    foreign IDs are excluded from the filter's valid choices, so they fail validation
    with the exact same 400 response as a nonexistent ID.
    """

    def _get_queryset(request):
        user = getattr(request, "user", None)
        company = getattr(user, "company", None) if user and user.is_authenticated else None
        if company is None:
            return model.objects.none()
        return model.objects.filter(company=company)

    return _get_queryset
