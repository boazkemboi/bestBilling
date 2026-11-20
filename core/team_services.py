"""ISP staff management. Transactional, audited, and safe against lockout and cross-tenant takeover."""
from django.contrib.admin.models import CHANGE
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction

from tenants.models import TenantMembership

from .limits import check_can_add
from .platform_services import audit

ALL_ROLES = ["owner", "admin", "support", "finance"]


class TeamError(Exception):
    """Message is safe to show to the user."""


def assignable_roles(actor_role):
    return {"owner": ALL_ROLES, "admin": ["support", "finance"]}.get(actor_role, [])


def can_manage(actor, target, allow_self=False):
    if target.user_id == actor.user_id and not allow_self:
        return False
    return target.role in assignable_roles(actor.role)


def _lock_target(tenant, membership_id):
    target = (TenantMembership.objects.select_for_update().select_related("user")
              .filter(tenant=tenant, pk=membership_id).first())
    if target is None:
        raise TeamError("Member not found.")
    return target


def _require_manageable(actor, target, allow_self=False):
    if target.user_id == actor.user_id and not allow_self:
        raise TeamError("You cannot change your own membership.")
    if not can_manage(actor, target, allow_self=True):
        raise TeamError("You do not have permission to manage this member.")


def _other_active_owner(tenant, exclude_pk):
    return TenantMembership.objects.filter(
        tenant=tenant, role="owner", is_active=True).exclude(pk=exclude_pk).exists()


def add_member(tenant, actor, username, email, role, password):
    if role not in assignable_roles(actor.role):
        raise TeamError("You cannot assign that role.")
    message = check_can_add(tenant, "staff")
    if message:
        raise TeamError(message)
    User = get_user_model()
    username = username.strip()
    if User.objects.filter(username__iexact=username).exists():
        raise TeamError("That username is not available.")
    user = User(username=username, email=email or "")
    try:
        user.full_clean(exclude=["password"])
        validate_password(password, user=user)
    except ValidationError as exc:
        raise TeamError(" ".join(exc.messages)) from None
    with transaction.atomic():
        user.set_password(password)
        user.save()
        member = TenantMembership.objects.create(tenant=tenant, user=user, role=role)
        audit(actor.user, tenant, CHANGE, f"Team: added {username} as {role}")
    return member


def change_role(tenant, actor, membership_id, new_role):
    if new_role not in assignable_roles(actor.role):
        raise TeamError("You cannot assign that role.")
    with transaction.atomic():
        target = _lock_target(tenant, membership_id)
        _require_manageable(actor, target)
        if target.role == "owner" and new_role != "owner" and not _other_active_owner(tenant, target.pk):
            raise TeamError("An ISP must keep at least one active owner.")
        old, target.role = target.role, new_role
        target.save(update_fields=["role"])
        audit(actor.user, tenant, CHANGE, f"Team: {target.user.get_username()} {old} -> {new_role}")
    return target


def set_active(tenant, actor, membership_id, active):
    with transaction.atomic():
        target = _lock_target(tenant, membership_id)
        _require_manageable(actor, target)
        if target.is_active == active:
            return target
        if not active and target.role == "owner" and not _other_active_owner(tenant, target.pk):
            raise TeamError("An ISP must keep at least one active owner.")
        if active:
            message = check_can_add(tenant, "staff")
            if message:
                raise TeamError(message)
        target.is_active = active
        target.save(update_fields=["is_active"])
        audit(actor.user, tenant, CHANGE,
              f"Team: {target.user.get_username()} {'reactivated' if active else 'deactivated'}")
    return target


def reset_password(tenant, actor, membership_id, password):
    with transaction.atomic():
        target = _lock_target(tenant, membership_id)
        _require_manageable(actor, target, allow_self=True)
        user = target.user
        if user.is_superuser or user.is_staff:
            raise TeamError("This account cannot be managed here.")
        if user.tenant_memberships.exclude(tenant=tenant).exists():
            raise TeamError("This person also belongs to another ISP and must change their own password.")
        try:
            validate_password(password, user=user)
        except ValidationError as exc:
            raise TeamError(" ".join(exc.messages)) from None
        user.set_password(password)
        user.save(update_fields=["password"])
        audit(actor.user, tenant, CHANGE, f"Team: password reset for {user.get_username()}")
    return target
