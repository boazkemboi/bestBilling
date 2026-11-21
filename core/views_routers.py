from django.contrib import messages
from django.core.exceptions import ImproperlyConfigured
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .audit_services import record_audit_event
from .forms_routers import RouterForm
from .models import Router
from .permissions import tenant_member_required
from .router_connection import test_router_connection
from .tenancy import scoped
from .notification_services import send_tenant_notification

ROLES = ("owner", "admin")
ENCRYPTION_CONFIG_ERROR = (
    "Router credentials cannot be saved because encryption is unavailable or invalid. "
    "Configure a valid BA_ENCRYPTION_KEYS for this deployment and restart the server."
)


def _get(request, pk):
    return get_object_or_404(scoped(request, Router.objects.all()), pk=pk)


@tenant_member_required(*ROLES)
def router_list(request):
    return render(request, "tenant_app/routers/list.html", {
        "tenant": request.tenant,
        "routers": scoped(request, Router.objects.all()),
    })


@tenant_member_required(*ROLES)
def router_create(request):
    form = RouterForm(request.POST or None, tenant=request.tenant)
    if request.method == "POST" and form.is_valid():
        try:
            router = form.save()
        except ImproperlyConfigured:
            form.add_error(None, ENCRYPTION_CONFIG_ERROR)
        else:
            record_audit_event(
                tenant=request.tenant,
                actor=request.user,
                action="router.created",
                object_type="Router",
                object_id=router.pk,
                summary=f"Router '{router.name}' was added with encrypted credentials.",
            )
            messages.success(request, f"{router.name} was added. Use Test to check the connection.")
            return redirect("routers:list")
    return render(request, "tenant_app/routers/form.html", {"form": form, "title": "Add router", "tenant": request.tenant})


@tenant_member_required(*ROLES)
def router_edit(request, pk):
    router = _get(request, pk)
    form = RouterForm(request.POST or None, instance=router, tenant=request.tenant)
    if request.method == "POST" and form.is_valid():
        try:
            form.save()
        except ImproperlyConfigured:
            form.add_error(None, ENCRYPTION_CONFIG_ERROR)
        else:
            record_audit_event(
                tenant=request.tenant,
                actor=request.user,
                action="router.updated",
                object_type="Router",
                object_id=router.pk,
                summary=f"Router '{router.name}' configuration was updated.",
            )
            messages.success(request, "Router updated.")
            return redirect("routers:list")
    return render(request, "tenant_app/routers/form.html", {"form": form, "title": f"Edit {router.name}", "tenant": request.tenant})


@require_POST
@tenant_member_required(*ROLES)
def router_test(request, pk):
    router = _get(request, pk)
    ok, message = test_router_connection(router)
    router.refresh_from_db(fields=["last_test_at"])
    record_audit_event(
        tenant=request.tenant,
        actor=request.user,
        action="router.connection_test.succeeded" if ok else "router.connection_test.failed",
        object_type="Router",
        object_id=router.pk,
        summary=f"Router '{router.name}' connectivity test {'succeeded' if ok else 'failed'}.",
    )
    if not ok:
        send_tenant_notification(
            tenant=request.tenant,
            event_type="router_failure",
            dedupe_key=f"router:{router.pk}:failed:{router.last_test_at.isoformat()}",
            subject=f"Router connection failed: {router.name}",
            body=f"The connectivity test for router '{router.name}' failed. Review its connection settings and reachability.",
        )
    (messages.success if ok else messages.error)(request, message)
    return redirect("routers:list")


@require_POST
@tenant_member_required(*ROLES)
def router_toggle(request, pk):
    router = _get(request, pk)
    router.is_enabled = not router.is_enabled
    router.save(update_fields=["is_enabled", "updated_at"])
    record_audit_event(
        tenant=request.tenant,
        actor=request.user,
        action="router.enabled" if router.is_enabled else "router.disabled",
        object_type="Router",
        object_id=router.pk,
        summary=f"Router '{router.name}' was {'enabled' if router.is_enabled else 'disabled'}.",
    )
    messages.success(request, f"{router.name} {'enabled' if router.is_enabled else 'disabled'}.")
    return redirect("routers:list")
