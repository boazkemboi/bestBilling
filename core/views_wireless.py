import logging

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .audit_services import record_audit_event
from .models import Router
from .permissions import tenant_member_required
from .router_connection import RouterConnectionError, router_api_for

logger = logging.getLogger(__name__)
WIRELESS_RESOURCES = ("/interface/wifi", "/interface/wireless")


def _wireless_records(api, router):
    for resource_path in WIRELESS_RESOURCES:
        try:
            records = api.get_resource(resource_path).get()
        except Exception:
            logger.info("Router %s does not expose %s", router.pk, resource_path)
            continue
        if isinstance(records, list) and all(isinstance(item, dict) for item in records):
            if records or resource_path == WIRELESS_RESOURCES[-1]:
                return resource_path, records
    return "", []


def _display_interfaces(records):
    interfaces = []
    for record in records:
        interface_id = record.get(".id") or record.get("id")
        name = record.get("name")
        if not isinstance(interface_id, str) or not interface_id:
            continue
        if not isinstance(name, str) or not name:
            name = interface_id
        interfaces.append({
            "id": interface_id,
            "name": name[:64],
            "ssid": str(record.get("ssid") or "")[:32],
            "disabled": str(record.get("disabled", "false")).lower() in ("true", "yes", "1"),
            "mode": str(record.get("mode") or "")[:40],
        })
    return interfaces


@tenant_member_required("owner", "admin")
@require_http_methods(["GET", "POST"])
def wireless_settings(request):
    routers = Router.objects.filter(
        tenant=request.tenant,
        is_enabled=True,
    ).order_by("name")
    requested_router = (
        request.POST.get("router_id")
        if request.method == "POST"
        else request.GET.get("router")
    )
    selected_router = None
    if requested_router:
        try:
            selected_router = routers.filter(pk=int(requested_router)).first()
        except (TypeError, ValueError):
            selected_router = None
        if selected_router is None:
            raise Http404("Router not found.")
    else:
        selected_router = routers.filter(is_default=True).first() or routers.first()

    connection_error = ""
    resource_path = ""
    interfaces = []
    if selected_router:
        try:
            with router_api_for(selected_router) as api:
                resource_path, records = _wireless_records(api, selected_router)
                interfaces = _display_interfaces(records)
                if not resource_path:
                    connection_error = "This router does not expose a supported wireless interface resource."
                if request.method == "POST":
                    interface_id = request.POST.get("interface_id", "")
                    action = request.POST.get("action", "")
                    record = next(
                        (
                            item for item in records
                            if (item.get(".id") or item.get("id")) == interface_id
                        ),
                        None,
                    )
                    if not resource_path:
                        messages.error(request, connection_error)
                    elif record is None:
                        messages.error(request, "Select a wireless interface on the chosen router.")
                    elif action == "set_ssid":
                        ssid = request.POST.get("ssid", "").strip()
                        if resource_path != "/interface/wireless":
                            messages.error(
                                request,
                                "SSID changes on RouterOS WiFi interfaces require configuration-profile support, which is not enabled here.",
                            )
                        elif not ssid or len(ssid) > 32 or not ssid.isprintable():
                            messages.error(request, "SSID must contain 1–32 printable characters.")
                        else:
                            api.get_resource(resource_path).set(
                                id=interface_id,
                                ssid=ssid,
                            )
                            record_audit_event(
                                tenant=request.tenant,
                                actor=request.user,
                                action="router.wireless.ssid_updated",
                                object_type="Router interface",
                                object_id=f"{selected_router.pk}:{interface_id}",
                                summary=f"Wireless network name updated on router '{selected_router.name}'.",
                            )
                            messages.success(request, "Wireless network name updated.")
                            return redirect(
                                f"{request.path}?router={selected_router.pk}"
                            )
                    elif action in ("enable", "disable"):
                        api.get_resource(resource_path).set(
                            id=interface_id,
                            disabled="no" if action == "enable" else "yes",
                        )
                        record_audit_event(
                            tenant=request.tenant,
                            actor=request.user,
                            action=f"router.wireless.{action}d",
                            object_type="Router interface",
                            object_id=f"{selected_router.pk}:{interface_id}",
                            summary=f"Wireless interface '{record.get('name') or interface_id}' was {action}d on router '{selected_router.name}'.",
                        )
                        messages.success(request, f"Wireless interface {action}d.")
                        return redirect(
                            f"{request.path}?router={selected_router.pk}"
                        )
                    else:
                        messages.error(request, "Choose a supported wireless action.")
        except RouterConnectionError as exc:
            connection_error = str(exc)
        except Exception:
            logger.warning("Wireless request failed for router %s", selected_router.pk)
            connection_error = "Could not read or update wireless settings. Check router API permissions and connectivity."
    else:
        connection_error = "Add and enable a router to manage wireless interfaces."

    return render(request, "tenant_app/network/wireless_settings.html", {
        "tenant": request.tenant,
        "page_heading": "Wireless settings",
        "page_subtitle": "View and safely manage supported MikroTik wireless interfaces",
        "routers": routers,
        "selected_router": selected_router,
        "connection_error": connection_error,
        "resource_path": resource_path,
        "interfaces": interfaces,
        "ssid_edit_supported": resource_path == "/interface/wireless",
    })
