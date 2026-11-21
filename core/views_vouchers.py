import json

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .audit_services import record_audit_event
from .forms_vouchers import VoucherBatchForm, VoucherRefillForm
from .models import TenantVoucher
from .permissions import tenant_member_required
from .services import sync_customer_to_router
from .voucher_services import (
    VoucherError,
    issue_voucher_batch,
    redeem_voucher,
)


MANAGEMENT_ROLES = ("owner", "admin", "finance")


@tenant_member_required(*MANAGEMENT_ROLES)
@require_http_methods(["GET", "POST"])
def voucher_list(request):
    form = VoucherBatchForm(request.POST or None, tenant=request.tenant)
    issued_codes = []
    expires_at = None

    if request.method == "POST" and form.is_valid():
        try:
            batch_id, issued_codes, expires_at = issue_voucher_batch(
                tenant=request.tenant,
                package=form.cleaned_data["package"],
                router=form.cleaned_data["router"],
                batch_name=form.cleaned_data["batch_name"],
                quantity=form.cleaned_data["quantity"],
                expiry_days=form.cleaned_data["expiry_days"],
                created_by=request.user,
            )
        except VoucherError as exc:
            form.add_error(None, exc.message)
        else:
            record_audit_event(
                tenant=request.tenant,
                actor=request.user,
                action="voucher.batch.issued",
                object_type="Voucher batch",
                object_id=batch_id,
                summary=f"{len(issued_codes)} hotspot voucher(s) were issued.",
            )
            messages.success(
                request,
                f"{len(issued_codes)} voucher codes generated. Copy or download them now; full codes are not stored.",
            )

    vouchers = TenantVoucher.objects.filter(
        tenant=request.tenant,
    ).select_related(
        "package",
        "router",
        "customer",
    )
    status_filter = request.GET.get("status", "").strip()
    search = request.GET.get("q", "").strip()
    if status_filter in ("unused", "redeemed", "expired", "revoked"):
        if status_filter == "expired":
            vouchers = vouchers.filter(
                Q(status="expired")
                | Q(status="unused", expires_at__lte=timezone.now())
            )
        else:
            vouchers = vouchers.filter(status=status_filter)
    if search:
        vouchers = vouchers.filter(
            Q(batch_name__icontains=search)
            | Q(code_suffix__icontains=search)
        )

    page_obj = Paginator(vouchers.order_by("-created_at"), 50).get_page(
        request.GET.get("page")
    )
    response = render(request, "tenant_app/vouchers/list.html", {
        "tenant": request.tenant,
        "page_heading": "Voucher inventory",
        "page_subtitle": "Issue tenant-scoped hotspot vouchers and track their use",
        "form": form,
        "page_obj": page_obj,
        "status_filter": status_filter,
        "search": search,
        "issued_codes": issued_codes,
        "expires_at": expires_at,
    })
    if issued_codes:
        response["Cache-Control"] = "no-store"
    return response


@tenant_member_required(*MANAGEMENT_ROLES)
@require_http_methods(["GET", "POST"])
def voucher_refill(request):
    form = VoucherRefillForm(request.POST or None, tenant=request.tenant)
    if request.method == "POST" and form.is_valid():
        try:
            customer, synced, _ = redeem_voucher(
                form.cleaned_data["voucher_code"],
                request.tenant,
                customer=form.cleaned_data["customer"],
                allow_replay=False,
            )
        except VoucherError as exc:
            form.add_error("voucher_code", exc.message)
        else:
            record_audit_event(
                tenant=request.tenant,
                actor=request.user,
                action="voucher.redeemed",
                object_type="Voucher",
                object_id=form.cleaned_data["voucher_code"][-4:],
                summary=f"A voucher was applied to subscriber '{customer.username}'; router synchronization {'succeeded' if synced else 'failed'}.",
            )
            if synced:
                messages.success(
                    request,
                    f"Voucher applied to {customer.username}; the hotspot service was synchronized.",
                )
            else:
                messages.warning(
                    request,
                    f"Voucher applied to {customer.username}, but router synchronization failed. Retry it from the voucher inventory.",
                )
            return redirect("site:voucher_refill")

    return render(request, "tenant_app/vouchers/refill.html", {
        "tenant": request.tenant,
        "page_heading": "Voucher refill",
        "page_subtitle": "Apply an unused voucher to a tenant hotspot subscriber",
        "form": form,
    })


