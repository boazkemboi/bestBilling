from .models import TenantAuditEvent


def record_audit_event(
    *,
    tenant,
    action,
    summary,
    actor=None,
    object_type="",
    object_id="",
):
    return TenantAuditEvent.objects.create(
        tenant=tenant,
        actor=actor if getattr(actor, "is_authenticated", False) else None,
        action=action[:80],
        object_type=object_type[:80],
        object_id=str(object_id)[:80],
        summary=summary[:300],
    )
