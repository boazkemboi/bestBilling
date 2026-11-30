from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from core.models import Customer, Package, Payment
from tenants.models import Tenant, TenantDomain, TenantMembership


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class DashboardSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.tenant = Tenant.objects.create(name="Search ISP", slug="search-isp", status="active")
        cls.other_tenant = Tenant.objects.create(name="Other ISP", slug="other-isp", status="active")
        TenantDomain.objects.create(
            tenant=cls.tenant,
            domain="search-isp.example.com",
            is_primary=True,
            is_verified=True,
        )
        TenantDomain.objects.create(
            tenant=cls.other_tenant,
            domain="other-isp.example.com",
            is_primary=True,
            is_verified=True,
        )
        cls.user = user_model.objects.create_user("search-user", password="search-pass-123")
        TenantMembership.objects.create(tenant=cls.tenant, user=cls.user, role="owner")

        cls.package = Package.objects.create(
            tenant=cls.tenant,
            name="Needle Plan",
            price=25,
            duration=timedelta(days=30),
        )
        cls.customer = Customer.objects.create(
            tenant=cls.tenant,
            name="Needle Subscriber",
            phone="254700000001",
            username="needle-user",
            package=cls.package,
        )
        Payment.objects.create(
            tenant=cls.tenant,
            customer=cls.customer,
            package=cls.package,
            amount=25,
            payment_reference="NeedleReceipt",
        )
        other_package = Package.objects.create(
            tenant=cls.other_tenant,
            name="Needle Other Plan",
            price=40,
            duration=timedelta(days=30),
        )
        other_customer = Customer.objects.create(
            tenant=cls.other_tenant,
            name="Needle Other Subscriber",
            phone="254700000002",
            username="needle-other",
            package=other_package,
        )
        Payment.objects.create(
            tenant=cls.other_tenant,
            customer=other_customer,
            package=other_package,
            amount=40,
            payment_reference="NeedleOtherReceipt",
        )

    def test_search_returns_matching_tenant_records_only(self):
        self.client.force_login(self.user)
        response = self.client.get(
            "/app/search/",
            {"q": "Needle"},
            HTTP_HOST="search-isp.example.com",
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Needle Subscriber")
        self.assertContains(response, "Needle Plan")
        self.assertContains(response, "NeedleReceipt")
        self.assertNotContains(response, "Needle Other Subscriber")
        self.assertNotContains(response, "Needle Other Plan")
        self.assertNotContains(response, "NeedleOtherReceipt")

    def test_search_requires_tenant_membership(self):
        response = self.client.get(
            "/app/search/",
            {"q": "Needle"},
            HTTP_HOST="search-isp.example.com",
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_empty_search_shows_usage_prompt(self):
        self.client.force_login(self.user)
        response = self.client.get("/app/search/", HTTP_HOST="search-isp.example.com")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Enter a name, phone number")

    def test_dashboard_search_form_targets_search_page(self):
        self.client.force_login(self.user)
        response = self.client.get("/app/", HTTP_HOST="search-isp.example.com")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'action="/app/search/"')
        self.assertContains(response, 'name="q"')
        self.assertNotContains(response, "Search dashboard (coming soon)")
