from datetime import timedelta
from functools import wraps

from django.contrib import messages
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.views import redirect_to_login
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from tenants.models import (
    SaaSPlan, Tenant, TenantDomain, TenantPayment, TenantSubscription,
)

from . import platform_services as svc
from .forms_platform import (
    AdministratorCreateForm,
    DomainForm,
    PlanForm,
    PlatformMpesaSettingsForm,
    SubscriptionForm,
    TenantCreateForm,
)
from .models import Customer, Package, Payment
from .models import PlatformMpesaSettings, TenantReactivationRequest
from .permissions import platform_required
from .middleware import invalidate_tenant_host_cache


def platform_view(view):
    """Platform host only, superusers only. Anonymous users go to the admin login."""
    guarded = platform_required(view)

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        if tenant is not None and tenant.slug != "bestallies":
            raise Http404  # the console is never served on another ISP's domain
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), "/admin/login/")
        return guarded(request, *args, **kwargs)
    return wrapper


def _form_page(request, form, title, submit="Save", back="platform:dashboard", note=""):
    return render(request, "platform/form.html", {
        "form": form, "title": title, "submit": submit, "back": back, "note": note,
    })


@platform_view
def dashboard(request):
    now = timezone.now()
    current = TenantSubscription.objects.filter(status__in=TenantSubscription.CURRENT_STATUSES)
    ctx = {
        "counts": {s: Tenant.objects.filter(status=s).count() for s in Tenant.Status.values},
        "total": Tenant.objects.count(),
        "expiring": current.filter(current_period_end__gte=now,
                                   current_period_end__lte=now + timedelta(days=7)).count(),
        "overdue": current.filter(current_period_end__lt=now).count(),
        "no_subscription": Tenant.objects.filter(status="active").exclude(
            subscriptions__status__in=TenantSubscription.CURRENT_STATUSES).count(),
        "customers_total": Customer.objects.count(),
        "saas_revenue": TenantPayment.objects.filter(status="completed").aggregate(s=Sum("amount"))["s"] or 0,
        "reactivation_requests": TenantReactivationRequest.objects.filter(
            status=TenantReactivationRequest.Status.PENDING,
        ).select_related("tenant", "requested_by")[:10],
        "reactivation_request_count": TenantReactivationRequest.objects.filter(
            status=TenantReactivationRequest.Status.PENDING,
        ).count(),
        "recent": Tenant.objects.annotate(customer_count=Count("customers")).order_by("-created_at")[:8],
    }
    return render(request, "platform/dashboard.html", ctx)


@platform_view
def tenant_list(request):
    qs = Tenant.objects.annotate(customer_count=Count("customers", distinct=True))
    status = request.GET.get("status", "")
    q = request.GET.get("q", "").strip()
    if status in Tenant.Status.values:
        qs = qs.filter(status=status)
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(slug__icontains=q) | Q(domains__domain__icontains=q)).distinct()
    page = Paginator(qs.order_by("-created_at"), 25).get_page(request.GET.get("page"))
    params = request.GET.copy(); params.pop("page", None)
    return render(request, "platform/tenants.html", {
        "page": page, "status": status, "q": q, "qs": params.urlencode(),
        "statuses": Tenant.Status.choices,
    })


@platform_view
def tenant_create(request):
    form = TenantCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            tenant = svc.create_tenant_with_owner(form.cleaned_data, request.user)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, f"{tenant.name} was created.")
            return redirect("platform:tenant_detail", pk=tenant.pk)
    return _form_page(request, form, "Onboard a new ISP", "Create ISP", "platform:tenant_list")


@platform_view
def tenant_detail(request, pk):
    tenant = get_object_or_404(Tenant, pk=pk)
    customers = Customer.objects.filter(tenant=tenant)
    subscription = tenant.subscriptions.filter(
        status__in=TenantSubscription.CURRENT_STATUSES).select_related("plan").first()
    if subscription is None:
        subscription = tenant.subscriptions.select_related("plan").first()
    history = LogEntry.objects.filter(
        content_type=ContentType.objects.get_for_model(Tenant), object_id=str(tenant.pk)
    ).select_related("user")[:10]
    return render(request, "platform/tenant_detail.html", {
        "tenant": tenant,
        "domains": tenant.domains.order_by("-is_primary", "domain"),
        "memberships": tenant.memberships.select_related("user").order_by("role"),
        "subscription": subscription,
        "stats": {
            "customers": customers.count(),
            "active": customers.filter(is_active=True).count(),
            "packages": Package.objects.filter(tenant=tenant).count(),
            "payments": Payment.objects.filter(tenant=tenant).count(),
        },
        "history": history,
    })


@require_POST
@platform_view
def tenant_action(request, pk, action):
    try:
        tenant = svc.change_tenant_status(pk, action, request.user)
    except Tenant.DoesNotExist:
        raise Http404
    except svc.TransitionError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{tenant.name} is now {tenant.get_status_display().lower()}.")
    return redirect("platform:tenant_detail", pk=pk)


