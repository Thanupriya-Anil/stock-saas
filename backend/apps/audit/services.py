"""Service helper for recording tenant-scoped AuditLog entries."""

from apps.audit.models import AuditLog


def record_audit_log(
    *,
    company,
    actor,
    action: str,
    entity_type: str,
    entity_id: str | int,
    changes: dict | None = None,
) -> AuditLog:
    """Persist an AuditLog entry inside the caller's current transaction."""
    return AuditLog.objects.create(
        company=company,
        actor=actor if getattr(actor, "is_authenticated", False) else None,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        changes=changes or {},
    )