@tenant_member_required("owner", "admin")
@require_POST
def voucher_retry_sync(request, voucher_id):
    voucher = get_object_or_404(
        TenantVoucher.objects.select_related("customer").filter(
            tenant=request.tenant,
            status="redeemed",
        ),
        pk=voucher_id,
    )
    if voucher.customer_id is None:
        messages.error(request, "This voucher has no subscriber to synchronize.")
        return redirect("site:voucher_list")

    synced = bool(sync_customer_to_router(voucher.customer))
    voucher.router_sync_status = "succeeded" if synced else "failed"
    voucher.save(update_fields=["router_sync_status"])
    record_audit_event(
        tenant=request.tenant,
        actor=request.user,
        action="voucher.router_sync.retried",
        object_type="Voucher",
        object_id=voucher.pk,
        summary=f"Router synchronization was retried for subscriber '{voucher.customer.username}'; result: {'success' if synced else 'failure'}.",
    )
    if synced:
        messages.success(request, "Subscriber synchronized to the router.")
    else:
        messages.error(request, "Router synchronization failed; check the router connection and retry.")
    return redirect("site:voucher_list")


def _cors_response(response):
    response["Access-Control-Allow-Origin"] = "*"
    response["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    response["Access-Control-Allow-Headers"] = "Content-Type"
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
@require_http_methods(["POST", "OPTIONS"])
def redeem_voucher_api(request):
    if request.method == "OPTIONS":
        return _cors_response(HttpResponse(status=204))

    tenant = getattr(request, "tenant", None)
    if tenant is None or tenant.status != "active":
        return _cors_response(JsonResponse(
            {"status": "error", "message": "ISP site unavailable"},
            status=404,
        ))
    if len(request.body) > 2048:
        return _cors_response(JsonResponse(
            {"status": "error", "message": "Request is too large"},
            status=413,
        ))
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _cors_response(JsonResponse(
            {"status": "error", "message": "Invalid JSON"},
            status=400,
        ))
    if not isinstance(data, dict):
        return _cors_response(JsonResponse(
            {"status": "error", "message": "Invalid request"},
            status=400,
        ))

    try:
        customer, synced, replay = redeem_voucher(
            data.get("voucher_code"),
            tenant,
        )
    except VoucherError as exc:
        return _cors_response(JsonResponse(
            {"status": "error", "message": exc.message},
            status=exc.status_code,
        ))

    if not synced:
        return _cors_response(JsonResponse(
            {
                "status": "error",
                "message": "Voucher is reserved for this subscriber, but router synchronization failed. Retry the same code or contact the ISP.",
                "retryable": True,
            },
            status=502,
        ))

    return _cors_response(JsonResponse({
        "status": "success",
        "message": "Voucher redeemed." if not replay else "Existing voucher service restored.",
        "username": customer.username,
        "password": customer.password,
        "expires_at": customer.expiry_date.isoformat() if customer.expiry_date else None,
    }))


@tenant_member_required(*MANAGEMENT_ROLES)
@require_GET
def voucher_detail(request, voucher_id):
    voucher = get_object_or_404(
        TenantVoucher.objects.filter(tenant=request.tenant).select_related(
            "package",
            "router",
            "customer",
        ),
        pk=voucher_id,
    )
    return render(request, "tenant_app/vouchers/detail.html", {
        "tenant": request.tenant,
        "voucher": voucher,
    })
