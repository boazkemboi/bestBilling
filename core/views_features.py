from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET

from .permissions import tenant_member_required


FEATURE_PREVIEWS = {
}

IMPLEMENTED_FEATURE_ROUTES = {
    "hotspot-online": ("site:online_clients", "hotspot"),
    "pppoe-online": ("site:online_clients", "pppoe"),
    "bandwidth": ("site:bandwidth_profiles", None),
    "ip-pools": ("site:ip_pools", None),
    "router-monitor": ("site:router_monitor", None),
    "general-settings": ("site:tenant_settings", None),
    "custom-fields": ("site:customer_fields", None),
    "vouchers": ("site:voucher_list", None),
    "voucher-refill": ("site:voucher_refill", None),
    "single-message": ("site:single_message", None),
    "bulk-message": ("site:bulk_message", None),
    "sms-portal": ("site:messaging_setup", None),
    "whatsapp-logs": ("site:message_logs", None),
    "payment-setup": ("site:payment_setup", None),
    "notifications": ("site:notification_settings", None),
    "system-logs": ("site:system_logs", None),
    "backup-restore": ("site:backup_restore", None),
    "wireless-settings": ("site:wireless_settings", None),
}


@tenant_member_required()
@require_GET
def feature_preview(request, feature):
    if feature in IMPLEMENTED_FEATURE_ROUTES:
        route_name, argument = IMPLEMENTED_FEATURE_ROUTES[feature]
        if argument:
            return redirect(route_name, service_type=argument)
        return redirect(route_name)

    preview = FEATURE_PREVIEWS.get(feature)
    if preview is None:
        raise Http404("Feature preview not found.")

    return render(request, "tenant_app/feature_preview.html", {
        "tenant": request.tenant,
        "preview": preview,
        "page_heading": preview["title"],
        "page_subtitle": preview["description"],
    })
