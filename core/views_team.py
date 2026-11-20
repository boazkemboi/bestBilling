from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from tenants.models import TenantMembership

from . import limits
from . import team_services as team
from .forms_team import PasswordForm, RoleForm, TeamAddForm
from .permissions import tenant_member_required
from .tenancy import scoped

ROLES = ("owner", "admin")


def _member_or_404(request, pk):
    return get_object_or_404(scoped(request, TenantMembership.objects.select_related("user")), pk=pk)


def _page(request, form, title, submit, note=""):
    return render(request, "tenant_app/team/form.html", {
        "tenant": request.tenant, "form": form, "title": title, "submit": submit, "note": note})


@tenant_member_required(*ROLES)
def team_list(request):
    members = list(scoped(request, TenantMembership.objects.select_related("user"))
                   .order_by("role", "user__username"))
    for m in members:
        m.manageable = team.can_manage(request.membership, m)
        m.is_me = m.user_id == request.user.pk
    return render(request, "tenant_app/team/list.html", {
        "tenant": request.tenant, "members": members,
        "limit": limits.limit_for(request.tenant, "staff"),
        "used": limits.usage(request.tenant, "staff"),
    })


@tenant_member_required(*ROLES)
def team_add(request):
    form = TeamAddForm(request.POST or None, allowed_roles=team.assignable_roles(request.membership.role))
    if request.method == "POST" and form.is_valid():
        try:
            member = team.add_member(request.tenant, request.membership, **form.cleaned_data)
        except team.TeamError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, f"{member.user.get_username()} was added.")
            return redirect("team:list")
    return _page(request, form, "Add team member", "Add member",
                 "Choose a role. Owners and admins manage the ISP; support and finance have limited access.")


@tenant_member_required(*ROLES)
def team_edit(request, pk):
    target = _member_or_404(request, pk)
    if not team.can_manage(request.membership, target):
        messages.error(request, "You do not have permission to manage this member.")
        return redirect("team:list")
    form = RoleForm(request.POST or None, initial={"role": target.role},
                    allowed_roles=team.assignable_roles(request.membership.role))
    if request.method == "POST" and form.is_valid():
        try:
            team.change_role(request.tenant, request.membership, target.pk, form.cleaned_data["role"])
        except team.TeamError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Role updated.")
            return redirect("team:list")
    return _page(request, form, f"Role for {target.user.get_username()}", "Save role")


@require_POST
@tenant_member_required(*ROLES)
def team_toggle(request, pk):
    target = _member_or_404(request, pk)
    try:
        updated = team.set_active(request.tenant, request.membership, target.pk, not target.is_active)
    except team.TeamError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{updated.user.get_username()} {'reactivated' if updated.is_active else 'deactivated'}.")
    return redirect("team:list")


@tenant_member_required(*ROLES)
def team_password(request, pk):
    target = _member_or_404(request, pk)
    if not team.can_manage(request.membership, target, allow_self=True):
        messages.error(request, "You do not have permission to manage this member.")
        return redirect("team:list")
    form = PasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            team.reset_password(request.tenant, request.membership, target.pk, form.cleaned_data["password"])
        except team.TeamError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Password updated. Share it securely.")
            return redirect("team:list")
    return _page(request, form, f"New password for {target.user.get_username()}", "Set password")
