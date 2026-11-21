from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .audit_services import record_audit_event
from .forms_customers import (
    CustomerActivationForm,
    CustomerCreateForm,
    CustomerUpdateForm,
)
from .models import Customer, Package, Payment, TenantCustomerField
from .permissions import tenant_member_required
from .services import activate_customer, sync_customer_to_router
from .notification_services import send_tenant_notification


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
        record_audit_event(
            tenant=request.tenant,
            actor=request.user,
            action="customer.created",
            object_type="Customer",
            object_id=customer.pk,
            summary=f"Subscriber account '{customer.username}' was created.",
        )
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


@tenant_member_required()
def customer_detail(request, customer_id):
    customer = get_object_or_404(
        Customer.objects.filter(
            tenant=request.tenant,
        ).select_related("package"),
        pk=customer_id,
    )

    custom_field_values = [
        {
            "label": definition.label,
            "value": customer.custom_fields.get(definition.slug),
            "field_type": definition.field_type,
        }
        for definition in TenantCustomerField.objects.filter(
            tenant=request.tenant,
        ).order_by("position", "label")
        if definition.slug in customer.custom_fields
    ]

    return render(
        request,
        "tenant_app/customers/detail.html",
        {
            "tenant": request.tenant,
            "customer": customer,
            "custom_field_values": custom_field_values,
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
        record_audit_event(
            tenant=request.tenant,
            actor=request.user,
            action="customer.updated",
            object_type="Customer",
            object_id=customer.pk,
            summary=f"Subscriber account '{customer.username}' was updated.",
        )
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

@tenant_member_required("owner", "admin", "finance")
@require_http_methods(["GET", "POST"])
def customer_activate(request, customer_id):
    customer = get_object_or_404(
        Customer.objects.filter(tenant=request.tenant),
        pk=customer_id,
    )

    form = CustomerActivationForm(
        request.POST or None,
        tenant=request.tenant,
        customer=customer,
    )

    if request.method == "POST" and form.is_valid():
        payment = None

        try:
            with transaction.atomic():
                customer = Customer.objects.select_for_update().get(
                    pk=customer.pk,
                    tenant=request.tenant,
                )

                # Revalidate the selected package against the locked customer.
                package = Package.objects.get(
                    pk=form.cleaned_data["package"].pk,
                    tenant=request.tenant,
                    is_active=True,
                    service_type=customer.service_type,
                )

                payment = Payment.objects.create(
                    tenant=request.tenant,
                    customer=customer,
                    package=package,
                    amount=package.price,
                    payment_method=form.cleaned_data["payment_method"],
                    payment_reference=form.cleaned_data["payment_reference"].strip(),
                    status="completed",
                    completed_at=timezone.now(),
                    router_sync_status="pending",
                )

                activate_customer(customer, package)

        except Package.DoesNotExist:
            form.add_error(
                "package",
                "That package is no longer available for this subscriber.",
            )

        except Exception:
            # The atomic transaction rolls back both payment and activation.
            messages.error(
                request,
                "Activation could not be completed. No payment was recorded.",
            )

        else:
            # Router provisioning happens after the database transaction.
            try:
                synced = bool(sync_customer_to_router(customer))
            except Exception:
                synced = False

            payment.router_sync_status = (
                "succeeded" if synced else "failed"
            )
            payment.save(update_fields=["router_sync_status"])
            record_audit_event(
                tenant=request.tenant,
                actor=request.user,
                action="customer.activated",
                object_type="Customer",
                object_id=customer.pk,
                summary=f"Subscriber '{customer.username}' was activated; router synchronization {'succeeded' if synced else 'failed'}.",
            )
            record_audit_event(
                tenant=request.tenant,
                actor=request.user,
                action="payment.recorded",
                object_type="Payment",
                object_id=payment.pk,
                summary=f"Payment for subscriber '{customer.username}' was recorded.",
            )
            send_tenant_notification(
                tenant=request.tenant,
                event_type="payment",
                dedupe_key=f"payment:{payment.pk}:completed",
                subject="ISP subscription payment recorded",
                body=(
                    f"Payment {payment.pk} for subscriber {customer.username} "
                    f"was recorded. Router synchronization "
                    f"{'succeeded' if synced else 'failed'}."
                ),
            )

            if synced:
                messages.success(
                    request,
                    f"{customer.username} was activated successfully. "
                    "Router synchronization succeeded.",
                )
            else:
                messages.warning(
                    request,
                    f"{customer.username} was activated and payment recorded, "
                    "but router synchronization failed. The retry process "
                    "can attempt synchronization again.",
                )

            return redirect(
                "site:customer_detail",
                customer_id=customer.pk,
            )

    return render(
        request,
        "tenant_app/customers/activate.html",
        {
            "tenant": request.tenant,
            "customer": customer,
            "form": form,
        },
    )
