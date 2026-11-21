"""Server-side access control. Never rely on hiding buttons in templates."""
from functools import wraps

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import render
from django.utils import timezone

from tenants.models import TenantMembership
from tenants.models import TenantSubscription

from .models import TenantReactivationRequest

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
                latest = tenant.subscriptions.order_by("-created_at").first()
                request_allowed = TenantMembership.objects.filter(
                    tenant=tenant,
                    user=request.user,
                    is_active=True,
                    role__in=(TenantMembership.Role.OWNER, TenantMembership.Role.ADMIN),
                ).exists()
                return render(request, "accounts/tenant_unavailable.html", {
                    "tenant": tenant,
                    "reason": (
                        "pending" if tenant.status == "pending"
                        else "rejected" if tenant.status == "rejected"
                        else "suspended"
                    ),
                    "subscription": latest,
                    "can_pay": tenant.status == "suspended" and (
                        latest is not None and (
                            latest.status in (
                            TenantSubscription.Status.EXPIRED,
                            TenantSubscription.Status.PAST_DUE,
                            )
                            or latest.current_period_end <= timezone.now()
                        )
                    ),
                    "can_request": tenant.status == "suspended" and request_allowed,
                    "request_pending": tenant.reactivation_requests.filter(
                        status=TenantReactivationRequest.Status.PENDING,
                    ).exists(),
                }, status=403)
            current_subscription = tenant.subscriptions.filter(
                status__in=TenantSubscription.CURRENT_STATUSES,
            ).exists()
            latest = tenant.subscriptions.order_by("-created_at").first()
            if tenant.slug != "bestallies" and not current_subscription and (
                tenant.needs_subscription
                or (latest is not None and latest.status == TenantSubscription.Status.EXPIRED)
            ):
                return render(request, "accounts/tenant_unavailable.html", {
                    "tenant": tenant,
                    "reason": "subscription",
                    "subscription": latest,
                    "can_pay": True,
                    "can_request": False,
                    "request_pending": False,
                }, status=403)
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


def tenant_billing_required(view):
    """Allow an ISP owner/admin to view billing even while the tenant is suspended."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), settings.LOGIN_URL)
        tenant = current_tenant(request)
        if tenant is None:
            raise Http404
        membership = TenantMembership.objects.filter(
            tenant=tenant,
            user=request.user,
            is_active=True,
        ).first()
        if membership is None or membership.role not in (
            TenantMembership.Role.OWNER,
            TenantMembership.Role.ADMIN,
        ):
            raise PermissionDenied
        request.tenant = tenant
        request.membership = membership
        return view(request, *args, **kwargs)
    return wrapper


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
