"""
Brand context for all templates.

Today it returns BestAllies defaults. When tenants (ISPs) are introduced, only
this function changes: it will read the brand from the request's tenant.
Override any value with a BRAND dict in settings if needed.
"""
from django.conf import settings

DEFAULT_BRAND = {
    "name": "BestAllies Technologies",
    "short_name": "BestAllies",
    "tagline": "Reliable Internet. Simple Payments. Seamless Connectivity.",
    "primary": "#71c6dd",
    "dark": "#2d2d39",
    # Confirmed BestAllies Technologies contact details.
    "contact_email": "bestallies254@gmail.com",
    "contact_phone": "0726 096 491",
    "address": "",
}


def branding(request):
    brand = dict(DEFAULT_BRAND)
    brand.update(getattr(settings, "BRAND", {}) or {})
    return {"brand": brand}
