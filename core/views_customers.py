from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .forms_customers import CustomerCreateForm
from .models import Customer
from .permissions import tenant_member_required


@tenant_member_required()
def customer_list(request):
    customers = Customer.objects.filter(
        tenant=request.tenant
    ).select_related("package")

    search = request.GET.get("q", "").strip()
    service_type = request.GET.get("service_type", "").strip()
    status = request.GET.get("status", "").strip()

    if search:
        customers = customers.filter(
            Q(name__icontains=search)
            | Q(phone__icontains=search)
            | Q(username__icontains=search)
            | Q(account_number__icontains=search)
            | Q(pppoe_username__icontains=search)
        )

    if service_type in ("hotspot", "pppoe"):
        customers = customers.filter(service_type=service_type)

    if status == "active":
        customers = customers.filter(is_active=True)
    elif status == "inactive":
        customers = customers.filter(is_active=False)

    paginator = Paginator(customers, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(request, "tenant_app/customers/list.html", {
        "tenant": request.tenant,
        "customers": page_obj,
        "page_obj": page_obj,
        "search": search,
        "selected_service": service_type,
        "selected_status": status,
        "total_customers": customers.count(),
    })


@tenant_member_required()
@require_http_methods(["GET", "POST"])
def customer_create(request):
    form = CustomerCreateForm(
        request.POST or None,
        tenant=request.tenant,
    )

    if request.method == "POST" and form.is_valid():
        customer = form.save()
        messages.success(
            request,
            f"Subscriber {customer.username} was registered successfully. "
            "The account is inactive until you activate it.",
        )
        return redirect("site:customer_list")

    return render(request, "tenant_app/customers/create.html", {
        "tenant": request.tenant,
        "form": form,
    })


from django.shortcuts import get_object_or_404
from .forms_customers import CustomerUpdateForm


@tenant_member_required()
def customer_detail(request, customer_id):
    customer = get_object_or_404(
        Customer.objects.filter(
            tenant=request.tenant,
        ).select_related("package"),
        pk=customer_id,
    )

    return render(
        request,
        "tenant_app/customers/detail.html",
        {
            "tenant": request.tenant,
            "customer": customer,
        },
    )


@tenant_member_required("owner", "admin")
@require_http_methods(["GET", "POST"])
def customer_edit(request, customer_id):
    customer = get_object_or_404(
        Customer.objects.filter(tenant=request.tenant),
        pk=customer_id,
    )

    form = CustomerUpdateForm(
        request.POST or None,
        instance=customer,
        tenant=request.tenant,
    )

    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(
            request,
            f"Subscriber {customer.username} was updated successfully.",
        )
        return redirect(
            "site:customer_detail",
            customer_id=customer.pk,
        )

    return render(
        request,
        "tenant_app/customers/edit.html",
        {
            "tenant": request.tenant,
            "customer": customer,
            "form": form,
        },
    )
