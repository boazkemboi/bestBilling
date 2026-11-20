"""
Billing <-> router logic shared by hotspot and PPPoE.
DB changes (activate_customer) are separate from router calls
(sync_customer_to_router) so a router outage never loses a paid payment
and the sync can be retried safely.
"""
import logging
import random
import secrets
import string

from django.utils import timezone

from .mikrotik import create_user, disable_user, enable_user
from .mikrotik_pppoe import pppoe_disable, pppoe_upsert
from .models import Customer
from .router_ops import resolve_router, use_router
from .tenant_utils import default_tenant

logger = logging.getLogger(__name__)

_ALNUM = string.ascii_uppercase + string.digits


def _random_account():
    return "".join(random.choices(_ALNUM, k=8))


def _random_password(n=8):
    return "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(n))


def ensure_pppoe_credentials(customer):
    if not customer.pppoe_username:
        customer.pppoe_username = customer.account_number or _random_account()
    if not customer.pppoe_password:
        customer.pppoe_password = _random_password()
    return customer


def create_pppoe_customer(name, phone, router_id=2, tenant=None):
    """Use from Django admin / shell / an admin-only view to register a PPPoE subscriber."""
    account = _random_account()
    while Customer.objects.filter(account_number=account).exists() or \
            Customer.objects.filter(username=account).exists():
        account = _random_account()

    customer = Customer(
        tenant=tenant or default_tenant(),
        name=name,
        phone=phone,
        username=account,
        account_number=account,
        router_id=router_id,
        service_type="pppoe",
    )
    ensure_pppoe_credentials(customer)
    customer.save()
    return customer

def activate_customer(customer, package):
    """Activate a customer in the database only. No router API calls."""

    now = timezone.now()
    is_pppoe = package.service_type == "pppoe"

    # Stack PPPoE renewals on remaining subscription time.
    if is_pppoe and customer.expiry_date and customer.expiry_date > now:
        base = customer.expiry_date
    else:
        base = now

    customer.package = package
    customer.service_type = package.service_type
    customer.is_active = True
    customer.expiry_date = base + package.duration

    if is_pppoe:
        ensure_pppoe_credentials(customer)

    customer.save()
    return customer

def _sync_customer_to_router_unrouted(customer):
    """Idempotent: safe to retry. Returns True/False."""
    package = customer.package
    profile = (package.mikrotik_profile if package else None) or "default"

    if customer.service_type == "pppoe":
        return pppoe_upsert(
            customer.pppoe_username,
            customer.pppoe_password,
            profile,
            comment=customer.account_number or customer.phone,
        )

    created = create_user(customer.username, str(customer.password), profile)
    enabled = enable_user(customer.username, customer.router_id)
    return bool(created and enabled)


def _deactivate_customer_on_router_unrouted(customer):
    if customer.service_type == "pppoe":
        return pppoe_disable(customer.pppoe_username)
    return disable_user(customer.username)



def sync_customer_to_router(customer):
    """Sync on the customer's own tenant router. Fails safely (False) if none is usable."""
    router = resolve_router(customer)
    if router is None:
        logger.error("No usable router for customer id=%s (tenant %s)", customer.pk, customer.tenant_id)
        return False
    with use_router(router):
        return _sync_customer_to_router_unrouted(customer)


def deactivate_customer_on_router(customer):
    router = resolve_router(customer)
    if router is None:
        logger.error("No usable router for customer id=%s (tenant %s)", customer.pk, customer.tenant_id)
        return False
    with use_router(router):
        return _deactivate_customer_on_router_unrouted(customer)
