from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib import messages
from django.http import Http404
from django.db.models import Sum
from django.utils import timezone
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from tenants.models import SaaSPlan, TenantMembership, TenantPayment, TenantSubscription

from . import platform_services as platform_svc
from .forms_platform import SaaSRenewalForm
from .integration_services import IntegrationError, daraja_stk_push, platform_mpesa_config
from .models import Customer, Package, Payment
from .permissions import tenant_billing_required, tenant_member_required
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
    if tenant is not None and tenant.status == "rejected":
        return render(request, "accounts/tenant_unavailable.html", {
            "tenant": tenant,
            "reason": "rejected",
        }, status=403)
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


@tenant_billing_required
def billing_renewal(request):
    tenant = request.tenant
    latest = tenant.subscriptions.order_by("-created_at").first()
    can_pay = tenant.status == "active" or (
        tenant.status == "suspended"
        and latest is not None
        and (
            latest.status in (TenantSubscription.Status.EXPIRED, TenantSubscription.Status.PAST_DUE)
            or latest.current_period_end <= timezone.now()
        )
    )
    if tenant.status in ("pending", "closed", "rejected"):
        return render(request, "accounts/tenant_unavailable.html", {
            "tenant": tenant,
            "reason": "pending" if tenant.status == "pending" else tenant.status,
        }, status=403)

    form = SaaSRenewalForm(request.POST or None)
    if latest is not None and latest.plan_id:
        form.fields["plan"].initial = latest.plan_id
    if request.method == "POST" and form.is_valid():
        if not can_pay:
            form.add_error(None, "This account was suspended by an administrator. Submit a reactivation request instead.")
        else:
            payment = None
            try:
                config = platform_mpesa_config()
                payment = platform_svc.create_saas_payment(tenant, form.cleaned_data["plan"])
                response = daraja_stk_push(
                    config,
                    form.cleaned_data["phone"],
                    payment.amount,
                    f"BB{payment.pk}",
                )
            except (IntegrationError, platform_svc.TransitionError) as exc:
                if payment is not None:
                    payment.status = TenantPayment.Status.FAILED
                    payment.save(update_fields=["status"])
                form.add_error(None, str(exc))
            else:
                payment.checkout_request_id = response["CheckoutRequestID"]
                payment.save(update_fields=["checkout_request_id"])
                return redirect("site:billing_payment", payment_id=payment.pk)
    return render(request, "accounts/billing_renewal.html", {
        "tenant": tenant,
        "form": form,
        "can_pay": can_pay,
        "latest": latest,
        "plans": SaaSPlan.objects.filter(is_active=True),
    })


@tenant_billing_required
def billing_payment(request, payment_id):
    payment = get_object_or_404(
        TenantPayment.objects.select_related("subscription__plan"),
        pk=payment_id,
        tenant=request.tenant,
    )
    return render(request, "accounts/billing_payment.html", {"payment": payment})


@require_POST
@tenant_billing_required
def request_reactivation(request):
    if request.tenant.status != "suspended":
        raise Http404
    platform_svc.request_tenant_reactivation(request.tenant, request.user)
    messages.success(request, "Your reactivation request has been sent to BestAllies for review.")
    return redirect("site:billing_renewal")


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
