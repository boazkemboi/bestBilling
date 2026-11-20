"""Helpers for stamping new rows with their owning tenant."""
from django.core.exceptions import ImproperlyConfigured

FIRST_TENANT_SLUG = "bestallies"


def default_tenant():
    """The BestAllies Technologies tenant: used where no other tenant is known yet."""
    from tenants.models import Tenant
    try:
        return Tenant.objects.get(slug=FIRST_TENANT_SLUG)
    except Tenant.DoesNotExist:
        raise ImproperlyConfigured("First tenant 'bestallies' is missing; run migrations.")
