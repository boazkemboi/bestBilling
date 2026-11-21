from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .audit_services import record_audit_event
from .forms_tenant_settings import TenantSettingsForm
from .permissions import tenant_member_required


@tenant_member_required("owner", "admin")
@require_http_methods(["GET", "POST"])
def tenant_settings(request):
    form = TenantSettingsForm(
        request.POST or None,
        instance=request.tenant,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        record_audit_event(
            tenant=request.tenant,
            actor=request.user,
            action="settings.profile.updated",
            object_type="Tenant",
            object_id=request.tenant.pk,
            summary="ISP business profile and regional preferences were updated.",
        )
        messages.success(request, "ISP settings were updated.")
        return redirect("site:tenant_settings")

    return render(request, "tenant_app/tenant_settings.html", {
        "tenant": request.tenant,
        "page_heading": "General settings",
        "page_subtitle": "Manage your ISP business profile and regional preferences",
        "form": form,
    })
