import logging

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Customer, Payment
from .permissions import tenant_member_required
from .services import sync_customer_to_router
from .tenancy import scoped

logger = logging.getLogger(__name__)
VIEW_ROLES = ("owner", "admin", "support")
ACT_ROLES = ("owner", "admin")


@tenant_member_required(*VIEW_ROLES)
def sync_monitor(request):
    payments = scoped(request, Payment.objects.filter(status="completed"))
    customers = scoped(request, Customer.objects.all())
    counts = {s: payments.filter(router_sync_status=s).count()
              for s in ("succeeded", "pending", "failed", "not_required")}
    problems = (payments.filter(router_sync_status__in=["pending", "failed"])
                .select_related("customer", "package", "mikrotik_router")
                .order_by("-completed_at")[:100])
    return render(request, "tenant_app/sync/monitor.html", {
        "tenant": request.tenant,
        "counts": counts,
        "problems": problems,
        "overdue": customers.filter(is_active=True, expiry_date__lt=timezone.now()).count(),
        "no_router": customers.filter(is_active=True, mikrotik_router__isnull=True).count(),
        "can_retry": request.membership.role in ACT_ROLES,
    })


@require_POST
@tenant_member_required(*ACT_ROLES)
def sync_retry(request, pk):
    payment = get_object_or_404(
        scoped(request, Payment.objects.select_related("customer", "package")),
        pk=pk, status="completed")
    customer = payment.customer
    if customer.tenant_id != request.tenant.pk:
        raise Http404_for_mismatch()
    now = timezone.now()
    if (not customer.is_active or not customer.expiry_date
            or customer.expiry_date <= now or not customer.package):
        messages.error(request, "Not retried: the subscriber is inactive, expired or has no package.")
        return redirect("sync:monitor")
    try:
        ok = bool(sync_customer_to_router(customer))
    except Exception:
        logger.exception("Retry sync failed for payment %s", payment.pk)
        ok = False
    Payment.objects.filter(pk=payment.pk, status="completed").update(
        router_sync_status="succeeded" if ok else "failed")
    if ok:
        messages.success(request, "Router synchronised.")
    else:
        messages.error(request, "Router synchronisation failed. Check the router and try again.")
    return redirect("sync:monitor")


def Http404_for_mismatch():
    from django.http import Http404
    return Http404()
