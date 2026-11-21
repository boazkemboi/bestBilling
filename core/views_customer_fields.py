from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from .audit_services import record_audit_event
from .forms_customer_fields import TenantCustomerFieldForm
from .models import TenantCustomerField
from .permissions import tenant_member_required


@tenant_member_required("owner", "admin")
@require_http_methods(["GET", "POST"])
def customer_fields(request):
    form = TenantCustomerFieldForm(
        request.POST or None,
        tenant=request.tenant,
    )
    if request.method == "POST" and form.is_valid():
        field = form.save()
        record_audit_event(
            tenant=request.tenant,
            actor=request.user,
            action="customer_field.created",
            object_type="Customer field",
            object_id=field.pk,
            summary=f"Custom customer field '{field.label}' was created.",
        )
        messages.success(request, f"Custom field “{field.label}” was added.")
        return redirect("site:customer_fields")

    fields = TenantCustomerField.objects.filter(
        tenant=request.tenant,
    ).order_by("position", "label")
    return render(request, "tenant_app/customer_fields/list.html", {
        "tenant": request.tenant,
        "page_heading": "Custom customer fields",
        "page_subtitle": "Add tenant-specific fields to customer registration and editing",
        "form": form,
        "custom_fields": fields,
    })


@tenant_member_required("owner", "admin")
@require_POST
def customer_field_toggle(request, field_id):
    field = get_object_or_404(
        TenantCustomerField.objects.filter(tenant=request.tenant),
        pk=field_id,
    )
    field.is_active = not field.is_active
    field.save(update_fields=["is_active"])
    record_audit_event(
        tenant=request.tenant,
        actor=request.user,
        action="customer_field.toggled",
        object_type="Customer field",
        object_id=field.pk,
        summary=f"Custom customer field '{field.label}' was {'activated' if field.is_active else 'deactivated'}.",
    )
    messages.success(
        request,
        f"Custom field “{field.label}” is now "
        f"{'active' if field.is_active else 'inactive'}.",
    )
    return redirect("site:customer_fields")
