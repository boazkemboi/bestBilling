"""
Hotspot helpers for MikroTik. Full replacement for your mikrotik.py.
Connection settings now live in mikrotik_pppoe.py (read from environment variables):
    MIKROTIK_HOST, MIKROTIK_USER, MIKROTIK_PASSWORD, MIKROTIK_PORT
"""
import logging

import routeros_api

from .mikrotik_pppoe import (
    ROUTER_HOST, ROUTER_USER, ROUTER_PASS, ROUTER_PORT, router_api,
)

logger = logging.getLogger(__name__)


# Kept only for backward compatibility with any code that still imports it.
# NOTE: this leaves the connection open; prefer `with router_api() as api:`.
def get_connection():
    try:
        pool = routeros_api.RouterOsApiPool(
            ROUTER_HOST, username=ROUTER_USER, password=ROUTER_PASS,
            port=ROUTER_PORT, plaintext_login=True,
        )
        return pool.get_api()
    except Exception as e:
        logger.error("[MIKROTIK] Connection failed: %s", e)
        return None


def _find_user(users, username):
    found = users.get(name=username)
    return found[0] if found else None


def _kick_hotspot(api, username):
    """Drop the live hotspot session so a disable takes effect immediately."""
    active = api.get_resource("/ip/hotspot/active")
    for session in active.get(user=username):
        active.remove(id=session["id"])


def hotspot_user_exists(username):
    try:
        with router_api() as api:
            return _find_user(api.get_resource("/ip/hotspot/user"), username) is not None
    except Exception as e:
        logger.error("[MIKROTIK] hotspot_user_exists: %s", e)
        return False


def create_user(username, password, profile="default"):
    """Create the hotspot user, or update password/profile and enable if it exists."""
    try:
        with router_api() as api:
            users = api.get_resource("/ip/hotspot/user")
            existing = _find_user(users, username)

            if existing:
                users.set(
                    id=existing["id"],
                    password=str(password),
                    profile=profile,
                    disabled="no",
                )
                logger.info("[MIKROTIK] User %s updated", username)
                return True

            users.add(
                name=str(username),
                password=str(password),
                profile=profile,
                disabled="no",
            )
            logger.info("[MIKROTIK] User %s created", username)
            return True
    except Exception as e:
        logger.error("[MIKROTIK] create_user: %s", e)
        return False


def enable_user(username, router_id=None):
    try:
        with router_api() as api:
            users = api.get_resource("/ip/hotspot/user")
            existing = _find_user(users, username)
            if not existing:
                logger.warning("[MIKROTIK] User %s not found", username)
                return False
            users.set(id=existing["id"], disabled="no")
            logger.info("[MIKROTIK] User %s enabled", username)
            return True
    except Exception as e:
        logger.error("[MIKROTIK] enable_user: %s", e)
        return False


def disable_user(username, router_id=None):
    try:
        with router_api() as api:
            users = api.get_resource("/ip/hotspot/user")
            existing = _find_user(users, username)
            if not existing:
                logger.warning("[MIKROTIK] User %s not found", username)
                return False
            users.set(id=existing["id"], disabled="yes")
            _kick_hotspot(api, username)
            logger.info("[MIKROTIK] User %s disabled", username)
            return True
    except Exception as e:
        logger.error("[MIKROTIK] disable_user: %s", e)
        return False