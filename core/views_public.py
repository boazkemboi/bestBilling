from django.contrib import messages
from django.db import IntegrityError
from django.http import Http404
from django.shortcuts import redirect, render

from .models import Package
from . import platform_services as platform_svc
from .forms_platform import ISPRegistrationForm
from .tenancy import scoped
from tenants.models import SaaSPlan


def _active_packages(request):
    qs = scoped(request, Package.objects.filter(is_active=True)).order_by("price")
    return (
        list(qs.filter(service_type="hotspot")),
        list(qs.filter(service_type="pppoe")),
    )


def home(request):
    if getattr(request, "host_kind", "root") == "unknown":
        raise Http404("Tenant not found")
    return render(request, "public/home.html", {
        "platform_plans": SaaSPlan.objects.filter(is_active=True).order_by("price", "pk"),
    })


def packages(request):
    hotspot, pppoe = _active_packages(request)
    return render(request, "public/packages.html", {
        "hotspot_packages": hotspot,
        "pppoe_packages": pppoe,
    })


def services(request):
    return render(request, "public/services.html")


def about(request):
    return render(request, "public/about.html")


def contact(request):
    return render(request, "public/contact.html")


def register_isp(request):
    if getattr(request, "host_kind", "root") != "root":
        raise Http404
    form = ISPRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            tenant = platform_svc.register_tenant(form.cleaned_data)
        except IntegrityError:
            form.add_error(None, "That ISP name or subdomain is no longer available. Please choose another.")
        else:
            request.session["registration_subdomain"] = tenant.domains.get(is_primary=True).domain
            messages.success(request, "Registration received. Wait for BestAllies admin approval before signing in.")
            return redirect("site:registration_submitted")
    return render(request, "public/register_tenant.html", {"form": form})


def registration_submitted(request):
    return render(request, "public/registration_complete.html", {
        "subdomain": request.session.get("registration_subdomain", ""),
    })


# Tenant-aware template selection (module-level name is resolved at call time)
from .tenant_render import render  # noqa: E402,F811
