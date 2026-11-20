from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from core.models import Customer, Package
from tenants.models import Tenant, TenantDomain, TenantMembership


HOST_A = "isp-a.example.com"
HOST_B = "isp-b.example.com"


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class PackageManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        cls.a = Tenant.objects.create(
            name="Alpha ISP",
            slug="alpha",
            status="active",
        )
        cls.b = Tenant.objects.create(
            name="Bravo ISP",
            slug="bravo",
            status="active",
        )

        TenantDomain.objects.create(
            tenant=cls.a,
            domain=HOST_A,
            is_primary=True,
            is_verified=True,
        )
        TenantDomain.objects.create(
            tenant=cls.b,
            domain=HOST_B,
            is_primary=True,
            is_verified=True,
        )

        cls.package_a = Package.objects.create(
            tenant=cls.a,
            name="Alpha Hotspot",
            price=100,
            duration=timedelta(days=30),
            code="ALPHA30",
            service_type="hotspot",
        )
        cls.package_b = Package.objects.create(
            tenant=cls.b,
            name="Bravo Hotspot",
            price=200,
            duration=timedelta(days=30),
            code="BRAVO30",
            service_type="hotspot",
        )

        cls.alice = User.objects.create_user(
            username="alice",
            password="pw-alice-123",
        )
        cls.bob = User.objects.create_user(
            username="bob",
            password="pw-bob-123",
        )
        cls.staff = User.objects.create_user(
            username="staff",
            password="pw-staff-123",
        )

        TenantMembership.objects.create(
            tenant=cls.a,
            user=cls.alice,
            role="owner",
        )
        TenantMembership.objects.create(
            tenant=cls.b,
            user=cls.bob,
            role="admin",
        )
        TenantMembership.objects.create(
            tenant=cls.a,
            user=cls.staff,
            role="staff",
        )

        cls.customer_a = Customer.objects.create(
            tenant=cls.a,
            name="Alpha Subscriber",
            phone="0711000001",
            username="alphauser",
            package=cls.package_a,
        )

    def login_alpha(self):
        self.client.login(username="alice", password="pw-alice-123")

    def login_staff(self):
        self.client.login(username="staff", password="pw-staff-123")

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(
            "/app/packages/",
            HTTP_HOST=HOST_A,
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_package_list_only_shows_current_tenant_packages(self):
        self.login_alpha()

        response = self.client.get(
            "/app/packages/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Alpha Hotspot")
        self.assertNotContains(response, "Bravo Hotspot")

    def test_package_search_is_tenant_scoped(self):
        self.login_alpha()

        response = self.client.get(
            "/app/packages/?q=Bravo",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Bravo Hotspot")

    def test_owner_can_create_package_for_own_tenant(self):
        self.login_alpha()

        response = self.client.post(
            "/app/packages/new/",
            {
                "name": "Alpha PPPoE",
                "price": "500",
                "speed": "10Mbps",
                "duration": "30 00:00:00",
                "code": "ALPHA_PPPOE",
                "service_type": "pppoe",
                "mikrotik_profile": "pppoe-10m",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertRedirects(
            response,
            "/app/packages/",
            status_code=302,
            target_status_code=200,
            fetch_redirect_response=False,
        )

        package = Package.objects.get(
            tenant=self.a,
            code="ALPHA_PPPOE",
        )
        self.assertEqual(package.name, "Alpha PPPoE")
        self.assertEqual(package.service_type, "pppoe")
        self.assertEqual(package.speed, "10Mbps")
        self.assertEqual(package.duration, timedelta(days=30))
        self.assertTrue(package.is_active)

    def test_package_creation_rejects_duplicate_code_within_tenant(self):
        self.login_alpha()

        response = self.client.post(
            "/app/packages/new/",
            {
                "name": "Duplicate Package",
                "price": "150",
                "speed": "5Mbps",
                "duration": "1:00:00",
                "code": "ALPHA30",
                "service_type": "hotspot",
                "mikrotik_profile": "default",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            Package.objects.filter(
                tenant=self.a,
                name="Duplicate Package",
            ).exists()
        )

    def test_same_package_code_is_allowed_in_different_tenants(self):
        package = Package.objects.create(
            tenant=self.a,
            name="Shared Code Package",
            price=50,
            duration=timedelta(hours=1),
            code="SHARED",
        )

        other_package = Package.objects.create(
            tenant=self.b,
            name="Another Shared Code Package",
            price=60,
            duration=timedelta(hours=2),
            code="SHARED",
        )

        self.assertEqual(package.code, other_package.code)
        self.assertNotEqual(package.tenant, other_package.tenant)

    def test_owner_can_edit_own_package(self):
        self.login_alpha()

        response = self.client.post(
            f"/app/packages/{self.package_a.pk}/edit/",
            {
                "name": "Updated Alpha Hotspot",
                "price": "150",
                "speed": "8Mbps",
                "duration": "30 00:00:00",
                "code": "ALPHA30",
                "service_type": "hotspot",
                "mikrotik_profile": "updated-profile",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertRedirects(
            response,
            "/app/packages/",
            status_code=302,
            target_status_code=200,
            fetch_redirect_response=False,
        )

        self.package_a.refresh_from_db()
        self.assertEqual(self.package_a.name, "Updated Alpha Hotspot")
        self.assertEqual(self.package_a.price, 150)
        self.assertEqual(self.package_a.mikrotik_profile, "updated-profile")

    def test_cross_tenant_package_edit_returns_404(self):
        self.login_alpha()

        response = self.client.get(
            f"/app/packages/{self.package_b.pk}/edit/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 404)

    def test_cross_tenant_package_toggle_returns_404(self):
        self.login_alpha()

        response = self.client.post(
            f"/app/packages/{self.package_b.pk}/toggle/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 404)
        self.package_b.refresh_from_db()
        self.assertTrue(self.package_b.is_active)

    def test_owner_can_deactivate_package_without_deleting_it(self):
        self.login_alpha()

        response = self.client.post(
            f"/app/packages/{self.package_a.pk}/toggle/",
            HTTP_HOST=HOST_A,
        )

        self.assertRedirects(
            response,
            "/app/packages/",
            status_code=302,
            target_status_code=200,
            fetch_redirect_response=False,
        )

        self.package_a.refresh_from_db()
        self.customer_a.refresh_from_db()

        self.assertFalse(self.package_a.is_active)
        self.assertTrue(
            Package.objects.filter(pk=self.package_a.pk).exists()
        )
        self.assertEqual(self.customer_a.package_id, self.package_a.pk)

    def test_get_request_cannot_toggle_package(self):
        self.login_alpha()

        response = self.client.get(
            f"/app/packages/{self.package_a.pk}/toggle/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 405)
        self.package_a.refresh_from_db()
        self.assertTrue(self.package_a.is_active)

    def test_staff_can_view_but_cannot_create_packages(self):
        self.login_staff()

        list_response = self.client.get(
            "/app/packages/",
            HTTP_HOST=HOST_A,
        )
        self.assertEqual(list_response.status_code, 200)

        create_response = self.client.get(
            "/app/packages/new/",
            HTTP_HOST=HOST_A,
        )
        self.assertEqual(create_response.status_code, 403)

    def test_staff_cannot_edit_or_toggle_packages(self):
        self.login_staff()

        edit_response = self.client.get(
            f"/app/packages/{self.package_a.pk}/edit/",
            HTTP_HOST=HOST_A,
        )
        toggle_response = self.client.post(
            f"/app/packages/{self.package_a.pk}/toggle/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(edit_response.status_code, 403)
        self.assertEqual(toggle_response.status_code, 403)

        self.package_a.refresh_from_db()
        self.assertTrue(self.package_a.is_active)

    def test_other_tenant_admin_cannot_access_alpha_package(self):
        self.client.login(username="bob", password="pw-bob-123")

        response = self.client.get(
            f"/app/packages/{self.package_a.pk}/edit/",
            HTTP_HOST=HOST_B,
        )

        self.assertEqual(response.status_code, 404)
