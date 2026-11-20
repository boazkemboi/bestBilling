"""Resolve the tenant from the request host. Never rejects requests."""
from django.conf import settings
from django.core.exceptions import DisallowedHost

from tenants.models import Tenant, TenantDomain


def _normalize_host(host):
    host = host.strip().lower()
    if host.startswith("["):  # IPv6 literal: never a tenant domain
        return host
    return host.split(":")[0].rstrip(".")


def resolve_tenant(host):
    candidates = [host]
    if host.startswith("www."):
        candidates.append(host[4:])
    for candidate in candidates:
        entry = (
            TenantDomain.objects.select_related("tenant")
            .filter(domain=candidate, is_verified=True)
            .first()
        )
        if entry and entry.tenant.status != Tenant.Status.CLOSED:
            return entry.tenant, entry
    return None, None


class TenantMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.tenant = None
        request.tenant_domain = None
        if getattr(settings, "TENANT_MIDDLEWARE_ENABLED", True):
            try:
                host = _normalize_host(request.get_host())
            except DisallowedHost:
                host = ""
            if host:
                request.tenant, request.tenant_domain = resolve_tenant(host)
        return self.get_response(request)
