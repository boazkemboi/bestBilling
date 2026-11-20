from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from core.models import Package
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
        self.assertContains(ra, "AlphaWifi"); self.assertNotContains(ra, "BravoWifi")
        rb = self.client.get("/packages/", HTTP_HOST=HOST_B)
        self.assertContains(rb, "BravoWifi"); self.assertNotContains(rb, "AlphaWifi")

    def test_unverified_and_unknown_hosts_show_nothing(self):
        for host in ("unverified.example.com", "nobody.example.com"):
            r = self.client.get("/packages/", HTTP_HOST=host)
            self.assertEqual(r.status_code, 200)
            self.assertNotContains(r, "AlphaWifi"); self.assertNotContains(r, "BravoWifi")

    def test_other_tenant_pages_have_no_bestallies_content(self):
        for path in ("/", "/about/", "/services/", "/contact/"):
            r = self.client.get(path, HTTP_HOST=HOST_B)
            self.assertEqual(r.status_code, 200, path)
            self.assertContains(r, "Bravo ISP")
            self.assertNotContains(r, "BestAllies", msg_prefix=path)
            self.assertNotContains(r, "bestallies254", msg_prefix=path)

    def test_anonymous_redirected_to_login(self):
        r = self.client.get("/app/", HTTP_HOST=HOST_A)
        self.assertEqual(r.status_code, 302); self.assertIn("/login/", r["Location"])

    def test_member_access_is_limited_to_own_tenant(self):
        self.client.login(username="alice", password="pw-alice-123")
        self.assertEqual(self.client.get("/app/", HTTP_HOST=HOST_A).status_code, 200)
        self.assertEqual(self.client.get("/app/", HTTP_HOST=HOST_B).status_code, 403)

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
