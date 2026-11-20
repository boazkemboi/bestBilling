"""Per-router RouterOS API connection. No global state, no secrets in messages or logs."""
import logging
from contextlib import contextmanager

import routeros_api
from django.core.exceptions import ValidationError
from django.utils import timezone

from .router_validators import validate_router_target

logger = logging.getLogger(__name__)
GENERIC_FAILURE = "Could not connect or authenticate."


class RouterConnectionError(Exception):
    """Message is always safe to show to a user."""


@contextmanager
def router_api_for(router):
    if not router.is_enabled:
        raise RouterConnectionError("This router is disabled.")
    try:
        validate_router_target(router.host)
    except ValidationError:
        raise RouterConnectionError("This router address is not allowed.") from None
    try:
        password = router.get_password()
    except Exception:
        raise RouterConnectionError("Stored credentials could not be read.") from None

    pool = routeros_api.RouterOsApiPool(
        router.host, username=router.username, password=password,
        port=router.api_port, plaintext_login=True, use_ssl=router.use_ssl,
        ssl_verify=False, ssl_verify_hostname=False,  # routers typically use self-signed certs
    )
    try:
        api = pool.get_api()
    except Exception:
        logger.warning("Router %s: connection failed", router.pk)  # never log exception text
        raise RouterConnectionError(GENERIC_FAILURE) from None
    try:
        yield api
    finally:
        try:
            pool.disconnect()
        except Exception:
            pass


def test_router_connection(router):
    """Connect, read the identity, record the sanitized outcome. Returns (ok, message)."""
    from .models import Router

    try:
        with router_api_for(router) as api:
            rows = api.get_resource("/system/identity").get()
            name = (rows[0].get("name", "") if rows else "")[:60]
        ok, message = True, f"Connected. Identity: {name}"
    except RouterConnectionError as exc:
        ok, message = False, str(exc)
    except Exception:
        ok, message = False, GENERIC_FAILURE
    Router.objects.filter(pk=router.pk).update(
        last_test_at=timezone.now(), last_test_ok=ok, last_test_message=message[:200])
    return ok, message
