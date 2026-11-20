"""Platform-level operations. All state changes are transactional and audited."""
from datetime import timedelta

from django.contrib.admin.models import ADDITION, CHANGE, LogEntry
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone

from tenants.models import (
    Tenant, TenantDomain, TenantMembership, TenantSubscription,
)

# action -> (allowed current statuses, new status)
TRANSITIONS = {
    "activate": ({"pending"}, "active"),
    "suspend": ({"active"}, "suspended"),
    "reactivate": ({"suspended"}, "active"),
    "close": ({"pending", "active", "suspended"}, "closed"),
}


class TransitionError(Exception):
    pass


def audit(user, obj, flag, message):
    LogEntry.objects.log_action(
        user_id=user.pk,
        content_type_id=ContentType.objects.get_for_model(obj).pk,
        object_id=str(obj.pk),
        object_repr=str(obj)[:200],
        action_flag=flag,
        change_message=message,
    )


def _cancel_current_subscriptions(tenant):
    now = timezone.now()
    return TenantSubscription.objects.filter(
        tenant=tenant, status__in=TenantSubscription.CURRENT_STATUSES
    ).update(status=TenantSubscription.Status.CANCELLED, cancelled_at=now)


def change_tenant_status(tenant_id, action, actor):
    if action not in TRANSITIONS:
        raise TransitionError("Unknown action.")
    allowed, new_status = TRANSITIONS[action]
    with transaction.atomic():
        tenant = Tenant.objects.select_for_update().get(pk=tenant_id)
        if tenant.status not in allowed:
            raise TransitionError(
                f"Cannot {action} a tenant that is {tenant.get_status_display().lower()}."
            )
        old = tenant.status
        tenant.status = new_status
        tenant.save(update_fields=["status", "updated_at"])
        if new_status == "closed":
            _cancel_current_subscriptions(tenant)
        audit(actor, tenant, CHANGE, f"Status {old} -> {new_status} ({action})")
    return tenant


def start_subscription(tenant, plan, status, trial_days, actor):
    now = timezone.now()
    with transaction.atomic():
        # Re-read under lock: the caller's object may be stale.
        tenant = Tenant.objects.select_for_update().get(pk=tenant.pk)
        if tenant.status == "closed":
            raise TransitionError("A closed tenant cannot be given a subscription.")
        _cancel_current_subscriptions(tenant)
        if status == TenantSubscription.Status.TRIALING:
            end = now + timedelta(days=trial_days)
            trial_end = end
        else:
            days = 365 if plan.billing_cycle == "annual" else 30
            end = now + timedelta(days=days)
            trial_end = None
        sub = TenantSubscription.objects.create(
            tenant=tenant, plan=plan, status=status,
            starts_at=now, current_period_start=now, current_period_end=end,
            trial_end=trial_end,
        )
        audit(actor, tenant, CHANGE, f"Subscription: {plan.name} ({status}) until {end:%Y-%m-%d}")
    return sub


def add_domain(tenant, domain, is_primary, is_verified, actor):
    with transaction.atomic():
        if is_primary:
            tenant.domains.filter(is_primary=True).update(is_primary=False)
        entry = TenantDomain(tenant=tenant, domain=domain,
                             is_primary=is_primary, is_verified=is_verified)
        entry.save()  # full_clean() runs inside save()
        audit(actor, tenant, CHANGE, f"Domain added: {entry.domain}")
    return entry


def create_tenant_with_owner(data, actor):
    User = get_user_model()
    with transaction.atomic():
        tenant = Tenant.objects.create(
            name=data["name"], slug=data["slug"],
            contact_email=data.get("contact_email", ""),
            contact_phone=data.get("contact_phone", ""),
            status="active" if data.get("activate_now") else "pending",
        )
        # Wildcard DNS, Nginx and SSL already support BestAllies subdomains.
        # Automatically provision a verified subdomain when no custom domain is supplied.
        custom_domain = bool(data.get("domain"))
        domain = data.get("domain") or f"{tenant.slug}.bestallies.top"

        TenantDomain(
            tenant=tenant,
            domain=domain,
            is_primary=True,
            is_verified=bool(data.get("domain_verified")) if custom_domain else True,
        ).save()
        user = User.objects.filter(username=data["owner_username"]).first()
        if user is None:
            user = User.objects.create_user(
                username=data["owner_username"], email=data.get("owner_email", ""),
                password=data["owner_password"],
            )
        TenantMembership.objects.create(tenant=tenant, user=user, role="owner")
        if data.get("plan"):
            start_subscription(tenant, data["plan"], "trialing", data.get("trial_days") or 14, actor)
        audit(actor, tenant, ADDITION, "Tenant onboarded")
    return tenant


def create_tenant_admin(tenant_id, data, actor):
    """
    Create a new Django account and attach it as an administrator
    to exactly one ISP tenant.
    """
    User = get_user_model()

    with transaction.atomic():
        tenant = Tenant.objects.select_for_update().get(pk=tenant_id)

        username = data["username"].strip()

        if User.objects.filter(username__iexact=username).exists():
            raise ValueError("That username is already in use.")

        user = User.objects.create_user(
            username=username,
            email=data.get("email", ""),
            password=data["password"],
        )

        membership = TenantMembership.objects.create(
            tenant=tenant,
            user=user,
            role=TenantMembership.Role.ADMIN,
            is_active=True,
        )

        audit(
            actor,
            tenant,
            ADDITION,
            f"ISP administrator created: {username}",
        )

    return membership
