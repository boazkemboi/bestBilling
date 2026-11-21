from contextlib import nullcontext
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Package, Router
from tenants.models import Tenant, TenantDomain, TenantMembership


HOST_A = "network-a.example.com"
HOST_B = "network-b.example.com"


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class TenantNetworkViewsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.tenant_a = Tenant.objects.create(
            name="Network Alpha",
            slug="network-alpha",
            status="active",
        )
        cls.tenant_b = Tenant.objects.create(
            name="Network Bravo",
            slug="network-bravo",
            status="active",
        )
        TenantDomain.objects.create(
            tenant=cls.tenant_a,
            domain=HOST_A,
            is_primary=True,
            is_verified=True,
        )
        TenantDomain.objects.create(
            tenant=cls.tenant_b,
            domain=HOST_B,
            is_primary=True,
            is_verified=True,
        )
        cls.owner_a = User.objects.create_user("network-owner-a", password="owner-password-123")
        cls.finance_a = User.objects.create_user("network-finance-a", password="finance-password-123")
        TenantMembership.objects.create(tenant=cls.tenant_a, user=cls.owner_a, role="owner")
        TenantMembership.objects.create(tenant=cls.tenant_a, user=cls.finance_a, role="finance")

        cls.router_a = Router.objects.create(
            tenant=cls.tenant_a,
            name="Alpha Router",
            host="10.9.0.1",
            username="api",
            is_default=True,
        )
        cls.router_b = Router.objects.create(
            tenant=cls.tenant_b,
            name="Bravo Router",
            host="10.9.0.2",
            username="api",
            is_default=True,
        )
        Package.objects.create(
            tenant=cls.tenant_a,
            name="Alpha 10M",
            price=500,
            duration=timedelta(days=30),
            speed="10 Mbps",
            mikrotik_profile="alpha-10m",
            service_type="pppoe",
        )
        Package.objects.create(
            tenant=cls.tenant_b,
            name="Bravo 20M",
            price=700,
            duration=timedelta(days=30),
            speed="20 Mbps",
            mikrotik_profile="bravo-20m",
            service_type="pppoe",
        )

    def setUp(self):
        self.client.force_login(self.owner_a)

    def test_hotspot_sessions_are_read_from_the_tenant_router_and_escaped(self):
        api = mock.Mock()
        api.get_resource.return_value.get.return_value = [{
            "user": "<script>alert(1)</script>",
            "address": "10.0.0.5",
            "mac-address": "AA:BB:CC:DD:EE:FF",
            "uptime": "00:12:34",
        }]

        with mock.patch(
            "core.views_network.router_api_for",
            return_value=nullcontext(api),
        ) as router_api_for:
            response = self.client.get(
                "/app/network/online/hotspot/",
                HTTP_HOST=HOST_A,
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertContains(response, "10.0.0.5")
        router_api_for.assert_called_once_with(self.router_a)
        api.get_resource.assert_called_once_with("/ip/hotspot/active")

    def test_other_tenant_router_id_is_not_contacted(self):
        with mock.patch("core.views_network.router_api_for") as router_api_for:
            response = self.client.get(
                f"/app/network/online/pppoe/?router={self.router_b.pk}",
                HTTP_HOST=HOST_A,
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Select an enabled router belonging to this ISP.")
        router_api_for.assert_not_called()

    def test_ip_pools_use_read_only_router_resource(self):
        api = mock.Mock()
        api.get_resource.return_value.get.return_value = [{
            "name": "hotspot-pool",
            "ranges": "10.10.0.10-10.10.0.250",
            "next-pool": "",
        }]

        with mock.patch(
            "core.views_network.router_api_for",
            return_value=nullcontext(api),
        ):
            response = self.client.get("/app/network/ip-pools/", HTTP_HOST=HOST_A)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "hotspot-pool")
        self.assertContains(response, "10.10.0.10-10.10.0.250")
        api.get_resource.assert_called_once_with("/ip/pool")

    def test_ip_pool_creation_validates_ranges_before_router_write(self):
        api = mock.Mock()
        resource = mock.Mock()
        resource.get.return_value = []
        api.get_resource.return_value = resource

        with mock.patch(
            "core.views_network.router_api_for",
            return_value=nullcontext(api),
        ):
            response = self.client.post(
                "/app/network/ip-pools/",
                {
                    "router_id": str(self.router_a.pk),
                    "action": "create",
                    "pool_name": "hotspot-pool",
                    "ranges": "10.10.0.10-10.10.0.250",
                },
                HTTP_HOST=HOST_A,
            )

        self.assertEqual(response.status_code, 302)
        resource.add.assert_called_once_with(
            name="hotspot-pool",
            ranges="10.10.0.10-10.10.0.250",
        )

    def test_invalid_ip_pool_range_never_reaches_router(self):
        api = mock.Mock()
        resource = mock.Mock()
        resource.get.return_value = []
        api.get_resource.return_value = resource

        with mock.patch(
            "core.views_network.router_api_for",
            return_value=nullcontext(api),
        ):
            response = self.client.post(
                "/app/network/ip-pools/",
                {
                    "router_id": str(self.router_a.pk),
                    "action": "create",
                    "pool_name": "bad-pool",
                    "ranges": "10.0.0.20-10.0.0.10",
                },
                HTTP_HOST=HOST_A,
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "start at or before its end")
        resource.add.assert_not_called()

    def test_ip_pool_delete_is_blocked_while_referenced(self):
        api = mock.Mock()
        pool_resource = mock.Mock()
        pool_resource.get.return_value = [{
            ".id": "*1",
            "name": "active-pool",
            "ranges": "10.10.0.10-10.10.0.250",
        }]
        dhcp_resource = mock.Mock()
        dhcp_resource.get.return_value = [{"address-pool": "active-pool"}]
        api.get_resource.side_effect = lambda path: (
            pool_resource if path == "/ip/pool" else dhcp_resource
        )

        with mock.patch(
            "core.views_network.router_api_for",
            return_value=nullcontext(api),
        ):
            response = self.client.post(
                "/app/network/ip-pools/",
                {
                    "router_id": str(self.router_a.pk),
                    "pool_id": "*1",
                    "action": "delete",
                },
                HTTP_HOST=HOST_A,
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "pool is in use")
        pool_resource.remove.assert_not_called()

    def test_router_monitor_displays_latest_saved_connection_test(self):
        Router.objects.filter(pk=self.router_a.pk).update(
            last_test_at=timezone.now(),
            last_test_ok=True,
            last_test_message="Connected. Identity: AlphaRouter",
        )

        response = self.client.get(
            "/app/network/router-monitor/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Connected")
        self.assertContains(response, "AlphaRouter")
        self.assertContains(response, "Test now")

    def test_router_read_failure_is_reported_without_exposing_exception(self):
        with mock.patch(
            "core.views_network.router_api_for",
            side_effect=Exception("sensitive connection details"),
        ):
            response = self.client.get(
                "/app/network/ip-pools/",
                HTTP_HOST=HOST_A,
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Could not read or update router IP pools. Check API connectivity and permissions.",
        )
        self.assertNotContains(response, "sensitive connection details")

    def test_bandwidth_profiles_are_tenant_scoped(self):
        response = self.client.get("/app/network/bandwidth/", HTTP_HOST=HOST_A)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Alpha 10M")
        self.assertContains(response, "10 Mbps")
        self.assertNotContains(response, "Bravo 20M")

    def test_general_settings_save_normalized_currency(self):
        response = self.client.post(
            "/app/settings/",
            {
                "name": "Alpha ISP Updated",
                "legal_name": "Alpha Networks Ltd",
                "contact_email": "billing@example.com",
                "contact_phone": "+254700000000",
                "timezone": "Africa/Nairobi",
                "currency": "kes",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertRedirects(response, "/app/settings/", fetch_redirect_response=False)
        self.tenant_a.refresh_from_db()
        self.assertEqual(self.tenant_a.name, "Alpha ISP Updated")
        self.assertEqual(self.tenant_a.currency, "KES")

    def test_invalid_currency_does_not_update_settings(self):
        response = self.client.post(
            "/app/settings/",
            {
                "name": "Should Not Save",
                "legal_name": "",
                "contact_email": "",
                "contact_phone": "",
                "timezone": "Africa/Nairobi",
                "currency": "K",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "three-letter currency code")
        self.tenant_a.refresh_from_db()
        self.assertEqual(self.tenant_a.name, "Network Alpha")

    def test_finance_member_cannot_open_network_admin_pages(self):
        self.client.force_login(self.finance_a)
        for path in ("/app/settings/", "/app/network/ip-pools/", "/app/network/router-monitor/"):
            with self.subTest(path=path):
                response = self.client.get(path, HTTP_HOST=HOST_A)
                self.assertEqual(response.status_code, 403)

    def test_old_preview_links_redirect_to_implemented_features(self):
        expected = {
            "hotspot-online": "/app/network/online/hotspot/",
            "pppoe-online": "/app/network/online/pppoe/",
            "bandwidth": "/app/network/bandwidth/",
            "ip-pools": "/app/network/ip-pools/",
            "router-monitor": "/app/network/router-monitor/",
            "general-settings": "/app/settings/",
        }
        for feature, path in expected.items():
            with self.subTest(feature=feature):
                response = self.client.get(
                    f"/app/preview/{feature}/",
                    HTTP_HOST=HOST_A,
                )
                self.assertRedirects(
                    response,
                    path,
                    fetch_redirect_response=False,
                )
