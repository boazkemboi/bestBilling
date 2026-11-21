from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, render

from .models import Payment
from .permissions import tenant_member_required


def _tenant_payments(tenant):
    return (
        Payment.objects
        .filter(
            tenant=tenant,
            customer__tenant=tenant,
        )
        .filter(
            Q(package__isnull=True) | Q(package__tenant=tenant)
        )
        .select_related("customer", "package")
        .order_by("-created_at", "-pk")
    )


@tenant_member_required()
def payment_list(request):
    payments = _tenant_payments(request.tenant)

    search = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").strip()
    service_type = request.GET.get("service_type", "").strip()
    router_sync_status = request.GET.get("router_sync_status", "").strip()

    if search:
        payments = payments.filter(
            Q(customer__name__icontains=search)
            | Q(customer__phone__icontains=search)
            | Q(customer__username__icontains=search)
            | Q(customer__account_number__icontains=search)
            | Q(customer__pppoe_username__icontains=search)
            | Q(mpesa_code__icontains=search)
            | Q(payment_reference__icontains=search)
            | Q(checkout_request_id__icontains=search)
            | Q(package__name__icontains=search)
        )

    if status in ("pending", "completed", "failed"):
        payments = payments.filter(status=status)

    payment_method = request.GET.get("method", "").strip()
    if payment_method in ("mpesa", "cash", "bank", "other"):
        payments = payments.filter(payment_method=payment_method)

    if service_type in ("hotspot", "pppoe"):
        payments = payments.filter(customer__service_type=service_type)

    if router_sync_status in ("not_required", "pending", "succeeded", "failed"):
        payments = payments.filter(router_sync_status=router_sync_status)

    total_payments = payments.count()
    paginator = Paginator(payments, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(request, "tenant_app/payments/list.html", {
        "tenant": request.tenant,
        "page_heading": "Payments",
        "page_subtitle": "Subscriber payment history and router synchronization status",
        "payments": page_obj,
        "page_obj": page_obj,
        "search": search,
        "selected_status": status,
        "selected_method": payment_method,
        "selected_service": service_type,
        "selected_router_sync": router_sync_status,
        "total_payments": total_payments,
    })


@tenant_member_required()
def payment_detail(request, payment_id):
    payment = get_object_or_404(
        _tenant_payments(request.tenant),
        pk=payment_id,
    )

    return render(request, "tenant_app/payments/detail.html", {
        "tenant": request.tenant,
        "page_heading": f"Payment #{payment.pk}",
        "page_subtitle": "Read-only transaction details",
        "payment": payment,
    })
