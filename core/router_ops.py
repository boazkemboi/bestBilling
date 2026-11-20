"""
Per-router routing for the legacy MikroTik helpers.

The legacy helpers open connections through a module-level `router_api()`. We replace that
name (in both legacy modules) with a wrapper that connects to the router selected by
`use_router(router)`. Selection is per thread/request (contextvars): no global router state.
"""
import contextvars
import logging
from contextlib import contextmanager

from . import mikrotik, mikrotik_pppoe
from .router_connection import router_api_for

logger = logging.getLogger(__name__)
_current = contextvars.ContextVar("ba_current_router", default=None)


@contextmanager
def use_router(router):
    token = _current.set(router)
    try:
        yield router
    finally:
        _current.reset(token)


def _wrap(original):
    @contextmanager
    def routed_router_api(*args, **kwargs):
        router = _current.get()
        if router is None:
            logger.warning("Unscoped MikroTik call: using the legacy global router")
            with original(*args, **kwargs) as api:
                yield api
        else:
            with router_api_for(router) as api:
                yield api
    routed_router_api._ba_routed = True
    return routed_router_api


def install():
    for module in (mikrotik, mikrotik_pppoe):
        if not getattr(module.router_api, "_ba_routed", False):
            module.router_api = _wrap(module.router_api)


def resolve_router(customer):
    """The tenant's own usable router for this customer, or None. Never another tenant's."""
    from .models import Router

    if customer.mikrotik_router_id:
        router = customer.mikrotik_router
        if router.tenant_id == customer.tenant_id and router.is_enabled:
            return router
        return None
    candidates = Router.objects.filter(tenant_id=customer.tenant_id, is_enabled=True)
    return (candidates.filter(legacy_router_id=customer.router_id).first()
            or candidates.filter(is_default=True).first())


install()
