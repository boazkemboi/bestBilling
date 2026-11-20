from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms_routers import RouterForm
from .models import Router
from .permissions import tenant_member_required
from .router_connection import test_router_connection
from .tenancy import scoped

ROLES = ("owner", "admin")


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
        router = form.save()
        messages.success(request, f"{router.name} was added. Use Test to check the connection.")
        return redirect("routers:list")
    return render(request, "tenant_app/routers/form.html", {"form": form, "title": "Add router", "tenant": request.tenant})


@tenant_member_required(*ROLES)
def router_edit(request, pk):
    router = _get(request, pk)
    form = RouterForm(request.POST or None, instance=router, tenant=request.tenant)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Router updated.")
        return redirect("routers:list")
    return render(request, "tenant_app/routers/form.html", {"form": form, "title": f"Edit {router.name}", "tenant": request.tenant})


@require_POST
@tenant_member_required(*ROLES)
def router_test(request, pk):
    ok, message = test_router_connection(_get(request, pk))
    (messages.success if ok else messages.error)(request, message)
    return redirect("routers:list")


@require_POST
@tenant_member_required(*ROLES)
def router_toggle(request, pk):
    router = _get(request, pk)
    router.is_enabled = not router.is_enabled
    router.save(update_fields=["is_enabled", "updated_at"])
    messages.success(request, f"{router.name} {'enabled' if router.is_enabled else 'disabled'}.")
    return redirect("routers:list")
