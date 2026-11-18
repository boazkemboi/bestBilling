"""
PPPoE helpers for MikroTik (RouterOS API) — /ppp/secret + /ppp/active.

Put this next to mikrotik.py. Credentials come from environment variables so
they are not committed to git:
    MIKROTIK_HOST, MIKROTIK_USER, MIKROTIK_PASSWORD, MIKROTIK_PORT
"""
import logging
import os
from contextlib import contextmanager

import routeros_api

logger = logging.getLogger(__name__)
"""
ROUTER_HOST = os.environ.get("MIKROTIK_HOST", "10.10.10.2")
ROUTER_USER = os.environ.get("MIKROTIK_USER", "admin")
ROUTER_PASS = os.environ.get("MIKROTIK_PASSWORD", "11227711")
ROUTER_PORT = int(os.environ.get("MIKROTIK_PORT", "8728"))
"""
ROUTER_HOST = os.getenv("MIKROTIK_HOST", "10.10.10.2")
ROUTER_USER = os.getenv("MIKROTIK_USER", "admin")
ROUTER_PASS = os.getenv("MIKROTIK_PASSWORD", "11227711")
ROUTER_PORT = int(os.getenv("MIKROTIK_PORT", "8728"))

@contextmanager
def router_api():
    """Open a connection and ALWAYS close it (your get_connection() never closes the pool)."""
    pool = routeros_api.RouterOsApiPool(
        ROUTER_HOST,
        username=ROUTER_USER,
        password=ROUTER_PASS,
        port=ROUTER_PORT,
        plaintext_login=True,
    )
    try:
        yield pool.get_api()
    finally:
        pool.disconnect()


def _find_secret(api, username):
    secrets = api.get_resource("/ppp/secret")
    found = secrets.get(name=username)
    return secrets, (found[0] if found else None)


def _kick(api, username):
    """Drop the live PPPoE session so profile/disable changes apply immediately."""
    active = api.get_resource("/ppp/active")
    for session in active.get(name=username):
        active.remove(id=session["id"])


def pppoe_upsert(username, password, profile="default", comment=""):
    """Create the secret, or update + enable it if it exists. Returns True/False."""
    try:
        with router_api() as api:
            secrets, existing = _find_secret(api, username)

            if existing is None:
                secrets.add(
                    name=str(username),
                    password=str(password),
                    service="pppoe",
                    profile=profile,
                    disabled="no",
                    comment=comment,
                )
                logger.info("[PPPOE] created %s (%s)", username, profile)
                return True

            needs_kick = (
                existing.get("profile") != profile
                or existing.get("disabled") in ("true", "yes")
            )
            secrets.set(
                id=existing["id"],
                password=str(password),
                service="pppoe",
                profile=profile,
                disabled="no",
                comment=comment,
            )
            # Only drop the session when something changed, so a renewal
            # doesn't disconnect a customer who is online and still valid.
            if needs_kick:
                _kick(api, username)
            logger.info("[PPPOE] updated %s (%s)", username, profile)
            return True
    except Exception as e:
        logger.error("[PPPOE] upsert failed for %s: %s", username, e)
        return False


def pppoe_disable(username):
    """Disable the secret and kick any active session."""
    try:
        with router_api() as api:
            secrets, existing = _find_secret(api, username)
            if existing is None:
                logger.warning("[PPPOE] %s not found on router", username)
                return False
            secrets.set(id=existing["id"], disabled="yes")
            _kick(api, username)
            logger.info("[PPPOE] disabled %s", username)
            return True
    except Exception as e:
        logger.error("[PPPOE] disable failed for %s: %s", username, e)
        return False


def pppoe_remove(username):
    try:
        with router_api() as api:
            secrets, existing = _find_secret(api, username)
            if existing is None:
                return True
            _kick(api, username)
            secrets.remove(id=existing["id"])
            return True
    except Exception as e:
        logger.error("[PPPOE] remove failed for %s: %s", username, e)
        return False


def pppoe_is_online(username):
    try:
        with router_api() as api:
            return len(api.get_resource("/ppp/active").get(name=username)) > 0
    except Exception as e:
        logger.error("[PPPOE] online check failed for %s: %s", username, e)
        return False


def pppoe_active_sessions():
    """All live sessions: name, address, caller-id (MAC), uptime."""
    try:
        with router_api() as api:
            return api.get_resource("/ppp/active").get()
    except Exception as e:
        logger.error("[PPPOE] active list failed: %s", e)
        return []