@platform_view
def domain_add(request, pk):
    tenant = get_object_or_404(Tenant, pk=pk)
    form = DomainForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            svc.add_domain(tenant, form.cleaned_data["domain"], form.cleaned_data["is_primary"],
                           form.cleaned_data["is_verified"], request.user)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Domain added.")
            return redirect("platform:tenant_detail", pk=tenant.pk)
    return _form_page(request, form, f"Add domain to {tenant.name}", "Add domain", "platform:tenant_list",
                      "A domain only resolves to this ISP once it is verified. Verify after DNS and Nginx are ready.")


@require_POST
@platform_view
def domain_toggle(request, pk):
    entry = get_object_or_404(TenantDomain.objects.select_related("tenant"), pk=pk)
    entry.is_verified = not entry.is_verified
    entry.save()
    invalidate_tenant_host_cache(entry.domain)
    svc.audit(request.user, entry.tenant, 2, f"Domain {entry.domain} verified={entry.is_verified}")
    messages.success(request, f"{entry.domain} is now {'verified' if entry.is_verified else 'unverified'}.")
    return redirect("platform:tenant_detail", pk=entry.tenant_id)


@platform_view
def subscription_assign(request, pk):
    tenant = get_object_or_404(Tenant, pk=pk)
    form = SubscriptionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            svc.start_subscription(tenant, form.cleaned_data["plan"], form.cleaned_data["status"],
                                   form.cleaned_data.get("trial_days") or 14, request.user)
        except svc.TransitionError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Subscription updated.")
        return redirect("platform:tenant_detail", pk=tenant.pk)
    return _form_page(request, form, f"Subscription for {tenant.name}", "Apply", "platform:tenant_list",
                      "Any current subscription is cancelled and replaced.")


@platform_view
def plan_list(request):
    plans = SaaSPlan.objects.annotate(
        tenants=Count("subscriptions", filter=Q(subscriptions__status__in=TenantSubscription.CURRENT_STATUSES))
    )
    return render(request, "platform/plans.html", {"plans": plans})


@platform_view
def plan_edit(request, pk=None):
    plan = get_object_or_404(SaaSPlan, pk=pk) if pk else None
    form = PlanForm(request.POST or None, instance=plan)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Plan saved.")
        return redirect("platform:plan_list")
    return _form_page(request, form, "Edit plan" if plan else "New plan", "Save plan", "platform:plan_list")


@platform_view
def mpesa_settings(request):
    config = PlatformMpesaSettings.objects.filter(pk=1).first()
    if config is None:
        config = PlatformMpesaSettings(pk=1)
    form = PlatformMpesaSettingsForm(request.POST or None, instance=config)
    if request.method == "POST" and form.is_valid():
        config = form.save()
        svc.audit(request.user, config, CHANGE, "SaaS M-Pesa configuration updated")
        messages.success(request, "SaaS M-Pesa configuration saved.")
        return redirect("platform:mpesa_settings")
    note = (
        "Custom SaaS M-Pesa credentials are enabled. Secret values are encrypted and never displayed."
        if config.is_enabled
        else "SaaS billing currently falls back to the existing environment M-Pesa credentials. "
        "Enable this configuration to use a separate merchant account."
    )
    return render(request, "platform/mpesa_settings.html", {
        "form": form,
        "title": "SaaS M-Pesa settings",
        "note": note,
        "submit": "Save settings",
        "back": "platform:dashboard",
    })



@platform_view
def administrator_create(request, pk):
    tenant = get_object_or_404(Tenant, pk=pk)
    form = AdministratorCreateForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        try:
            membership = svc.create_tenant_admin(
                tenant.pk,
                form.cleaned_data,
                request.user,
            )
        except ValueError as exc:
            form.add_error("username", str(exc))
        else:
            messages.success(
                request,
                f"Administrator account '{membership.user.username}' "
                f"created for {tenant.name}.",
            )
            return redirect("platform:tenant_detail", pk=tenant.pk)

    return render(request, "platform/administrator_form.html", {
        "tenant": tenant,
        "form": form,
    })


from .forms_platform import PaymentRecordForm  # noqa: E402


@platform_view
def payment_record(request, pk):
    tenant = get_object_or_404(Tenant, pk=pk)
    form = PaymentRecordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            svc.record_subscription_payment(tenant, form.cleaned_data["amount"],
                                            form.cleaned_data["reference"], request.user)
        except svc.TransitionError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Payment recorded and subscription extended.")
            tenant.refresh_from_db()
            return redirect("platform:tenant_detail", pk=tenant.pk)
    return _form_page(request, form, f"Record payment for {tenant.name}", "Record payment", "platform:tenant_list",
                      "Use for M-Pesa or bank payments received outside the system. The amount must cover the plan price.")
