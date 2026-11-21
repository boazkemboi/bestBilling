from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from tenants.models import TenantDomain

from .audit_services import record_audit_event
from .forms_hotspot import HotspotPortalSettingsForm
from .models import HotspotPortalSettings, Package, Router
from .permissions import tenant_member_required


ADMIN_ROLES = ("owner", "admin")

HOTSPOT_THEMES = {
    "green": {"primary": "#16a34a", "dark": "#166534", "light": "#dcfce7"},
    "brown": {"primary": "#a16207", "dark": "#78350f", "light": "#fef3c7"},
    "orange": {"primary": "#f97316", "dark": "#9a3412", "light": "#ffedd5"},
    "red": {"primary": "#ef4444", "dark": "#991b1b", "light": "#fee2e2"},
    "blue": {"primary": "#3b82f6", "dark": "#1e40af", "light": "#dbeafe"},
    "black": {"primary": "#334155", "dark": "#0f172a", "light": "#e2e8f0"},
    "yellow": {"primary": "#eab308", "dark": "#854d0e", "light": "#fef9c3"},
    "pink": {"primary": "#ec4899", "dark": "#9d174d", "light": "#fce7f3"},
    "purple": {"primary": "#8b5cf6", "dark": "#5b21b6", "light": "#ede9fe"},
    "teal": {"primary": "#14b8a6", "dark": "#115e59", "light": "#ccfbf1"},
    "cyan": {"primary": "#06b6d4", "dark": "#155e75", "light": "#cffafe"},
    "lime": {"primary": "#84cc16", "dark": "#3f6212", "light": "#ecfccb"},
    "indigo": {"primary": "#6366f1", "dark": "#3730a3", "light": "#e0e7ff"},
    "gray": {"primary": "#6b7280", "dark": "#374151", "light": "#f3f4f6"},
    "white": {"primary": "#64748b", "dark": "#334155", "light": "#f8fafc"},
}

CARD_RADII = {
    "square": "8px",
    "rectangle": "12px",
    "circle": "999px",
    "oval": "30px",
}


def _format_duration(duration):
    remaining = max(int(duration.total_seconds()), 0)
    units = (
        (86400, "day"),
        (3600, "hour"),
        (60, "minute"),
        (1, "second"),
    )
    parts = []
    for seconds_per_unit, label in units:
        amount, remaining = divmod(remaining, seconds_per_unit)
        if amount:
            parts.append(f"{amount} {label}{'' if amount == 1 else 's'}")
    return ", ".join(parts) or "Limited validity"


def _portal_file_context(request, portal_settings):
    theme = HOTSPOT_THEMES.get(portal_settings.color_scheme)
    card_radius = CARD_RADII.get(portal_settings.card_shape)
    if theme is None or card_radius is None:
        raise Http404("Hotspot portal settings contain an unsupported display option.")

    packages = []
    if portal_settings.package_display_mode == "auto":
        packages = [
            {
                "name": package.name,
                "price": package.price,
                "duration_label": _format_duration(package.duration),
                "speed": package.speed,
            }
            for package in Package.objects.filter(
                tenant=request.tenant,
                service_type="hotspot",
                is_active=True,
            ).order_by("price", "name")
        ]

    verified_domain = TenantDomain.objects.filter(
        tenant=request.tenant,
        is_verified=True,
    ).order_by("-is_primary", "domain").first()
    return {
        "tenant": request.tenant,
        "portal_settings": portal_settings,
        "theme": theme,
        "card_radius": card_radius,
        "packages": packages,
        "voucher_api_url": (
            f"https://{verified_domain.domain}/api/redeem-voucher/"
            if verified_domain
            else ""
        ),
    }


@tenant_member_required(*ADMIN_ROLES)
@require_http_methods(["GET", "POST"])
def hotspot_settings(request):
    routers = Router.objects.filter(tenant=request.tenant).order_by("name")
    requested_router_id = (
        request.POST.get("router")
        if request.method == "POST"
        else request.GET.get("router")
    )

    if requested_router_id:
        selected_router = routers.filter(pk=requested_router_id).first()
        if selected_router is None and request.method == "GET":
            messages.error(request, "Select a router belonging to this ISP.")
    else:
        selected_router = routers.filter(is_default=True).first() or routers.first()

    portal_settings = None
    if selected_router is not None:
        portal_settings = HotspotPortalSettings.objects.filter(
            router__tenant=request.tenant,
            router=selected_router,
        ).first()

    if request.method == "POST":
        form = HotspotPortalSettingsForm(
            request.POST,
            instance=portal_settings,
            tenant=request.tenant,
        )
        if form.is_valid():
            saved_settings = form.save()
            record_audit_event(
                tenant=request.tenant,
                actor=request.user,
                action="hotspot.portal_settings.updated",
                object_type="Hotspot portal settings",
                object_id=saved_settings.pk,
                summary=f"Hotspot captive portal settings were updated for router '{selected_router.name}'.",
            )
            messages.success(request, "Hotspot login page settings saved for this router.")
            return redirect(
                f"{reverse('site:hotspot_settings')}?router={saved_settings.router_id}"
            )
    elif routers.exists():
        initial = {}
        if portal_settings is None:
            initial = {
                "router": selected_router,
                "portal_title": request.tenant.name,
            }
        form = HotspotPortalSettingsForm(
            instance=portal_settings,
            initial=initial,
            tenant=request.tenant,
        )
    else:
        form = None

    verified_domains = TenantDomain.objects.filter(
        tenant=request.tenant,
        is_verified=True,
    ).order_by("-is_primary", "domain")
    walled_garden_domain = (
        verified_domains.filter(is_primary=True).first()
        or verified_domains.first()
    )
    walled_garden_script = ""
    if walled_garden_domain:
        walled_garden_script = (
            "/ip hotspot walled-garden\n"
            f"add action=allow dst-host={walled_garden_domain.domain}"
        )

    return render(request, "tenant_app/hotspot_settings.html", {
        "tenant": request.tenant,
        "page_heading": "Hotspot settings",
        "page_subtitle": "Customize and export a MikroTik-compatible login page",
        "routers": routers,
        "selected_router": selected_router,
        "portal_settings": portal_settings,
        "form": form,
        "walled_garden_domain": walled_garden_domain,
        "walled_garden_script": walled_garden_script,
    })


def _settings_for_router(request, router_id):
    try:
        router_id = int(router_id)
    except (TypeError, ValueError):
        raise Http404("Select a router with saved hotspot settings.")

    return get_object_or_404(
        HotspotPortalSettings.objects.filter(router__tenant=request.tenant),
        router_id=router_id,
    )


@tenant_member_required(*ADMIN_ROLES)
@require_GET
def hotspot_login_preview(request):
    portal_settings = _settings_for_router(request, request.GET.get("router"))
    return render(
        request,
        "tenant_app/hotspot_login_download.html",
        _portal_file_context(request, portal_settings),
    )


@tenant_member_required(*ADMIN_ROLES)
@require_GET
def hotspot_login_download(request):
    portal_settings = _settings_for_router(request, request.GET.get("router"))
    html = render_to_string(
        "tenant_app/hotspot_login_download.html",
        _portal_file_context(request, portal_settings),
    )
    response = HttpResponse(html, content_type="text/html; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="login.html"'
    return response
