"""Server-side access control. Never rely on hiding buttons in templates."""
from functools import wraps

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import render

from tenants.models import TenantMembership

from .tenancy import current_tenant


def tenant_member_required(*roles):
    """Require login + active membership in the CURRENT tenant (optionally a role)."""
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path(), settings.LOGIN_URL)
            tenant = current_tenant(request)
            if tenant is None:
                raise Http404
            if tenant.status != "active":
                return render(request, "accounts/tenant_unavailable.html", {"tenant": tenant}, status=403)
            membership = TenantMembership.objects.filter(
                tenant=tenant, user=request.user, is_active=True
            ).first()
            if membership is None or (roles and membership.role not in roles):
                raise PermissionDenied
            request.tenant = tenant
            request.membership = membership
            return view(request, *args, **kwargs)
        return wrapper
    return decorator


def platform_required(view):
    """Platform (BestAllies) superusers only. Tenant owners never pass."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), settings.LOGIN_URL)
        if not request.user.is_superuser:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapper
