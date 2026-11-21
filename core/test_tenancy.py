from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Customer, Package, Payment
from tenants.models import Tenant, TenantDomain, TenantMembership

HOST_A, HOST_B = "isp-a.example.com", "isp-b.example.com"


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class TenantIsolationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        U = get_user_model()
        cls.a = Tenant.objects.create(name="Alpha ISP", slug="alpha", status="active", contact_email="")
        cls.b = Tenant.objects.create(name="Bravo ISP", slug="bravo", status="active")
        TenantDomain.objects.create(tenant=cls.a, domain=HOST_A, is_primary=True, is_verified=True)
        TenantDomain.objects.create(tenant=cls.b, domain=HOST_B, is_primary=True, is_verified=True)
        TenantDomain.objects.create(tenant=cls.a, domain="unverified.example.com", is_verified=False)
        TenantDomain.objects.create(tenant=cls.a, domain="admin.bestallies.top", is_verified=True)
        for tenant, name in ((cls.a, "AlphaWifi"), (cls.b, "BravoWifi")):
            Package.objects.create(tenant=tenant, name=name, price=10,
                                   duration=timedelta(days=1), service_type="hotspot")
        cls.alice = U.objects.create_user("alice", password="pw-alice-123")
        cls.bob = U.objects.create_user("bob", password="pw-bob-123")
        cls.root = U.objects.create_superuser("root", "root@example.com", "pw-root-123")
        TenantMembership.objects.create(tenant=cls.a, user=cls.alice, role="owner")
        TenantMembership.objects.create(tenant=cls.b, user=cls.bob, role="admin")

    def test_public_packages_are_tenant_scoped(self):
        ra = self.client.get("/packages/", HTTP_HOST=HOST_A)
        self.assertRedirects(ra, "/login/", fetch_redirect_response=False)
        rb = self.client.get("/packages/", HTTP_HOST=HOST_B)
        self.assertRedirects(rb, "/login/", fetch_redirect_response=False)

    def test_unverified_and_unknown_hosts_show_nothing(self):
        for host in ("unverified.example.com", "nobody.example.com"):
            r = self.client.get("/packages/", HTTP_HOST=host)
            self.assertEqual(r.status_code, 200)
            self.assertNotContains(r, "AlphaWifi"); self.assertNotContains(r, "BravoWifi")

    @override_settings(TENANT_BASE_DOMAIN="bestallies.top")
    def test_bestallies_host_routing(self):
        root = self.client.get("/", HTTP_HOST="bestallies.top")
        www = self.client.get("/", HTTP_HOST="www.bestallies.top")
        self.assertEqual(root.status_code, 200)
        self.assertEqual(www.status_code, 200)

        tenant = self.client.get("/", HTTP_HOST=HOST_A)
        self.assertRedirects(tenant, "/login/", fetch_redirect_response=False)

        reserved = self.client.get("/", HTTP_HOST="admin.bestallies.top")
        unknown = self.client.get("/", HTTP_HOST="missing.bestallies.top")
        self.assertEqual(reserved.status_code, 404)
        self.assertContains(reserved, "Tenant not found", status_code=404)
        self.assertEqual(unknown.status_code, 404)
        self.assertContains(unknown, "Tenant not found", status_code=404)

    @override_settings(TENANT_BASE_DOMAIN="bestallies.top")
    def test_tenant_public_marketing_routes_redirect_to_login(self):
        for path in ("/packages/", "/services/", "/about/", "/contact/"):
            response = self.client.get(path, HTTP_HOST=HOST_A)
            self.assertRedirects(response, "/login/", fetch_redirect_response=False)

    def test_other_tenant_pages_have_no_bestallies_content(self):
        for path in ("/", "/about/", "/services/", "/contact/"):
            r = self.client.get(path, HTTP_HOST=HOST_B)
            self.assertIn(r.status_code, (302, 200), path)
            if r.status_code == 302:
                self.assertEqual(r["Location"], "/login/")

    def test_anonymous_redirected_to_login(self):
        r = self.client.get("/app/", HTTP_HOST=HOST_A)
        self.assertEqual(r.status_code, 302); self.assertIn("/login/", r["Location"])

    def test_member_access_is_limited_to_own_tenant(self):
        self.client.login(username="alice", password="pw-alice-123")
        self.assertEqual(self.client.get("/app/", HTTP_HOST=HOST_A).status_code, 200)
        self.assertEqual(self.client.get("/app/", HTTP_HOST=HOST_B).status_code, 403)

    def test_dashboard_today_income_only_counts_completed_payments_for_tenant(self):
        now = timezone.now()
        customer_a = Customer.objects.create(
            tenant=self.a,
            username="income-a",
            phone="254700000011",
        )
        customer_b = Customer.objects.create(
            tenant=self.b,
            username="income-b",
            phone="254700000012",
        )
        Payment.objects.create(
            tenant=self.a,
            customer=customer_a,
            amount=Decimal("12.50"),
            status="completed",
            completed_at=now,
        )
        Payment.objects.create(
            tenant=self.a,
            customer=customer_a,
            amount=Decimal("4.00"),
            status="completed",
            completed_at=now - timedelta(days=1),
        )
        Payment.objects.create(
            tenant=self.a,
            customer=customer_a,
            amount=Decimal("25.00"),
            status="pending",
            completed_at=now,
        )
        Payment.objects.create(
            tenant=self.b,
            customer=customer_b,
            amount=Decimal("100.00"),
            status="completed",
            completed_at=now,
        )

        self.client.login(username="alice", password="pw-alice-123")
        response = self.client.get("/app/", HTTP_HOST=HOST_A)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["today_revenue"], Decimal("12.50"))
        self.assertContains(response, "Income today")
        self.assertContains(response, "KES 12.50")
        self.assertContains(response, "MikroTik Online PPPoE Users")

    def test_daily_report_is_tenant_scoped_and_uses_completed_payments(self):
        now = timezone.now()
        customer_a = Customer.objects.create(
            tenant=self.a,
            username="report-a",
            phone="254700000021",
        )
        customer_b = Customer.objects.create(
            tenant=self.b,
            username="report-b",
            phone="254700000022",
        )
        Payment.objects.create(
            tenant=self.a,
            customer=customer_a,
            amount=Decimal("18.00"),
            status="completed",
            completed_at=now,
        )
        Payment.objects.create(
            tenant=self.a,
            customer=customer_a,
            amount=Decimal("30.00"),
            status="pending",
            completed_at=now,
        )
        Payment.objects.create(
            tenant=self.b,
            customer=customer_b,
            amount=Decimal("99.00"),
            status="completed",
            completed_at=now,
        )

        self.client.login(username="alice", password="pw-alice-123")
        response = self.client.get(
            "/app/reports/daily/",
            {"report_date": timezone.localdate().isoformat()},
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["payment_count"], 1)
        self.assertEqual(response.context["revenue"], Decimal("18.00"))
        self.assertContains(response, "report-a")
        self.assertNotContains(response, "report-b")

    def test_payment_list_can_filter_m_pesa_transactions(self):
        customer = Customer.objects.create(
            tenant=self.a,
            username="method-filter",
            phone="254700000031",
        )
        Payment.objects.create(
            tenant=self.a,
            customer=customer,
            amount=Decimal("18.00"),
            payment_method="mpesa",
            payment_reference="MPESA-1",
        )
        Payment.objects.create(
            tenant=self.a,
            customer=customer,
            amount=Decimal("20.00"),
            payment_method="cash",
            payment_reference="CASH-1",
        )

        self.client.login(username="alice", password="pw-alice-123")
        response = self.client.get(
            "/app/payments/",
            {"method": "mpesa"},
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["total_payments"], 1)
        self.assertContains(response, "MPESA-1")
        self.assertNotContains(response, "CASH-1")

    def test_sms_preview_link_redirects_to_tenant_messaging_settings(self):
        self.client.login(username="alice", password="pw-alice-123")
        response = self.client.get(
            "/app/preview/sms-portal/",
            HTTP_HOST=HOST_A,
        )

        self.assertRedirects(
            response,
            "/app/settings/messaging/",
            fetch_redirect_response=False,
        )
        self.assertEqual(
            self.client.post("/app/preview/sms-portal/", HTTP_HOST=HOST_A).status_code,
            405,
        )

    def test_implemented_feature_previews_redirect_to_tenant_pages(self):
        self.client.login(username="alice", password="pw-alice-123")
        for feature, expected_path in (
            ("sms-portal", "/app/settings/messaging/"),
            ("wireless-settings", "/app/network/wireless/"),
            ("backup-restore", "/app/system/backup/"),
            ("system-logs", "/app/system/logs/"),
        ):
            with self.subTest(feature=feature):
                response = self.client.get(
                    f"/app/preview/{feature}/",
                    HTTP_HOST=HOST_A,
                )
                self.assertRedirects(
                    response,
                    expected_path,
                    fetch_redirect_response=False,
                )

    def test_period_and_activation_reports_render(self):
        self.client.login(username="alice", password="pw-alice-123")
        for path in ("/app/reports/period/", "/app/reports/activations/"):
            with self.subTest(path=path):
                response = self.client.get(path, HTTP_HOST=HOST_A)
                self.assertEqual(response.status_code, 200)

    def test_expiring_customer_report_is_tenant_scoped(self):
        soon = timezone.now() + timedelta(days=2)
        customer_a = Customer.objects.create(
            tenant=self.a,
            username="expiring-a",
            phone="254700000041",
            is_active=True,
            expiry_date=soon,
        )
        customer_b = Customer.objects.create(
            tenant=self.b,
            username="expiring-b",
            phone="254700000042",
            is_active=True,
            expiry_date=soon,
        )
        expired_customer = Customer.objects.create(
            tenant=self.a,
            username="already-expired",
            phone="254700000043",
            is_active=True,
            expiry_date=timezone.now() - timedelta(days=1),
        )
        later_customer = Customer.objects.create(
            tenant=self.a,
            username="expiring-later",
            phone="254700000044",
            is_active=True,
            expiry_date=timezone.now() + timedelta(days=7),
        )

        self.client.login(username="alice", password="pw-alice-123")
        response = self.client.get("/app/reports/overdue/", HTTP_HOST=HOST_A)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, customer_a.username)
        self.assertNotContains(response, customer_b.username)
        self.assertNotContains(response, expired_customer.username)
        self.assertNotContains(response, later_customer.username)

    def test_suspended_tenant_blocks_dashboard(self):
        Tenant.objects.filter(pk=self.a.pk).update(status="suspended")
        self.client.login(username="alice", password="pw-alice-123")
        self.assertEqual(self.client.get("/app/", HTTP_HOST=HOST_A).status_code, 403)

    def test_platform_superuser_has_no_automatic_tenant_access(self):
        self.client.login(username="root", password="pw-root-123")
        self.assertEqual(self.client.get("/app/", HTTP_HOST=HOST_A).status_code, 403)

    def test_login_rejects_non_member(self):
        r = self.client.post("/login/", {"username": "bob", "password": "pw-bob-123"}, HTTP_HOST=HOST_A)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_login_accepts_member(self):
        r = self.client.post("/login/", {"username": "alice", "password": "pw-alice-123"}, HTTP_HOST=HOST_A)
        self.assertEqual(r.status_code, 302)
        self.assertIn("_auth_user_id", self.client.session)

    def test_login_does_not_redirect_off_site(self):
        r = self.client.post("/login/", {"username": "alice", "password": "pw-alice-123",
                                         "next": "https://evil.example.org/"}, HTTP_HOST=HOST_A)
        self.assertEqual(r["Location"], "/app/")

    @override_settings(TENANT_MIDDLEWARE_ENABLED=False)
    def test_kill_switch_restores_single_tenant_mode(self):
        first = Tenant.objects.get(slug="bestallies")
        Package.objects.create(tenant=first, name="FirstTenantWifi", price=5,
                               duration=timedelta(days=1), service_type="hotspot")
        r = self.client.get("/packages/", HTTP_HOST=HOST_A)
        self.assertContains(r, "FirstTenantWifi"); self.assertNotContains(r, "AlphaWifi")
