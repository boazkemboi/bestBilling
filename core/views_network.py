import logging
import ipaddress
import re

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .audit_services import record_audit_event
from .models import Package, Router
from .permissions import tenant_member_required
from .router_connection import RouterConnectionError, router_api_for

logger = logging.getLogger(__name__)

NETWORK_ROLES = ("owner", "admin", "support")
POOL_NAME = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _validate_pool_ranges(raw_value):
    if not isinstance(raw_value, str) or not raw_value.strip() or len(raw_value) > 500:
        raise ValueError("Enter one or more valid IPv4 addresses or ranges.")
    ranges = []
    for entry in raw_value.split(","):
        entry = entry.strip()
        parts = entry.split("-")
        if len(parts) not in (1, 2):
            raise ValueError("Enter IPv4 ranges like 10.0.0.10-10.0.0.200.")
        try:
            first = ipaddress.IPv4Address(parts[0].strip())
            last = ipaddress.IPv4Address(parts[-1].strip())
        except ipaddress.AddressValueError:
            raise ValueError("Enter valid IPv4 addresses for every pool range.") from None
        if first > last:
            raise ValueError("Each IP range must start at or before its end address.")
        ranges.append(str(first) if len(parts) == 1 else f"{first}-{last}")
    if len(ranges) > 16:
        raise ValueError("An IP pool can contain no more than 16 ranges.")
    return ",".join(ranges)


def _tenant_routers(tenant):
    return Router.objects.filter(
        tenant=tenant,
        is_enabled=True,
    ).order_by("name")


def _select_router(routers, requested_id):
    if requested_id:
        try:
            requested_id = int(requested_id)
        except (TypeError, ValueError):
            return None
        return routers.filter(pk=requested_id).first()
    return routers.filter(is_default=True).first() or routers.first()


def _read_router_resource(router, resource_path):
    try:
        with router_api_for(router) as api:
            records = api.get_resource(resource_path).get()
    except RouterConnectionError as exc:
        return [], str(exc)
    except Exception as exc:
        logger.warning(
            "Router %s failed to return resource %s",
            router.pk,
            resource_path,
        )
        return [], "Could not read router data. Check API connectivity and permissions."
    if not isinstance(records, list) or any(
        not isinstance(record, dict) for record in records
    ):
        return [], "The router returned data in an unsupported format."
    return records, ""


@tenant_member_required(*NETWORK_ROLES)
def online_clients(request, service_type):
    if service_type not in ("hotspot", "pppoe"):
        raise Http404("Unknown service type.")

    routers = _tenant_routers(request.tenant)
    selected_router = _select_router(routers, request.GET.get("router"))
    connection_error = ""
    sessions = []

    if selected_router:
        resource_path = (
            "/ip/hotspot/active"
            if service_type == "hotspot"
            else "/ppp/active"
        )
        records, connection_error = _read_router_resource(
            selected_router,
            resource_path,
        )
        if not connection_error:
            for record in records:
                sessions.append({
                    "username": record.get("user") or record.get("name") or "—",
                    "ip_address": record.get("address") or "—",
                    "mac_address": (
                        record.get("mac-address")
                        or record.get("caller-id")
                        or "—"
                    ),
                    "uptime": record.get("uptime") or "—",
                })
    elif routers.exists():
        connection_error = "Select an enabled router belonging to this ISP."
    else:
        connection_error = "Add and enable a router to view live sessions."

    page_obj = Paginator(sessions, 50).get_page(request.GET.get("page"))
    title = "Hotspot online clients" if service_type == "hotspot" else "PPPoE online clients"
    return render(request, "tenant_app/network/online_clients.html", {
        "tenant": request.tenant,
        "page_heading": title,
        "page_subtitle": "Live sessions read from the selected MikroTik router",
        "service_type": service_type,
        "routers": routers,
        "selected_router": selected_router,
        "connection_error": connection_error,
        "page_obj": page_obj,
        "session_count": len(sessions),
    })


