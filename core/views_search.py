from django.db.models import Q
from django.shortcuts import render

from .models import Customer, Package, Payment
from .permissions import tenant_member_required


@tenant_member_required()
def app_search(request):
    query = request.GET.get("q", "").strip()[:100]
    customers = Customer.objects.none()
    packages = Package.objects.none()
    payments = Payment.objects.none()

    if query:
        customers = Customer.objects.filter(tenant=request.tenant).filter(
            Q(name__icontains=query)
            | Q(phone__icontains=query)
            | Q(username__icontains=query)
            | Q(account_number__icontains=query)
            | Q(pppoe_username__icontains=query)
        ).order_by("name", "username")[:10]

        packages = Package.objects.filter(tenant=request.tenant).filter(
            Q(name__icontains=query)
            | Q(code__icontains=query)
            | Q(speed__icontains=query)
            | Q(mikrotik_profile__icontains=query)
        ).order_by("name")[:10]

        payments = (
            Payment.objects.filter(
                tenant=request.tenant,
                customer__tenant=request.tenant,
            )
            .filter(Q(package__isnull=True) | Q(package__tenant=request.tenant))
            .filter(
                Q(customer__name__icontains=query)
                | Q(customer__phone__icontains=query)
                | Q(customer__username__icontains=query)
                | Q(customer__account_number__icontains=query)
                | Q(customer__pppoe_username__icontains=query)
                | Q(mpesa_code__icontains=query)
                | Q(payment_reference__icontains=query)
                | Q(checkout_request_id__icontains=query)
                | Q(package__name__icontains=query)
            )
            .select_related("customer", "package")
            .order_by("-created_at", "-pk")[:10]
        )

    return render(request, "tenant_app/search.html", {
        "page_heading": "Search",
        "page_subtitle": "Search customers, packages, and payments",
        "search_query": query,
        "customers": customers,
        "packages": packages,
        "payments": payments,
    })
