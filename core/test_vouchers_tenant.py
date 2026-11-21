import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from core.models import Customer, Package, Router, TenantVoucher
from core.voucher_services import issue_voucher_batch
from tenants.models import Tenant, TenantDomain, TenantMembership


HOST_A = "voucher-a.example.com"
HOST_B = "voucher-b.example.com"


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class TenantVoucherTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.tenant_a = Tenant.objects.create(
            name="Voucher Alpha",
            slug="voucher-alpha",
            status="active",
        )
        cls.tenant_b = Tenant.objects.create(
            name="Voucher Bravo",
            slug="voucher-bravo",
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
        cls.owner_a = User.objects.create_user("voucher-owner-a", password="owner-password-123")
        cls.finance_a = User.objects.create_user("voucher-finance-a", password="finance-password-123")
        cls.support_a = User.objects.create_user("voucher-support-a", password="support-password-123")
        TenantMembership.objects.create(tenant=cls.tenant_a, user=cls.owner_a, role="owner")
        TenantMembership.objects.create(tenant=cls.tenant_a, user=cls.finance_a, role="finance")
        TenantMembership.objects.create(tenant=cls.tenant_a, user=cls.support_a, role="support")

        cls.router_a = Router.objects.create(
            tenant=cls.tenant_a,
            name="Voucher Alpha Router",
            host="10.20.0.1",
            username="api",
            is_default=True,
        )
        cls.router_b = Router.objects.create(
            tenant=cls.tenant_b,
            name="Voucher Bravo Router",
            host="10.20.0.2",
            username="api",
            is_default=True,
        )
        cls.package_a = Package.objects.create(
            tenant=cls.tenant_a,
            name="Voucher Daily",
            price=25,
            duration=timedelta(days=1),
            service_type="hotspot",
        )
        cls.package_b = Package.objects.create(
            tenant=cls.tenant_b,
            name="Bravo Voucher",
            price=30,
            duration=timedelta(days=1),
            service_type="hotspot",
        )

    def setUp(self):
        self.client.force_login(self.owner_a)

    def make_batch(self, tenant=None, package=None, router=None, quantity=1):
        return issue_voucher_batch(
            tenant=tenant or self.tenant_a,
            package=package or self.package_a,
            router=router or self.router_a,
            batch_name="Counter batch",
            quantity=quantity,
            expiry_days=30,
            created_by=self.owner_a,
        )

    def test_batch_codes_are_shown_once_and_only_hashes_are_stored(self):
        response = self.client.post(
            "/app/vouchers/",
            {
                "batch_name": "Shop counter",
                "package": self.package_a.pk,
                "router": self.router_a.pk,
                "quantity": 2,
                "expiry_days": 30,
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        codes = response.context["issued_codes"]
        self.assertEqual(len(codes), 2)
        vouchers = list(
            TenantVoucher.objects.filter(tenant=self.tenant_a).order_by("pk")
        )
        self.assertEqual(len(vouchers), 2)
        for code, voucher in zip(codes, vouchers):
            self.assertNotEqual(voucher.code_hash, code)
            self.assertNotIn(code, voucher.code_hash)
            self.assertEqual(voucher.code_suffix, code[-4:])

    @mock.patch("core.voucher_services.sync_customer_to_router", return_value=True)
    def test_redemption_is_tenant_scoped_idempotent_and_does_not_extend_twice(self, sync_router):
        _, codes, _ = self.make_batch()
        code = codes[0]
        payload = json.dumps({"voucher_code": code})

        first = self.client.post(
            "/api/redeem-voucher/",
            data=payload,
            content_type="application/json",
            HTTP_HOST=HOST_A,
        )
        self.assertEqual(first.status_code, 200)
        first_data = first.json()
        self.assertEqual(first_data["status"], "success")
        customer = Customer.objects.get(tenant=self.tenant_a, username=first_data["username"])
        first_expiry = customer.expiry_date

        replay = self.client.post(
            "/api/redeem-voucher/",
            data=payload,
            content_type="application/json",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json()["username"], first_data["username"])
        customer.refresh_from_db()
        self.assertEqual(customer.expiry_date, first_expiry)
        voucher = TenantVoucher.objects.get(tenant=self.tenant_a)
        self.assertEqual(voucher.status, "redeemed")
        self.assertEqual(voucher.customer_id, customer.pk)
        self.assertEqual(voucher.router_sync_status, "succeeded")
        self.assertEqual(sync_router.call_count, 2)

        other_tenant_attempt = self.client.post(
            "/api/redeem-voucher/",
            data=payload,
            content_type="application/json",
            HTTP_HOST=HOST_B,
        )
        self.assertEqual(other_tenant_attempt.status_code, 404)
        self.assertEqual(Customer.objects.filter(tenant=self.tenant_b).count(), 0)

    @mock.patch("core.voucher_services.sync_customer_to_router", return_value=True)
    def test_refill_requires_unused_code_and_same_tenant_router(self, sync_router):
        _, codes, _ = self.make_batch()
        customer = Customer.objects.create(
            tenant=self.tenant_a,
            phone="+254700000000",
            username="existing-hotspot",
            password="initial-pass",
            service_type="hotspot",
            mikrotik_router=self.router_a,
            router_id=2,
        )
        response = self.client.post(
            "/app/vouchers/refill/",
            {
                "customer": customer.pk,
                "voucher_code": codes[0],
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 302)
        customer.refresh_from_db()
        self.assertTrue(customer.is_active)
        voucher = TenantVoucher.objects.get(tenant=self.tenant_a)
        self.assertEqual(voucher.customer_id, customer.pk)
        self.assertEqual(sync_router.call_count, 1)

    def test_refill_rejects_customer_on_another_router(self):
        other_router = Router.objects.create(
            tenant=self.tenant_a,
            name="Secondary router",
            host="10.20.0.3",
            username="api",
        )
        _, codes, _ = self.make_batch()
        customer = Customer.objects.create(
            tenant=self.tenant_a,
            phone="+254711111111",
            username="other-router-customer",
            password="initial-pass",
            service_type="hotspot",
            mikrotik_router=other_router,
            router_id=3,
        )

        with mock.patch("core.voucher_services.sync_customer_to_router") as sync_router:
            response = self.client.post(
                "/app/vouchers/refill/",
                {
                    "customer": customer.pk,
                    "voucher_code": codes[0],
                },
                HTTP_HOST=HOST_A,
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "same enabled router")
        self.assertEqual(TenantVoucher.objects.get(tenant=self.tenant_a).status, "unused")
        sync_router.assert_not_called()

    def test_voucher_management_roles_and_captive_portal_cors(self):
        self.client.force_login(self.support_a)
        response = self.client.get("/app/vouchers/", HTTP_HOST=HOST_A)
        self.assertEqual(response.status_code, 403)

        preflight = self.client.options("/api/redeem-voucher/", HTTP_HOST=HOST_A)
        self.assertEqual(preflight.status_code, 204)
        self.assertEqual(preflight["Access-Control-Allow-Origin"], "*")
