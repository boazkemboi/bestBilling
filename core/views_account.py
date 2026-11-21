from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.db.models import Sum
from django.utils import timezone
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from tenants.models import TenantMembership

from .models import Customer, Package, Payment
from .permissions import tenant_member_required
from .tenancy import current_tenant, scoped


def _safe_next(request, default):
    nxt = request.POST.get("next") or request.GET.get("next") or ""
    if nxt and url_has_allowed_host_and_scheme(
        nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return nxt
    return default


@never_cache
def login_view(request):
    tenant = current_tenant(request)
    if request.user.is_authenticated and tenant is not None and TenantMembership.objects.filter(
        tenant=tenant, user=request.user, is_active=True
    ).exists():
        return redirect("site:app_home")

    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == "POST":
        if tenant is None:
            form.add_error(None, "This address is not linked to an ISP account.")
        elif form.is_valid():
            user = form.get_user()
            if TenantMembership.objects.filter(tenant=tenant, user=user, is_active=True).exists():
                login(request, user)
                return redirect(_safe_next(request, "/app/"))
            form.add_error(None, "Your account does not have access to this ISP.")
    return render(request, "accounts/login.html", {
        "form": form,
        "next": request.POST.get("next") or request.GET.get("next") or "",
    })


@require_POST
def logout_view(request):
    logout(request)
    return redirect("site:home")


@tenant_member_required()
def app_home(request):
    today = timezone.localdate()
    month_start = today.replace(day=1)

    customers = scoped(request, Customer.objects.all())
    packages = scoped(request, Package.objects.all())

    payments = scoped(
        request,
        Payment.objects.select_related("customer", "package")
    ).filter(customer__tenant=request.tenant)

    completed_payments = payments.filter(status="completed")

    today_revenue = completed_payments.filter(
        completed_at__date=today,
    ).aggregate(total=Sum("amount"))["total"] or 0

    month_revenue = completed_payments.filter(
        completed_at__date__gte=month_start,
        completed_at__date__lte=today,
    ).aggregate(total=Sum("amount"))["total"] or 0

    return render(request, "tenant_app/home.html", {
        "tenant": request.tenant,
        "membership": request.membership,
        "customer_count": customers.count(),
        "active_count": customers.filter(is_active=True).count(),
        "inactive_count": customers.filter(is_active=False).count(),
        "hotspot_count": customers.filter(service_type="hotspot").count(),
        "pppoe_count": customers.filter(service_type="pppoe").count(),
        "package_count": packages.filter(is_active=True).count(),
        "today_revenue": today_revenue,
        "month_revenue": month_revenue,
        "recent_payments": payments.order_by("-created_at")[:5],
    })
