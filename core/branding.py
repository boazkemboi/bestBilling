"""Brand context for all templates, read from the resolved tenant."""
from django.conf import settings
from django.templatetags.static import static

from .tenancy import current_tenant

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
    "logo_url": "",
}


PLATFORM_LOGO = "core/images/logo.svg"


def _platform_logo_url():
    """Static URL of the BestAllies logo; falls back to a plain path if the
    static manifest has not been rebuilt yet (never break page rendering)."""
    try:
        return static(PLATFORM_LOGO)
    except ValueError:
        return f"{settings.STATIC_URL}{PLATFORM_LOGO}"


def branding(request):
    brand = dict(DEFAULT_BRAND)
    try:
        tenant = current_tenant(request)
    except Exception:
        tenant = None
    if tenant is not None:
        brand["name"] = tenant.name
        brand["short_name"] = tenant.name.split()[0] if tenant.name else brand["short_name"]
        brand["logo_url"] = getattr(tenant, "logo_url", "")
        if tenant.slug != "bestallies":
            # Other ISPs never inherit BestAllies contact details or tagline.
            brand["tagline"] = f"Internet services by {tenant.name}"
            brand["contact_email"] = tenant.contact_email
            brand["contact_phone"] = tenant.contact_phone
            brand["address"] = ""
    # The BestAllies logo is only used for BestAllies itself (or platform pages with no
    # tenant). Other ISPs keep their own logo or the neutral icon.
    brand["platform_logo_url"] = _platform_logo_url()
    brand["use_platform_logo"] = (tenant is None or tenant.slug == "bestallies") and not brand["logo_url"]
    brand.update(getattr(settings, "BRAND", {}) or {})
    return {"brand": brand}
