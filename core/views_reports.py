from datetime import timedelta

from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.shortcuts import render
from django.utils import timezone

from .forms_reports import DailyReportFilterForm, PeriodReportFilterForm
from .models import Customer, Payment
from .permissions import tenant_member_required


def _tenant_payments(tenant):
    return (
        Payment.objects.filter(
            tenant=tenant,
            customer__tenant=tenant,
        )
        .filter(Q(package__isnull=True) | Q(package__tenant=tenant))
        .select_related("customer", "package")
    )


def _report_totals(payments):
    totals = payments.aggregate(payment_count=Count("pk"), revenue=Sum("amount"))
    return {
        "payment_count": totals["payment_count"],
        "revenue": totals["revenue"] or 0,
    }


@tenant_member_required()
def daily_report(request):
    today = timezone.localdate()
    form = DailyReportFilterForm(
        request.GET or None,
        initial={"report_date": today},
    )
    if not form.is_bound:
        report_date = today
    elif form.is_valid():
        report_date = form.cleaned_data.get("report_date") or today
    else:
        report_date = None

    payments = _tenant_payments(request.tenant).filter(
        status="completed",
        completed_at__date=report_date,
    ) if report_date else _tenant_payments(request.tenant).none()
    summary = _report_totals(payments)
    page_obj = Paginator(payments.order_by("-completed_at", "-pk"), 25).get_page(
        request.GET.get("page")
    )

    return render(request, "tenant_app/reports/daily.html", {
        "tenant": request.tenant,
        "page_heading": "Daily payment report",
        "page_subtitle": "Completed subscriber payments for a selected date",
        "form": form,
        "report_date": report_date,
        "page_obj": page_obj,
        **summary,
    })


@tenant_member_required()
def period_report(request):
    today = timezone.localdate()
    month_start = today.replace(day=1)
    form = PeriodReportFilterForm(
        request.GET or None,
        initial={"from_date": month_start, "to_date": today},
    )
    if not form.is_bound:
        from_date, to_date = month_start, today
    elif form.is_valid():
        from_date = form.cleaned_data.get("from_date") or month_start
        to_date = form.cleaned_data.get("to_date") or today
    else:
        from_date, to_date = None, None

    payments = _tenant_payments(request.tenant).filter(
        status="completed",
        completed_at__date__gte=from_date,
        completed_at__date__lte=to_date,
    ) if from_date and to_date else _tenant_payments(request.tenant).none()
    summary = _report_totals(payments)
    page_obj = Paginator(payments.order_by("-completed_at", "-pk"), 25).get_page(
        request.GET.get("page")
    )

    return render(request, "tenant_app/reports/period.html", {
        "tenant": request.tenant,
        "page_heading": "Payment period report",
        "page_subtitle": "Completed subscriber payments for a selected date range",
        "form": form,
        "from_date": from_date,
        "to_date": to_date,
        "page_obj": page_obj,
        **summary,
    })


@tenant_member_required()
def activation_history(request):
    payments = _tenant_payments(request.tenant).filter(
        status="completed",
    ).order_by("-completed_at", "-pk")
    page_obj = Paginator(payments, 25).get_page(request.GET.get("page"))
    return render(request, "tenant_app/reports/activation_history.html", {
        "tenant": request.tenant,
        "page_heading": "Activation history",
        "page_subtitle": "Completed payment records for package activation and renewal",
        "page_obj": page_obj,
        "activation_count": payments.count(),
    })


@tenant_member_required()
def overdue_customers(request):
    now = timezone.now()
    customers = Customer.objects.filter(
        tenant=request.tenant,
        is_active=True,
        expiry_date__gte=now,
        expiry_date__lte=now + timedelta(days=5),
    ).select_related("package").order_by("expiry_date", "pk")

    search = request.GET.get("q", "").strip()
    if search:
        customers = customers.filter(
            Q(name__icontains=search)
            | Q(username__icontains=search)
            | Q(phone__icontains=search)
            | Q(account_number__icontains=search)
        )

    page_obj = Paginator(customers, 25).get_page(request.GET.get("page"))
    return render(request, "tenant_app/reports/overdue.html", {
        "tenant": request.tenant,
        "page_heading": "Expiring subscribers",
        "page_subtitle": "Active accounts due to expire in the next 5 days",
        "page_obj": page_obj,
        "search": search,
        "total_customers": customers.count(),
    })
