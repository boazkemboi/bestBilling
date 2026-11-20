import ipaddress
import re

from django.core.exceptions import ValidationError

_LABEL = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")


def validate_router_host(value):
    """An IP address or a plain hostname. No scheme, port, path or spaces."""
    value = (value or "").strip()
    try:
        ipaddress.ip_address(value)
        return
    except ValueError:
        pass
    if (not value or len(value) > 253 or any(c in value for c in "/:@?#% ")
            or not all(_LABEL.match(p) for p in value.rstrip(".").split("."))):
        raise ValidationError("Enter an IP address or hostname only (no http://, port or path).")


def validate_router_target(host):
    """Block addresses a router must never use (SSRF guard). Checked on save AND on connect."""
    import socket

    host = (host or "").strip()
    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            ips = [ipaddress.ip_address(i[4][0].split("%")[0]) for i in socket.getaddrinfo(host, None)]
        except (socket.gaierror, ValueError, UnicodeError):
            return  # unresolved names are handled at connect time
    for ip in ips:
        if (ip.is_loopback or ip.is_link_local or ip.is_unspecified
                or ip.is_multicast or ip.is_reserved):
            raise ValidationError("This address cannot be used for a router.")
