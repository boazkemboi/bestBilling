from django.shortcuts import render

from .models import Package
from .tenancy import scoped


def _active_packages(request):
    qs = scoped(request, Package.objects.filter(is_active=True)).order_by("price")
    return (
        list(qs.filter(service_type="hotspot")),
        list(qs.filter(service_type="pppoe")),
    )


def home(request):
    hotspot, pppoe = _active_packages(request)
    return render(request, "public/home.html", {
        "hotspot_packages": hotspot[:3],
        "pppoe_packages": pppoe[:3],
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


# Tenant-aware template selection (module-level name is resolved at call time)
from .tenant_render import render  # noqa: E402,F811
