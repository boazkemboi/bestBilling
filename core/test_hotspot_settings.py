from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from core.models import HotspotPortalSettings, Package, Router
from tenants.models import Tenant, TenantDomain, TenantMembership


HOST_A = "isp-a.example.com"
HOST_B = "isp-b.example.com"


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class HotspotPortalSettingsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.tenant_a = Tenant.objects.create(
            name="Alpha ISP",
            slug="alpha-hotspot",
            status="active",
        )
        cls.tenant_b = Tenant.objects.create(
            name="Bravo ISP",
            slug="bravo-hotspot",
            status="active",
        )
        TenantDomain.objects.create(
            tenant=cls.tenant_a,
            domain=HOST_A,
            is_primary=True,
            is_verified=True,
        )
        TenantDomain.objects.create(
            tenant=cls.tenant_a,
            domain="pending.isp-a.example.com",
            is_verified=False,
        )
        TenantDomain.objects.create(
            tenant=cls.tenant_b,
            domain=HOST_B,
            is_primary=True,
            is_verified=True,
        )

        cls.router_a = Router.objects.create(
            tenant=cls.tenant_a,
            name="Alpha Router",
            host="192.168.88.1",
            username="api-user",
            is_default=True,
        )
        cls.router_b = Router.objects.create(
            tenant=cls.tenant_b,
            name="Bravo Router",
            host="192.168.88.2",
            username="api-user",
            is_default=True,
        )
        cls.owner = User.objects.create_user("hotspot-owner", password="owner-password-123")
        cls.support = User.objects.create_user("hotspot-support", password="support-password-123")
        TenantMembership.objects.create(
            tenant=cls.tenant_a,
            user=cls.owner,
            role="owner",
        )
        TenantMembership.objects.create(
            tenant=cls.tenant_a,
            user=cls.support,
            role="support",
        )

        cls.package_a = Package.objects.create(
            tenant=cls.tenant_a,
            name="Alpha Daily",
            price=25,
            duration=timedelta(days=1),
            service_type="hotspot",
        )
        Package.objects.create(
            tenant=cls.tenant_a,
            name="Inactive Alpha Plan",
            price=10,
            duration=timedelta(hours=1),
            service_type="hotspot",
            is_active=False,
        )
        Package.objects.create(
            tenant=cls.tenant_a,
            name="Alpha PPPoE",
            price=50,
            duration=timedelta(days=7),
            service_type="pppoe",
        )
        Package.objects.create(
            tenant=cls.tenant_b,
            name="Bravo Daily",
            price=30,
            duration=timedelta(days=1),
            service_type="hotspot",
        )

    def login_owner(self):
        self.client.login(username="hotspot-owner", password="owner-password-123")

    def test_owner_can_save_router_scoped_portal_settings(self):
        self.login_owner()
        response = self.client.post(
            "/app/hotspot/settings/",
            {
                "router": self.router_a.pk,
                "portal_title": "Alpha Guest Wi-Fi",
                "description": "Welcome to Alpha",
                "color_scheme": "teal",
                "card_shape": "rectangle",
                "package_display_mode": "auto",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 302)
        settings = HotspotPortalSettings.objects.get(router=self.router_a)
        self.assertEqual(settings.portal_title, "Alpha Guest Wi-Fi")
        self.assertEqual(settings.color_scheme, "teal")
        self.assertEqual(settings.description, "Welcome to Alpha")

    def test_settings_form_rejects_another_tenants_router(self):
        self.login_owner()
        response = self.client.post(
            "/app/hotspot/settings/",
            {
                "router": self.router_b.pk,
                "portal_title": "Cross-tenant",
                "description": "",
                "color_scheme": "orange",
                "card_shape": "oval",
                "package_display_mode": "auto",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(HotspotPortalSettings.objects.exists())
        self.assertContains(response, "Select a valid choice")

    def test_download_is_mikrotik_compatible_and_tenant_scoped(self):
        settings = HotspotPortalSettings.objects.create(
            router=self.router_a,
            portal_title="Alpha Guest Wi-Fi",
            description="Welcome to Alpha",
            color_scheme="teal",
            card_shape="rectangle",
            package_display_mode="auto",
        )
        self.login_owner()
        response = self.client.get(
            "/app/hotspot/login-page/download/",
            {"router": settings.router_id},
            HTTP_HOST=HOST_A,
        )

        html = response.content.decode("utf-8")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Disposition"], 'attachment; filename="login.html"')
        self.assertIn("Alpha Guest Wi-Fi", html)
        self.assertIn("Alpha Daily", html)
        self.assertNotIn("Inactive Alpha Plan", html)
        self.assertNotIn("Alpha PPPoE", html)
        self.assertNotIn("Bravo Daily", html)
        self.assertIn("$(link-login-only)", html)
        self.assertIn("$(chap-id)", html)
        self.assertNotIn("cdn.tailwindcss.com", html)

    def test_settings_page_shows_verified_walled_garden_domain(self):
        self.login_owner()
        response = self.client.get("/app/hotspot/settings/", HTTP_HOST=HOST_A)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, HOST_A)
        self.assertContains(response, "add action=allow dst-host=isp-a.example.com")
        self.assertContains(response, "Copy terminal commands")
        self.assertContains(response, 'data-copy-command="hotspot-profile-commands"')
        self.assertContains(response, 'data-copy-command="walled-garden-script"')
        self.assertNotContains(response, "pending.isp-a.example.com")
        self.assertNotContains(response, HOST_B)

    def test_support_member_cannot_change_hotspot_settings(self):
        self.client.login(username="hotspot-support", password="support-password-123")
        response = self.client.get("/app/hotspot/settings/", HTTP_HOST=HOST_A)
        self.assertEqual(response.status_code, 403)
