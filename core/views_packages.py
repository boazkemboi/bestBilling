from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from .audit_services import record_audit_event
from .forms_packages import PackageForm
from .models import Package
from .permissions import tenant_member_required


@tenant_member_required()
def package_list(request):
    packages = Package.objects.filter(
        tenant=request.tenant
    ).order_by("service_type", "name")

    search = request.GET.get("q", "").strip()
    service_type = request.GET.get("service_type", "").strip()
    status = request.GET.get("status", "").strip()

    if search:
        packages = packages.filter(
            Q(name__icontains=search)
            | Q(code__icontains=search)
            | Q(speed__icontains=search)
            | Q(mikrotik_profile__icontains=search)
        )

    if service_type in ("hotspot", "pppoe"):
        packages = packages.filter(service_type=service_type)

    if status == "active":
        packages = packages.filter(is_active=True)
    elif status == "inactive":
        packages = packages.filter(is_active=False)

    total_packages = packages.count()
    page_obj = Paginator(packages, 25).get_page(
        request.GET.get("page")
    )

    return render(
        request,
        "tenant_app/packages/list.html",
        {
            "tenant": request.tenant,
            "packages": page_obj,
            "page_obj": page_obj,
            "search": search,
            "selected_service": service_type,
            "selected_status": status,
            "total_packages": total_packages,
        },
    )


@tenant_member_required("owner", "admin")
@require_http_methods(["GET", "POST"])
def package_create(request):
    form = PackageForm(
        request.POST or None,
        tenant=request.tenant,
    )

    if request.method == "POST" and form.is_valid():
        package = form.save()
        record_audit_event(
            tenant=request.tenant,
            actor=request.user,
            action="package.created",
            object_type="Package",
            object_id=package.pk,
            summary=f"Package '{package.name}' was created.",
        )
        messages.success(
            request,
            f"Package '{package.name}' was created successfully.",
        )
        return redirect("site:package_list")

    return render(
        request,
        "tenant_app/packages/create.html",
        {
            "tenant": request.tenant,
            "form": form,
        },
    )


@tenant_member_required("owner", "admin")
@require_http_methods(["GET", "POST"])
def package_edit(request, package_id):
    package = get_object_or_404(
        Package.objects.filter(tenant=request.tenant),
        pk=package_id,
    )

    form = PackageForm(
        request.POST or None,
        instance=package,
        tenant=request.tenant,
    )

    if request.method == "POST" and form.is_valid():
        form.save()
        record_audit_event(
            tenant=request.tenant,
            actor=request.user,
            action="package.updated",
            object_type="Package",
            object_id=package.pk,
            summary=f"Package '{package.name}' was updated.",
        )
        messages.success(
            request,
            f"Package '{package.name}' was updated successfully.",
        )
        return redirect("site:package_list")

    return render(
        request,
        "tenant_app/packages/edit.html",
        {
            "tenant": request.tenant,
            "package": package,
            "form": form,
        },
    )


@tenant_member_required("owner", "admin")
@require_POST
def package_toggle_status(request, package_id):
    package = get_object_or_404(
        Package.objects.filter(tenant=request.tenant),
        pk=package_id,
    )

    package.is_active = not package.is_active
    package.save(update_fields=["is_active"])
    record_audit_event(
        tenant=request.tenant,
        actor=request.user,
        action="package.activated" if package.is_active else "package.deactivated",
        object_type="Package",
        object_id=package.pk,
        summary=f"Package '{package.name}' was {'activated' if package.is_active else 'deactivated'}.",
    )

    if package.is_active:
        messages.success(
            request,
            f"Package '{package.name}' is now active and available for new purchases.",
        )
    else:
        messages.success(
            request,
            f"Package '{package.name}' has been deactivated. Existing subscriber records are unchanged.",
        )

    return redirect("site:package_list")
