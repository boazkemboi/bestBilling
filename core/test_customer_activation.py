from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Customer, Package, Payment
from tenants.models import Tenant, TenantDomain, TenantMembership


HOST_A = "isp-a.example.com"
HOST_B = "isp-b.example.com"


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class CustomerActivationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        cls.a = Tenant.objects.create(
            name="Alpha ISP",
            slug="alpha-activation",
            status="active",
        )
        cls.b = Tenant.objects.create(
            name="Bravo ISP",
            slug="bravo-activation",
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
            price=Decimal("125.00"),
            duration=timedelta(days=30),
            service_type="hotspot",
            is_active=True,
        )
        cls.package_b = Package.objects.create(
            tenant=cls.b,
            name="Bravo Hotspot",
            price=Decimal("250.00"),
            duration=timedelta(days=30),
            service_type="hotspot",
            is_active=True,
        )
        cls.pppoe_package = Package.objects.create(
            tenant=cls.a,
            name="Alpha PPPoE",
            price=Decimal("500.00"),
            duration=timedelta(days=30),
            service_type="pppoe",
            is_active=True,
        )

        cls.owner = User.objects.create_user(
            username="activation_owner",
            password="test-password",
        )
        cls.finance = User.objects.create_user(
            username="activation_finance",
            password="test-password",
        )
        cls.support = User.objects.create_user(
            username="activation_support",
            password="test-password",
        )
        cls.outsider = User.objects.create_user(
            username="activation_outsider",
            password="test-password",
        )

        for user, role in (
            (cls.owner, "owner"),
            (cls.finance, "finance"),
            (cls.support, "support"),
        ):
            TenantMembership.objects.create(
                tenant=cls.a,
                user=user,
                role=role,
            )

        TenantMembership.objects.create(
            tenant=cls.b,
            user=cls.outsider,
            role="owner",
        )

        cls.customer = Customer.objects.create(
            tenant=cls.a,
            name="Alpha Subscriber",
            phone="0711000099",
            username="alpha-activation-user",
            service_type="hotspot",
            is_active=False,
        )
        cls.other_customer = Customer.objects.create(
            tenant=cls.b,
            name="Bravo Subscriber",
            phone="0722000099",
            username="bravo-activation-user",
            service_type="hotspot",
            is_active=False,
        )

    def activation_url(self, customer=None):
        customer = customer or self.customer
        return f"/app/customers/{customer.pk}/activate/"

    def login_as(self, user):
        self.client.force_login(user)

    @patch("core.views_customers.sync_customer_to_router", return_value=True)
    def test_owner_manual_activation_records_payment_and_activates_customer(
        self, sync_router
    ):
        self.login_as(self.owner)

        response = self.client.post(
            self.activation_url(),
            {
                "package": self.package_a.pk,
                "payment_method": "cash",
                "payment_reference": "CASH-RECEIPT-001",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(
        response.status_code,
            302,
            (
            f"Form errors: {response.context['form'].errors}"
            if response.context and "form" in response.context
            else response.content.decode()[:2000]
             ),
    )

        self.customer.refresh_from_db()
        payment = Payment.objects.get(customer=self.customer)

        self.assertTrue(self.customer.is_active)
        self.assertEqual(self.customer.package, self.package_a)
        self.assertIsNotNone(self.customer.expiry_date)

        self.assertEqual(payment.tenant, self.a)
        self.assertEqual(payment.package, self.package_a)
        self.assertEqual(payment.amount, Decimal("125.00"))
        self.assertEqual(payment.payment_method, "cash")
        self.assertEqual(payment.payment_reference, "CASH-RECEIPT-001")
        self.assertEqual(payment.status, "completed")
        self.assertEqual(payment.router_sync_status, "succeeded")
        self.assertFalse(payment.mpesa_code)
        sync_router.assert_called_once()

    @patch("core.views_customers.sync_customer_to_router", return_value=False)
    def test_router_sync_failure_does_not_undo_payment_or_activation(
        self, sync_router
    ):
        self.login_as(self.finance)

        response = self.client.post(
            self.activation_url(),
            {
                "package": self.package_a.pk,
                "payment_method": "bank",
                "payment_reference": "BANK-REF-002",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 302)

        self.customer.refresh_from_db()
        payment = Payment.objects.get(customer=self.customer)

        self.assertTrue(self.customer.is_active)
        self.assertEqual(payment.status, "completed")
        self.assertEqual(payment.payment_method, "bank")
        self.assertEqual(payment.router_sync_status, "failed")
        self.assertEqual(payment.payment_reference, "BANK-REF-002")
        sync_router.assert_called_once()

    @patch("core.views_customers.sync_customer_to_router", return_value=True)
    def test_package_from_another_tenant_is_rejected(self, sync_router):
        self.login_as(self.owner)

        response = self.client.post(
            self.activation_url(),
            {
                "package": self.package_b.pk,
                "payment_method": "other",
                "payment_reference": "OTHER-REF-003",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Payment.objects.filter(customer=self.customer).count(), 0)

        self.customer.refresh_from_db()
        self.assertFalse(self.customer.is_active)
        sync_router.assert_not_called()

    @patch("core.views_customers.sync_customer_to_router")
    def test_support_role_cannot_activate_subscriber(self, sync_router):
        self.login_as(self.support)

        response = self.client.post(
            self.activation_url(),
            {
                "package": self.package_a.pk,
                "payment_method": "cash",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(Payment.objects.filter(customer=self.customer).count(), 0)
        sync_router.assert_not_called()

    @patch("core.views_customers.sync_customer_to_router")
    def test_customer_from_another_tenant_is_not_accessible(
        self, sync_router
    ):
        self.login_as(self.owner)

        response = self.client.get(
            self.activation_url(self.other_customer),
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 404)
        sync_router.assert_not_called()

    @patch("core.views_customers.sync_customer_to_router")
    def test_package_for_different_service_type_is_rejected(
        self, sync_router
    ):
        self.login_as(self.owner)

        response = self.client.post(
            self.activation_url(),
            {
                "package": self.pppoe_package.pk,
                "payment_method": "other",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Payment.objects.filter(customer=self.customer).count(), 0)

        self.customer.refresh_from_db()
        self.assertFalse(self.customer.is_active)
        sync_router.assert_not_called()
