"""Regression tests: the BestAllies logo must only appear for BestAllies / platform pages,
never for other ISP tenants."""
from types import SimpleNamespace as NS
from unittest.mock import patch
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from core.branding import branding

def ctx(tenant):
    with patch("core.branding.current_tenant", return_value=tenant):
        return branding(RequestFactory().get("/"))["brand"]

class PlatformLogoScope(SimpleTestCase):
    def test_bestallies_gets_logo(self):
        b = ctx(NS(name="BestAllies Technologies", slug="bestallies", logo_url="", contact_email="", contact_phone=""))
        self.assertTrue(b["use_platform_logo"])
    def test_no_tenant_gets_logo(self):
        self.assertTrue(ctx(None)["use_platform_logo"])
    def test_other_isp_never_gets_bestallies_logo(self):
        b = ctx(NS(name="Acme Net", slug="acme", logo_url="", contact_email="a@a", contact_phone="1"))
        self.assertFalse(b["use_platform_logo"])
    def test_tenant_own_logo_wins(self):
        b = ctx(NS(name="BestAllies", slug="bestallies", logo_url="https://x/y.png", contact_email="", contact_phone=""))
        self.assertFalse(b["use_platform_logo"])
    def test_templates_render_logo_only_for_platform(self):
        for tenant, expect in [(None, True), (NS(name="Acme Net", slug="acme", logo_url="", contact_email="a", contact_phone="1"), False)]:
            brand = ctx(tenant)
            nav = render_to_string("partials/public_navbar.html", {"brand": brand, "request": RequestFactory().get("/")})
            side = render_to_string("tenant_app/partials/sidebar.html", {"brand": brand, "tenant": NS(name="T"), "request": RequestFactory().get("/")})
            for html in (nav, side):
                self.assertEqual("core/images/logo" in html, expect, html[:300])
