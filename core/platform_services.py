"""Platform-level operations. All state changes are transactional and audited."""
from datetime import timedelta

from django.contrib.admin.models import ADDITION, CHANGE, LogEntry
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from tenants.models import (
    SaaSPlan, Tenant, TenantDomain, TenantMembership, TenantPayment,
    TenantSubscription,
)
from .models import TenantReactivationRequest

# action -> (allowed current statuses, new status)
TRANSITIONS = {
    "activate": ({"pending"}, "active"),
    "suspend": ({"active"}, "suspended"),
    "reactivate": ({"suspended"}, "active"),
    "close": ({"pending", "active", "suspended"}, "closed"),
    "reject": ({"pending"}, "rejected"),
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
        if action == "reactivate":
            current = TenantSubscription.objects.filter(
                tenant=tenant,
                status__in=(TenantSubscription.Status.ACTIVE, TenantSubscription.Status.TRIALING),
                current_period_end__gt=timezone.now(),
            ).exists()
            if not current:
                raise TransitionError("Record a valid subscription payment before reactivating this ISP.")
        old = tenant.status
        tenant.status = new_status
        tenant.save(update_fields=["status", "updated_at"])
        if new_status in ("closed", "rejected"):
            _cancel_current_subscriptions(tenant)
        if action == "reactivate":
            TenantReactivationRequest.objects.filter(
                tenant=tenant,
                status=TenantReactivationRequest.Status.PENDING,
            ).update(
                status=TenantReactivationRequest.Status.RESOLVED,
                resolved_at=timezone.now(),
                resolved_by=actor,
            )
        audit(actor, tenant, CHANGE, f"Status {old} -> {new_status} ({action})")
    return tenant


def start_subscription(tenant, plan, status, trial_days, actor):
    now = timezone.now()
    with transaction.atomic():
        # Re-read under lock: the caller's object may be stale.
        tenant = Tenant.objects.select_for_update().get(pk=tenant.pk)
        if tenant.status in (Tenant.Status.CLOSED, Tenant.Status.REJECTED):
            raise TransitionError("A closed or rejected tenant cannot be given a subscription.")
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
        tenant.needs_subscription = False
        tenant.save(update_fields=["needs_subscription", "updated_at"])
        audit(actor, tenant, CHANGE, f"Subscription: {plan.name} ({status}) until {end:%Y-%m-%d}")
    return sub


def add_domain(tenant, domain, is_primary, is_verified, actor):
    with transaction.atomic():
        if is_primary:
            tenant.domains.filter(is_primary=True).update(is_primary=False)
        entry = TenantDomain(tenant=tenant, domain=domain,
                             is_primary=is_primary, is_verified=is_verified)
        entry.save()  # full_clean() runs inside save()
        from .middleware import invalidate_tenant_host_cache
        invalidate_tenant_host_cache(entry.domain)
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


def register_tenant(data):
    User = get_user_model()
    with transaction.atomic():
        tenant = Tenant.objects.create(
            name=data["name"],
            slug=data["slug"],
            contact_email=data["contact_email"],
            contact_phone=data.get("contact_phone", ""),
            status=Tenant.Status.PENDING,
            needs_subscription=True,
        )
        base_domain = getattr(settings, "TENANT_BASE_DOMAIN", "bestallies.top")
        TenantDomain.objects.create(
            tenant=tenant,
            domain=f"{tenant.slug}.{base_domain}",
            is_primary=True,
            is_verified=True,
        )
        from .middleware import invalidate_tenant_host_cache
        invalidate_tenant_host_cache(f"{tenant.slug}.{base_domain}")
        user = User.objects.create_user(
            username=data["owner_username"],
            email=data["owner_email"],
            password=data["password"],
        )
        TenantMembership.objects.create(
            tenant=tenant,
            user=user,
            role=TenantMembership.Role.OWNER,
        )
        audit(user, tenant, ADDITION, "ISP self-registration submitted for approval")
    return tenant


def request_tenant_reactivation(tenant, user):
    request, created = TenantReactivationRequest.objects.get_or_create(
        tenant=tenant,
        status=TenantReactivationRequest.Status.PENDING,
        defaults={"requested_by": user},
    )
    if not created and request.requested_by_id != user.pk:
        request.requested_by = user
        request.save(update_fields=["requested_by"])
    return request


def create_saas_payment(tenant, plan):
    now = timezone.now()
    with transaction.atomic():
        tenant = Tenant.objects.select_for_update().get(pk=tenant.pk)
        if tenant.status not in (Tenant.Status.ACTIVE, Tenant.Status.SUSPENDED):
            raise TransitionError("This ISP account is not eligible for renewal.")
        current = TenantSubscription.objects.select_for_update().filter(
            tenant=tenant,
            status__in=TenantSubscription.CURRENT_STATUSES,
        ).first()
        if current is None:
            latest = tenant.subscriptions.order_by("-created_at").first()
            if tenant.status == Tenant.Status.SUSPENDED and (
                latest is None or latest.status not in (
                    TenantSubscription.Status.EXPIRED,
                    TenantSubscription.Status.PAST_DUE,
                )
            ):
                raise TransitionError("This ISP was suspended by an administrator. Contact BestAllies support.")
            current = TenantSubscription.objects.create(
                tenant=tenant,
                plan=plan,
                status=TenantSubscription.Status.EXPIRED,
                starts_at=now,
                current_period_start=now,
                current_period_end=now,
            )
        return TenantPayment.objects.create(
            tenant=tenant,
            subscription=current,
            amount=plan.price,
            currency=plan.currency,
            provider="mpesa",
            status=TenantPayment.Status.PENDING,
            metadata={"plan_id": plan.pk},
        )


def complete_saas_payment(payment_id, result_code, receipt):
    now = timezone.now()
    with transaction.atomic():
        payment = TenantPayment.objects.select_for_update(of=("self",)).select_related(
            "tenant", "subscription__plan"
        ).get(pk=payment_id)
        if payment.status != TenantPayment.Status.PENDING:
            return
        if result_code != 0:
            payment.status = TenantPayment.Status.FAILED
            payment.save(update_fields=["status"])
            return
        if not receipt or TenantPayment.objects.filter(
            provider="mpesa",
            provider_reference=receipt,
        ).exclude(pk=payment.pk).exists():
            return

        tenant = Tenant.objects.select_for_update().get(pk=payment.tenant_id)
        subscription = TenantSubscription.objects.select_for_update().get(
            pk=payment.subscription_id,
            tenant=tenant,
        )
        subscription_was_expired = (
            subscription.status in (
                TenantSubscription.Status.EXPIRED,
                TenantSubscription.Status.PAST_DUE,
            )
            or subscription.current_period_end < now
        )
        plan_id = payment.metadata.get("plan_id")
        plan = SaaSPlan.objects.get(pk=plan_id) if plan_id else subscription.plan
        end = max(subscription.current_period_end, now)
        if subscription.current_period_end < now:
            subscription.current_period_start = now
        subscription.plan = plan
        subscription.current_period_end = end + timedelta(
            days=365 if plan.billing_cycle == SaaSPlan.BillingCycle.ANNUAL else 30
        )
        subscription.status = TenantSubscription.Status.ACTIVE
        subscription.trial_end = None
        subscription.save(update_fields=[
            "plan", "status", "current_period_start", "current_period_end", "trial_end",
        ])
        payment.provider_reference = str(receipt)[:100]
        payment.status = TenantPayment.Status.COMPLETED
        payment.paid_at = now
        payment.save(update_fields=["provider_reference", "status", "paid_at"])

        tenant.needs_subscription = False
        if tenant.status == Tenant.Status.SUSPENDED and subscription_was_expired:
            tenant.status = Tenant.Status.ACTIVE
            TenantReactivationRequest.objects.filter(
                tenant=tenant,
                status=TenantReactivationRequest.Status.PENDING,
            ).update(
                status=TenantReactivationRequest.Status.RESOLVED,
                resolved_at=now,
            )
        tenant.save(update_fields=["needs_subscription", "status", "updated_at"])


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


def record_subscription_payment(tenant, amount, reference, actor):
    """Record a manual SaaS subscription payment and extend the period. Transactional and audited."""
    from decimal import Decimal

    from tenants.models import TenantPayment

    now = timezone.now()
    amount = Decimal(str(amount))
    with transaction.atomic():
        tenant = Tenant.objects.select_for_update().get(pk=tenant.pk)
        if tenant.status in (Tenant.Status.CLOSED, Tenant.Status.REJECTED):
            raise TransitionError("A closed or rejected tenant cannot be billed.")
        sub = (TenantSubscription.objects.select_for_update().select_related("plan")
               .filter(tenant=tenant, status__in=TenantSubscription.CURRENT_STATUSES).first())
        if sub is None:
            sub = (TenantSubscription.objects.select_for_update().select_related("plan")
                   .filter(tenant=tenant, status=TenantSubscription.Status.EXPIRED)
                   .order_by("-created_at").first())
        if sub is None:
            raise TransitionError("Assign a subscription before recording a payment.")
        if amount < sub.plan.price:
            raise TransitionError(f"The amount is below the plan price ({sub.plan.currency} {sub.plan.price}).")
        if TenantPayment.objects.filter(tenant=tenant, provider="manual", provider_reference=reference).exists():
            raise TransitionError("This reference has already been recorded.")
        days = 365 if sub.plan.billing_cycle == "annual" else 30
        if sub.current_period_end < now:
            sub.current_period_start = now
        sub.current_period_end = max(sub.current_period_end, now) + timedelta(days=days)
        sub.status = TenantSubscription.Status.ACTIVE
        sub.trial_end = None
        sub.save(update_fields=["status", "current_period_start", "current_period_end", "trial_end"])
        payment = TenantPayment.objects.create(
            tenant=tenant, subscription=sub, amount=amount, currency=sub.plan.currency,
            provider="manual", provider_reference=reference,
            status=TenantPayment.Status.COMPLETED, paid_at=now)
        tenant.needs_subscription = False
        if tenant.status == Tenant.Status.SUSPENDED:
            tenant.status = Tenant.Status.ACTIVE
        TenantReactivationRequest.objects.filter(
            tenant=tenant,
            status=TenantReactivationRequest.Status.PENDING,
        ).update(
            status=TenantReactivationRequest.Status.RESOLVED,
            resolved_at=now,
            resolved_by=actor,
        )
        tenant.save(update_fields=["needs_subscription", "status", "updated_at"])
        audit(actor, tenant, CHANGE, f"Payment recorded: {sub.plan.currency} {amount} ref {reference}; "
                                     f"active until {sub.current_period_end:%Y-%m-%d}")
    return payment
