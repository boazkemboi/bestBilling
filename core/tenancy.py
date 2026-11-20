"""
Tenant scoping. Every admin/support/portal/public query goes through scoped().
No tenant resolved means no rows: the safe default.
"""
from django.conf import settings


def current_tenant(request):
    tenant = getattr(request, "tenant", None)
    if tenant is None and not getattr(settings, "TENANT_MIDDLEWARE_ENABLED", True):
        from .tenant_utils import default_tenant  # kill-switch: single-tenant mode
        return default_tenant()
    return tenant


def scoped(request, queryset):
    tenant = current_tenant(request)
    if tenant is None:
        return queryset.none()
    return queryset.filter(tenant=tenant)
