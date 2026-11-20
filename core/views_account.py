from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from tenants.models import TenantMembership

from .models import Customer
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
    customers = scoped(request, Customer.objects.all())
    return render(request, "tenant_app/home.html", {
        "tenant": request.tenant,
        "membership": request.membership,
        "customer_count": customers.count(),
        "active_count": customers.filter(is_active=True).count(),
    })
