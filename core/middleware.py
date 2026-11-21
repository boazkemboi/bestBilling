"""Resolve the tenant from the request host. Never rejects requests."""
from django.core.cache import cache
from django.conf import settings
from django.core.exceptions import DisallowedHost
from django.shortcuts import redirect, render

from tenants.models import Tenant, TenantDomain

RESERVED_SUBDOMAINS = {
    "www", "admin", "api", "mail", "platform", "app", "static", "root",
    "login", "billing", "register", "registration",
}


def _normalize_host(host):
    host = host.strip().lower()
    if host.startswith("["):  # IPv6 literal: never a tenant domain
        return host
    return host.split(":")[0].rstrip(".")


def invalidate_tenant_host_cache(host):
    domain = host.strip().lower().rstrip(".")
    cache.delete("tenant-host:" + domain)
    if domain.startswith("www."):
        cache.delete("tenant-host:" + domain[4:])
    else:
        cache.delete("tenant-host:www." + domain)


def resolve_tenant(host):
    cached = cache.get("tenant-host:" + host)
    if cached is not None:
        tenant_id, domain_id = cached
        if not tenant_id:
            return None, None
        try:
            tenant = Tenant.objects.get(pk=tenant_id)
            entry = TenantDomain.objects.select_related("tenant").get(pk=domain_id)
            if (
                entry.tenant_id == tenant.pk
                and entry.domain == host
                and entry.is_verified
                and tenant.status != Tenant.Status.CLOSED
            ):
                return tenant, entry
        except (Tenant.DoesNotExist, TenantDomain.DoesNotExist):
            cache.delete("tenant-host:" + host)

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
            cache.set("tenant-host:" + host, (str(entry.tenant_id), entry.pk), 300)
            return entry.tenant, entry
    cache.set("tenant-host:" + host, (None, None), 300)
    return None, None


class TenantMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.tenant = None
        request.tenant_domain = None
        request.host_kind = "unknown"
        if getattr(settings, "TENANT_MIDDLEWARE_ENABLED", True):
            try:
                host = _normalize_host(request.get_host())
            except DisallowedHost:
                host = ""
            if host:
                base_domain = getattr(settings, "TENANT_BASE_DOMAIN", "bestallies.top").lower()
                if host == base_domain or host == "www." + base_domain:
                    request.host_kind = "root"
                else:
                    subdomain = host[:-len(base_domain)].rstrip(".") if host.endswith("." + base_domain) else ""
                    if subdomain:
                        if subdomain in RESERVED_SUBDOMAINS:
                            request.host_kind = "reserved"
                        elif "." in subdomain:
                            request.host_kind = "unknown"
                        else:
                            request.tenant, request.tenant_domain = resolve_tenant(host)
                            request.host_kind = "tenant" if request.tenant is not None else "unknown"
                    else:
                        request.tenant, request.tenant_domain = resolve_tenant(host)
                        if request.tenant is not None:
                            request.host_kind = "tenant"

                if request.host_kind in {"tenant", "unknown", "reserved"} and request.path == "/":
                    if request.host_kind == "tenant":
                        return redirect("/login/")
                    return render(request, "accounts/tenant_not_found.html", status=404)
                if request.host_kind == "tenant" and request.path.rstrip("/") in {
                    "/packages", "/services", "/about", "/contact"
                }:
                    return redirect("/login/")
        return self.get_response(request)
