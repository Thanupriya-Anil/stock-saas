"""Core abstract models and queryset helpers for shared-schema multi-tenancy."""

from django.db import models


class TimeStampedModel(models.Model):
    """Abstract base providing creation and update timestamps."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class TenantQuerySet(models.QuerySet):
    """QuerySet helper that makes tenant scoping explicit in services and commands."""

    def for_company(self, company):
        if company is None:
            return self.none()
        return self.filter(company=company)


class TenantModel(TimeStampedModel):
    """Abstract base for every tenant-owned model.

    Enforces a required, indexed `company` foreign key so all tenant data
    can be strictly partitioned in a shared database/schema.
    """

    company = models.ForeignKey(
        "accounts.Company",
        on_delete=models.CASCADE,
        related_name="%(app_label)s_%(class)s_set",
        db_index=True,
    )

    objects = TenantQuerySet.as_manager()

    class Meta:
        abstract = True
