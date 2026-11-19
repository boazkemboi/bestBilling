"""
Tenant scoping hooks.

Every admin/support/portal query should pass through scoped() so that adding
multi-tenancy later is a change in this file, not in every view.
"""


def current_tenant(request):
    """Return the ISP (tenant) for this request. Single-tenant for now."""
    return None


def scoped(request, queryset):
    """Restrict a queryset to the current tenant. Currently returns it unchanged."""
    return queryset