@tenant_member_required("owner", "admin")
@require_http_methods(["GET", "POST"])
def ip_pools(request):
    routers = _tenant_routers(request.tenant)
    requested_router = (
        request.POST.get("router_id")
        if request.method == "POST"
        else request.GET.get("router")
    )
    selected_router = _select_router(routers, requested_router)
    connection_error = ""
    pools = []

    if selected_router:
        try:
            with router_api_for(selected_router) as api:
                resource = api.get_resource("/ip/pool")
                records = resource.get()
                if not isinstance(records, list) or any(
                    not isinstance(record, dict) for record in records
                ):
                    raise ValueError("The router returned data in an unsupported format.")

                if request.method == "POST":
                    action = request.POST.get("action", "")
                    pool_id = request.POST.get("pool_id", "")
                    selected_pool = next(
                        (
                            record for record in records
                            if str(record.get(".id") or record.get("id") or "") == pool_id
                        ),
                        None,
                    )
                    try:
                        if action == "create":
                            name = request.POST.get("pool_name", "").strip()
                            if not POOL_NAME.fullmatch(name):
                                raise ValueError("Pool names may contain letters, numbers, dots, underscores, and hyphens.")
                            ranges = _validate_pool_ranges(request.POST.get("ranges", ""))
                            if any(record.get("name") == name for record in records):
                                raise ValueError("An IP pool with this name already exists on the router.")
                            resource.add(name=name, ranges=ranges)
                            audit_action = "router.ip_pool.created"
                            summary = f"IP pool '{name}' was created on router '{selected_router.name}'."
                        elif action == "update":
                            if selected_pool is None:
                                raise ValueError("Select an existing IP pool on this router.")
                            name = request.POST.get("pool_name", "").strip()
                            if not POOL_NAME.fullmatch(name):
                                raise ValueError("Pool names may contain letters, numbers, dots, underscores, and hyphens.")
                            ranges = _validate_pool_ranges(request.POST.get("ranges", ""))
                            if any(
                                record.get("name") == name
                                and str(record.get(".id") or record.get("id") or "") != pool_id
                                for record in records
                            ):
                                raise ValueError("An IP pool with this name already exists on the router.")
                            resource.set(id=pool_id, name=name, ranges=ranges)
                            audit_action = "router.ip_pool.updated"
                            summary = f"IP pool '{name}' was updated on router '{selected_router.name}'."
                        elif action == "delete":
                            if selected_pool is None:
                                raise ValueError("Select an existing IP pool on this router.")
                            name = str(selected_pool.get("name") or "")
                            for path, fields in (
                                ("/ip/dhcp-server", ("address-pool",)),
                                ("/ppp/profile", ("local-address", "remote-address")),
                                ("/ip/hotspot/profile", ("address-pool",)),
                            ):
                                try:
                                    references = api.get_resource(path).get()
                                except Exception:
                                    raise ValueError(
                                        "Deletion is blocked because pool references could not be verified safely."
                                    ) from None
                                if not isinstance(references, list) or any(
                                    not isinstance(item, dict) for item in references
                                ):
                                    raise ValueError(
                                        "Deletion is blocked because pool references could not be verified safely."
                                    )
                                if any(
                                    item.get(field) == name
                                    for item in references
                                    for field in fields
                                ):
                                    raise ValueError("This pool is in use and cannot be deleted.")
                            if any(record.get("next-pool") == name for record in records):
                                raise ValueError("This pool is used as another pool's next-pool and cannot be deleted.")
                            resource.remove(id=pool_id)
                            audit_action = "router.ip_pool.deleted"
                            summary = f"IP pool '{name}' was deleted from router '{selected_router.name}'."
                        else:
                            raise ValueError("Choose a supported IP pool action.")
                    except ValueError as exc:
                        messages.error(request, str(exc))
                    else:
                        record_audit_event(
                            tenant=request.tenant,
                            actor=request.user,
                            action=audit_action,
                            object_type="IP pool",
                            object_id=f"{selected_router.pk}:{pool_id or name}",
                            summary=summary,
                        )
                        messages.success(request, summary)
                        return redirect(f"{request.path}?router={selected_router.pk}")

            for record in records:
                pools.append({
                    "id": str(record.get(".id") or record.get("id") or ""),
                    "name": record.get("name") or "—",
                    "ranges": record.get("ranges") or "—",
                    "next_pool": record.get("next-pool") or "—",
                })
        except RouterConnectionError as exc:
            connection_error = str(exc)
        except Exception as exc:
            logger.warning(
                "Router %s failed to read or update IP pools (%s)",
                selected_router.pk,
                type(exc).__name__,
            )
            connection_error = "Could not read or update router IP pools. Check API connectivity and permissions."
    elif routers.exists():
        connection_error = "Select an enabled router belonging to this ISP."
    else:
        connection_error = "Add and enable a router to view IP pools."

    return render(request, "tenant_app/network/ip_pools.html", {
        "tenant": request.tenant,
        "page_heading": "IP pools",
        "page_subtitle": "Manage validated IPv4 pools on the selected MikroTik router",
        "routers": routers,
        "selected_router": selected_router,
        "connection_error": connection_error,
        "pools": pools,
    })


@tenant_member_required("owner", "admin")
def router_monitor(request):
    routers = Router.objects.filter(
        tenant=request.tenant,
    ).order_by("name")
    return render(request, "tenant_app/network/router_monitor.html", {
        "tenant": request.tenant,
        "page_heading": "Router monitor",
        "page_subtitle": "Router availability based on the latest connection test",
        "routers": routers,
        "online_count": routers.filter(
            is_enabled=True,
            last_test_ok=True,
        ).count(),
        "offline_count": routers.filter(
            is_enabled=True,
            last_test_ok=False,
        ).count(),
    })


@tenant_member_required()
def bandwidth_profiles(request):
    packages = Package.objects.filter(
        tenant=request.tenant,
    ).order_by("service_type", "name")
    search = request.GET.get("q", "").strip()
    service_type = request.GET.get("service_type", "").strip()

    if search:
        packages = packages.filter(
            Q(name__icontains=search)
            | Q(speed__icontains=search)
            | Q(mikrotik_profile__icontains=search)
        )
    if service_type in ("hotspot", "pppoe"):
        packages = packages.filter(service_type=service_type)

    total_profiles = packages.count()
    page_obj = Paginator(packages, 25).get_page(request.GET.get("page"))
    return render(request, "tenant_app/network/bandwidth.html", {
        "tenant": request.tenant,
        "page_heading": "Bandwidth profiles",
        "page_subtitle": "Package speeds and MikroTik profiles configured for this ISP",
        "page_obj": page_obj,
        "search": search,
        "selected_service": service_type,
        "total_profiles": total_profiles,
    })
