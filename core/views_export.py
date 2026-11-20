import csv
from datetime import datetime

from django.http import HttpResponse
from django.utils import timezone

from .models import Customer, Payment
from .permissions import tenant_member_required
from .tenancy import scoped

DANGEROUS = ("=", "+", "-", "@", "\t", "\r")


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    text = value.isoformat() if hasattr(value, "isoformat") else str(value)
    return "'" + text if text[:1] in DANGEROUS else text  # neutralise spreadsheet formulas


def _response(request, name, header, rows):
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{request.tenant.slug}-{name}-{timezone.localdate():%Y%m%d}.csv"'
    resp["Cache-Control"] = "no-store"
    writer = csv.writer(resp)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_cell(c) for c in row])
    return resp


def _date(value):
    try:
        return datetime.strptime(value or "", "%Y-%m-%d").date()
    except ValueError:
        return None


@tenant_member_required("owner", "admin", "support")
def customers_csv(request):
    qs = scoped(request, Customer.objects.select_related("package")).order_by("id")
    rows = ((c.account_number, c.username, c.pppoe_username, c.name, c.phone, c.service_type,
             c.package.name if c.package else "", c.is_active, c.expiry_date, c.created_at)
            for c in qs.iterator())
    return _response(request, "customers",
                     ["account_number", "username", "pppoe_username", "name", "phone", "service",
                      "package", "active", "expiry_date", "created_at"], rows)


@tenant_member_required("owner", "admin", "finance")
def payments_csv(request):
    qs = scoped(request, Payment.objects.select_related("customer", "package")).order_by("-created_at")
    start, end = _date(request.GET.get("from")), _date(request.GET.get("to"))
    if start:
        qs = qs.filter(created_at__date__gte=start)
    if end:
        qs = qs.filter(created_at__date__lte=end)
    rows = ((p.pk, p.created_at, p.completed_at, p.customer.account_number or p.customer.username,
             p.customer.phone, p.package.name if p.package else "", p.amount, p.status,
             p.mpesa_code, p.router_sync_status) for p in qs.iterator())
    return _response(request, "payments",
                     ["payment_id", "created_at", "completed_at", "subscriber", "phone", "package",
                      "amount", "status", "mpesa_code", "router_sync"], rows)
