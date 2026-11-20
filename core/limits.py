"""Plan limits, derived from the tenant's current subscription. Enforced server-side."""
from tenants.models import TenantSubscription

EXEMPT_SLUGS = {"bestallies"}
LABELS = {"customers": "customers", "routers": "routers", "staff": "staff members"}


def current_subscription(tenant):
    return (TenantSubscription.objects
            .filter(tenant=tenant, status__in=TenantSubscription.CURRENT_STATUSES)
            .select_related("plan").first())


def limit_for(tenant, kind):
    """The plan limit, or None when unlimited (exempt tenant or no current subscription)."""
    if tenant.slug in EXEMPT_SLUGS:
        return None
    sub = current_subscription(tenant)
    return getattr(sub.plan, f"max_{kind}") if sub else None


def usage(tenant, kind):
    from tenants.models import TenantMembership
    from .models import Customer, Router
    if kind == "customers":
        return Customer.objects.filter(tenant=tenant).count()
    if kind == "routers":
        return Router.objects.filter(tenant=tenant).count()
    if kind == "staff":
        return TenantMembership.objects.filter(tenant=tenant, is_active=True).count()
    raise ValueError(kind)


def check_can_add(tenant, kind):
    """An error message if adding one more would exceed the plan, else None."""
    limit = limit_for(tenant, kind)
    if limit is not None and usage(tenant, kind) >= limit:
        return (f"Your plan allows up to {limit} {LABELS[kind]}. "
                "Contact BestAllies to upgrade your plan.")
    return None
