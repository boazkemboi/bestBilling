from contextlib import nullcontext
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from tenants.models import Tenant, TenantDomain, TenantMembership

from .models import Router


HOST = "wireless-isp.example.com"


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class WirelessSettingsViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tenant = Tenant.objects.create(
            name="Wireless ISP",
            slug="wireless-isp",
            status="active",
        )
        TenantDomain.objects.create(
            tenant=cls.tenant,
            domain=HOST,
            is_primary=True,
            is_verified=True,
        )
        User = get_user_model()
        cls.owner = User.objects.create_user("wireless-owner", password="owner-password-123")
        TenantMembership.objects.create(
            tenant=cls.tenant,
            user=cls.owner,
            role="owner",
        )
        cls.router = Router.objects.create(
            tenant=cls.tenant,
            name="WiFi router",
            host="10.30.0.1",
            username="api",
            is_default=True,
        )

    def setUp(self):
        self.client.force_login(self.owner)

    def test_legacy_wireless_ssid_update_targets_selected_router_interface(self):
        api = mock.Mock()
        wifi_resource = mock.Mock()
        wifi_resource.get.side_effect = Exception("unsupported resource")
        legacy_resource = mock.Mock()
        legacy_resource.get.return_value = [{
            ".id": "*1",
            "name": "wlan1",
            "ssid": "Old network",
            "disabled": "false",
            "mode": "ap-bridge",
        }]
        api.get_resource.side_effect = lambda path: (
            wifi_resource if path == "/interface/wifi" else legacy_resource
        )

        with mock.patch(
            "core.views_wireless.router_api_for",
            return_value=nullcontext(api),
        ) as router_api_for:
            response = self.client.post(
                "/app/network/wireless/",
                {
                    "router_id": str(self.router.pk),
                    "interface_id": "*1",
                    "action": "set_ssid",
                    "ssid": "New network",
                },
                HTTP_HOST=HOST,
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response["Location"],
            f"/app/network/wireless/?router={self.router.pk}",
        )
        router_api_for.assert_called_once_with(self.router)
        legacy_resource.set.assert_called_once_with(id="*1", ssid="New network")

    def test_routeros_wifi_profile_ssid_is_not_written_directly(self):
        api = mock.Mock()
        wifi_resource = mock.Mock()
        wifi_resource.get.return_value = [{
            ".id": "*2",
            "name": "wifi1",
            "ssid": "Profile network",
            "disabled": "false",
        }]
        api.get_resource.return_value = wifi_resource

        with mock.patch(
            "core.views_wireless.router_api_for",
            return_value=nullcontext(api),
        ):
            response = self.client.post(
                "/app/network/wireless/",
                {
                    "router_id": str(self.router.pk),
                    "interface_id": "*2",
                    "action": "set_ssid",
                    "ssid": "Unsafe direct change",
                },
                HTTP_HOST=HOST,
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "configuration-profile support")
        wifi_resource.set.assert_not_called()

    def test_other_tenant_router_id_is_rejected(self):
        other_tenant = Tenant.objects.create(
            name="Other Wireless ISP",
            slug="other-wireless-isp",
            status="active",
        )
        other_router = Router.objects.create(
            tenant=other_tenant,
            name="Other router",
            host="10.30.0.2",
            username="api",
        )

        with mock.patch("core.views_wireless.router_api_for") as router_api_for:
            response = self.client.get(
                f"/app/network/wireless/?router={other_router.pk}",
                HTTP_HOST=HOST,
            )

        self.assertEqual(response.status_code, 404)
        router_api_for.assert_not_called()
