from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from core.models import Customer, Package, Payment
from tenants.models import Tenant, TenantDomain, TenantMembership


HOST_A = "isp-a.example.com"
HOST_B = "isp-b.example.com"


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class PaymentManagementTests(TestCase):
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
            tenant=cls.a,
            user=cls.alice,
            role="owner",
        )
        TenantMembership.objects.create(
            tenant=cls.b,
            user=cls.bob,
            role="admin",
        )

        cls.customer_a = Customer.objects.create(
            tenant=cls.a,
            name="Alpha Subscriber",
            phone="0711000001",
            username="alphauser",
            account_number="ALPHA001",
            service_type="hotspot",
        )
        cls.customer_b = Customer.objects.create(
            tenant=cls.b,
            name="Bravo Subscriber",
            phone="0722000002",
            username="bravouser",
            account_number="BRAVO001",
            service_type="hotspot",
        )

        cls.payment_a = Payment.objects.create(
            tenant=cls.a,
            customer=cls.customer_a,
            package=cls.package_a,
            amount=100,
            mpesa_code="ALPHA12345",
            checkout_request_id="ALPHA-CHECKOUT-001",
            status="completed",
            router_sync_status="succeeded",
        )
        cls.payment_b = Payment.objects.create(
            tenant=cls.b,
            customer=cls.customer_b,
            package=cls.package_b,
            amount=200,
            mpesa_code="BRAVO12345",
            checkout_request_id="BRAVO-CHECKOUT-001",
            status="completed",
        )

    def login_alpha(self):
        self.client.login(username="alice", password="pw-alice-123")

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(
            "/app/payments/",
            HTTP_HOST=HOST_A,
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_alpha_payment_list_never_shows_bravo_records(self):
        self.login_alpha()

        response = self.client.get(
            "/app/payments/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ALPHA12345")
        self.assertNotContains(response, "BRAVO12345")
        self.assertNotContains(response, "Bravo Subscriber")

    def test_alpha_can_view_own_payment_detail(self):
        self.login_alpha()

        response = self.client.get(
            f"/app/payments/{self.payment_a.pk}/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ALPHA12345")
        self.assertContains(response, "Alpha Subscriber")

    def test_alpha_cannot_view_bravo_payment_by_id(self):
        self.login_alpha()

        response = self.client.get(
            f"/app/payments/{self.payment_b.pk}/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 404)

    def test_search_matches_receipt_and_is_tenant_scoped(self):
        self.login_alpha()

        response = self.client.get(
            "/app/payments/?q=BRAVO12345",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["total_payments"], 0)
        self.assertEqual(response.context["payments"].object_list.count(), 0)
        self.assertNotContains(response, "Bravo Subscriber")

        response = self.client.get(
            "/app/payments/?q=ALPHA12345",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ALPHA12345")

    def test_status_filter_returns_only_matching_status(self):
        Payment.objects.create(
            tenant=self.a,
            customer=self.customer_a,
            package=self.package_a,
            amount=50,
            status="pending",
        )
        self.login_alpha()

        response = self.client.get(
            "/app/payments/?status=pending",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Pending")
        self.assertNotContains(response, "ALPHA12345")

    def test_service_filter_returns_only_matching_service(self):
        pppoe_customer = Customer.objects.create(
            tenant=self.a,
            name="Alpha PPPoE Subscriber",
            phone="0711000003",
            username="alphapppoe",
            service_type="pppoe",
        )
        Payment.objects.create(
            tenant=self.a,
            customer=pppoe_customer,
            amount=75,
            status="completed",
        )

        self.login_alpha()

        response = self.client.get(
            "/app/payments/?service_type=pppoe",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Alpha PPPoE Subscriber")
        self.assertNotContains(response, "Alpha Subscriber")

    def test_router_sync_filter_works(self):
        self.login_alpha()

        response = self.client.get(
            "/app/payments/?router_sync_status=succeeded",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ALPHA12345")

    def test_invalid_filters_do_not_expose_other_tenant_data(self):
        self.login_alpha()

        response = self.client.get(
            "/app/payments/?status=invalid&service_type=invalid",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ALPHA12345")
        self.assertNotContains(response, "BRAVO12345")

    def test_non_member_cannot_access_payment_list(self):
        self.client.login(username="bob", password="pw-bob-123")

        response = self.client.get(
            "/app/payments/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 403)

    def test_platform_tenant_payments_are_not_in_subscriber_payment_list(self):
        self.login_alpha()

        response = self.client.get(
            "/app/payments/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ALPHA12345")
        self.assertNotContains(response, "TenantPayment")
