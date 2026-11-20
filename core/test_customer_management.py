from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from core.models import Customer, Package
from tenants.models import Tenant, TenantDomain, TenantMembership


HOST_A = "isp-a.example.com"
HOST_B = "isp-b.example.com"


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class CustomerManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        cls.a = Tenant.objects.create(
            name="Alpha ISP",
            slug="alpha",
            status="active",
            contact_email="",
        )
        cls.b = Tenant.objects.create(
            name="Bravo ISP",
            slug="bravo",
            status="active",
        )

        TenantDomain.objects.create(
            tenant=cls.a, domain=HOST_A,
            is_primary=True, is_verified=True,
        )
        TenantDomain.objects.create(
            tenant=cls.b, domain=HOST_B,
            is_primary=True, is_verified=True,
        )

        cls.package_a = Package.objects.create(
            tenant=cls.a,
            name="Alpha Hotspot",
            price=100,
            duration=timedelta(days=30),
            service_type="hotspot",
        )
        cls.package_b = Package.objects.create(
            tenant=cls.b,
            name="Bravo Hotspot",
            price=200,
            duration=timedelta(days=30),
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

        TenantMembership.objects.create(
            tenant=cls.a, user=cls.alice, role="owner",
        )
        TenantMembership.objects.create(
            tenant=cls.b, user=cls.bob, role="admin",
        )

        cls.customer_a = Customer.objects.create(
            tenant=cls.a,
            name="Alpha Subscriber",
            phone="0711000001",
            username="alphauser",
        )
        cls.customer_b = Customer.objects.create(
            tenant=cls.b,
            name="Bravo Subscriber",
            phone="0722000002",
            username="bravouser",
        )

    def login_alpha(self):
        self.client.login(username="alice", password="pw-alice-123")

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(
            "/app/customers/",
            HTTP_HOST=HOST_A,
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_alpha_customer_list_never_shows_bravo_records(self):
        self.login_alpha()

        response = self.client.get(
            "/app/customers/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Alpha Subscriber")
        self.assertNotContains(response, "Bravo Subscriber")

    def test_search_is_limited_to_current_tenant(self):
        self.login_alpha()

        response = self.client.get(
            "/app/customers/?q=Bravo",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Bravo Subscriber")

    def test_alpha_can_register_customer_with_own_package(self):
        self.login_alpha()

        response = self.client.post(
            "/app/customers/new/",
            {
                "name": "New Alpha Customer",
                "phone": "0711000003",
                "username": "newalpha",
                "password": "secure1234",
                "account_number": "ALPHA003",
                "service_type": "hotspot",
                "package": str(self.package_a.pk),
                "mac_address": "",
                "ip_address": "",
                "router_id": "2",
                "pppoe_username": "",
                "pppoe_password": "",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertRedirects(
            response,
            "/app/customers/",
            status_code=302,
            target_status_code=200,
            fetch_redirect_response=False,
        )

        customer = Customer.objects.get(
            tenant=self.a,
            username="newalpha",
        )
        self.assertEqual(customer.package, self.package_a)
        self.assertFalse(customer.is_active)
        self.assertIsNone(customer.expiry_date)

    def test_foreign_tenant_package_is_rejected(self):
        self.login_alpha()
        original_count = Customer.objects.filter(tenant=self.a).count()

        response = self.client.post(
            "/app/customers/new/",
            {
                "name": "Invalid Customer",
                "phone": "0711000004",
                "username": "invalidcustomer",
                "password": "secure1234",
                "account_number": "",
                "service_type": "hotspot",
                "package": str(self.package_b.pk),
                "mac_address": "",
                "ip_address": "",
                "router_id": "2",
                "pppoe_username": "",
                "pppoe_password": "",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            Customer.objects.filter(tenant=self.a).count(),
            original_count,
        )

    def test_duplicate_username_is_rejected_within_tenant(self):
        self.login_alpha()

        response = self.client.post(
            "/app/customers/new/",
            {
                "name": "Duplicate",
                "phone": "0711000005",
                "username": "alphauser",
                "password": "secure1234",
                "account_number": "",
                "service_type": "hotspot",
                "package": str(self.package_a.pk),
                "mac_address": "",
                "ip_address": "",
                "router_id": "2",
                "pppoe_username": "",
                "pppoe_password": "",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            Customer.objects.filter(tenant=self.a, username="alphauser").count(),
            1,
        )


    def test_alpha_can_view_own_customer_detail(self):
        self.login_alpha()

        response = self.client.get(
            f"/app/customers/{self.customer_a.pk}/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Alpha Subscriber")
        self.assertNotContains(response, "password")

    def test_alpha_cannot_view_bravo_customer_detail(self):
        self.login_alpha()

        response = self.client.get(
            f"/app/customers/{self.customer_b.pk}/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 404)

    def test_alpha_can_edit_own_customer(self):
        self.login_alpha()
        original_password = self.customer_a.password

        response = self.client.post(
            f"/app/customers/{self.customer_a.pk}/edit/",
            {
                "name": "Updated Alpha Subscriber",
                "phone": "0711999999",
                "username": "alphauser",
                "account_number": "",
                "service_type": "hotspot",
                "package": str(self.package_a.pk),
                "mac_address": "",
                "ip_address": "",
                "router_id": "2",
                "pppoe_username": "",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertRedirects(
            response,
            f"/app/customers/{self.customer_a.pk}/",
            status_code=302,
            target_status_code=200,
            fetch_redirect_response=False,
        )

        self.customer_a.refresh_from_db()
        self.assertEqual(self.customer_a.name, "Updated Alpha Subscriber")
        self.assertEqual(self.customer_a.phone, "0711999999")
        self.assertEqual(self.customer_a.password, original_password)
        self.assertFalse(self.customer_a.is_active)

    def test_alpha_cannot_edit_bravo_customer(self):
        self.login_alpha()

        response = self.client.post(
            f"/app/customers/{self.customer_b.pk}/edit/",
            {
                "name": "Tampered Subscriber",
                "phone": "0700000000",
                "username": "bravouser",
                "account_number": "",
                "service_type": "hotspot",
                "package": "",
                "mac_address": "",
                "ip_address": "",
                "router_id": "2",
                "pppoe_username": "",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 404)
        self.customer_b.refresh_from_db()
        self.assertEqual(self.customer_b.name, "Bravo Subscriber")

    def test_customer_edit_rejects_foreign_tenant_package(self):
        self.login_alpha()

        response = self.client.post(
            f"/app/customers/{self.customer_a.pk}/edit/",
            {
                "name": "Invalid Package Assignment",
                "phone": "0711000001",
                "username": "alphauser",
                "account_number": "",
                "service_type": "hotspot",
                "package": str(self.package_b.pk),
                "mac_address": "",
                "ip_address": "",
                "router_id": "2",
                "pppoe_username": "",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.customer_a.refresh_from_db()
        self.assertEqual(self.customer_a.package, None)
        self.assertEqual(self.customer_a.name, "Alpha Subscriber")
