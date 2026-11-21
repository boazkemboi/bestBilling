import os
from unittest import mock

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from core.models import Router
from tenants.models import Tenant, TenantDomain, TenantMembership

KEY = Fernet.generate_key().decode()
HOST_A, HOST_B = "isp-a.example.com", "isp-b.example.com"
POOL = "core.router_connection.routeros_api.RouterOsApiPool"


@mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": KEY})
@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class RouterViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        U = get_user_model()
        cls.a = Tenant.objects.create(name="Alpha", slug="alpha", status="active")
        cls.b = Tenant.objects.create(name="Bravo", slug="bravo", status="active")
        TenantDomain.objects.create(tenant=cls.a, domain=HOST_A, is_primary=True, is_verified=True)
        TenantDomain.objects.create(tenant=cls.b, domain=HOST_B, is_primary=True, is_verified=True)
        cls.owner_a = U.objects.create_user("owner_a", password="x")
        cls.admin_a = U.objects.create_user("admin_a", password="x")
        cls.support_a = U.objects.create_user("support_a", password="x")
        cls.owner_b = U.objects.create_user("owner_b", password="x")
        TenantMembership.objects.create(tenant=cls.a, user=cls.owner_a, role="owner")
        TenantMembership.objects.create(tenant=cls.a, user=cls.admin_a, role="admin")
        TenantMembership.objects.create(tenant=cls.a, user=cls.support_a, role="support")
        TenantMembership.objects.create(tenant=cls.b, user=cls.owner_b, role="owner")

    def make(self, tenant, name="R1", **kw):
        r = Router(tenant=tenant, name=name, host="10.9.0.1", username="api", **kw)
        r.set_password("pw-secret"); r.save(); return r

    def payload(self, **kw):
        d = {"name": "Main", "description": "", "host": "10.9.0.5", "api_port": 8728,
             "username": "api", "password": "pw-secret", "is_enabled": "on"}
        d.update(kw); return d

    def test_anonymous_redirected_and_support_forbidden(self):
        self.assertEqual(self.client.get("/app/routers/", HTTP_HOST=HOST_A).status_code, 302)
        self.client.force_login(self.support_a)
        self.assertEqual(self.client.get("/app/routers/", HTTP_HOST=HOST_A).status_code, 403)

    def test_list_is_tenant_scoped(self):
        self.make(self.a, "AlphaRouter"); self.make(self.b, "BravoRouter")
        self.client.force_login(self.owner_a)
        r = self.client.get("/app/routers/", HTTP_HOST=HOST_A)
        self.assertContains(r, "AlphaRouter"); self.assertNotContains(r, "BravoRouter")

    def test_other_tenants_router_is_404_everywhere(self):
        other = self.make(self.b, "BravoRouter")
        self.client.force_login(self.owner_a)
        self.assertEqual(self.client.get(f"/app/routers/{other.pk}/edit/", HTTP_HOST=HOST_A).status_code, 404)
        with mock.patch(POOL) as pool:
            self.assertEqual(self.client.post(f"/app/routers/{other.pk}/test/", HTTP_HOST=HOST_A).status_code, 404)
            pool.assert_not_called()
        self.assertEqual(self.client.post(f"/app/routers/{other.pk}/toggle/", HTTP_HOST=HOST_A).status_code, 404)

    def test_create_encrypts_password_and_first_router_is_default(self):
        self.client.force_login(self.admin_a)
        r = self.client.post("/app/routers/new/", self.payload(), HTTP_HOST=HOST_A)
        self.assertEqual(r.status_code, 302)
        router = Router.objects.get(tenant=self.a)
        self.assertEqual(router.tenant, self.a)
        self.assertTrue(router.is_default)
        self.assertNotIn("pw-secret", router.password_encrypted)
        self.assertEqual(router.get_password(), "pw-secret")

    def test_create_shows_configuration_error_when_encryption_key_is_missing(self):
        self.client.force_login(self.admin_a)
        with mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": ""}):
            response = self.client.post(
                "/app/routers/new/",
                self.payload(),
                HTTP_HOST=HOST_A,
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Router credentials cannot be saved because encryption is unavailable or invalid")
        self.assertFalse(Router.objects.filter(tenant=self.a).exists())

    def test_password_never_rendered(self):
        router = self.make(self.a)
        self.client.force_login(self.owner_a)
        for path in ("/app/routers/", f"/app/routers/{router.pk}/edit/"):
            body = self.client.get(path, HTTP_HOST=HOST_A).content.decode()
            self.assertNotIn("pw-secret", body); self.assertNotIn(router.password_encrypted, body)

    def test_blank_password_keeps_and_new_password_replaces(self):
        router = self.make(self.a, "Main")
        self.client.force_login(self.owner_a)
        self.client.post(f"/app/routers/{router.pk}/edit/", self.payload(password="", name="Main"), HTTP_HOST=HOST_A)
        router.refresh_from_db(); self.assertEqual(router.get_password(), "pw-secret")
        self.client.post(f"/app/routers/{router.pk}/edit/", self.payload(password="new-pass", name="Main"), HTTP_HOST=HOST_A)
        router.refresh_from_db(); self.assertEqual(router.get_password(), "new-pass")

    def test_dangerous_hosts_rejected(self):
        self.client.force_login(self.owner_a)
        for bad in ("127.0.0.1", "169.254.169.254", "0.0.0.0", "http://10.0.0.1", "10.0.0.1:8728"):
            r = self.client.post("/app/routers/new/", self.payload(host=bad), HTTP_HOST=HOST_A)
            self.assertEqual(r.status_code, 200, bad)
        self.assertFalse(Router.objects.filter(tenant=self.a).exists())

    def test_name_unique_within_tenant_but_not_across(self):
        self.make(self.b, "Main"); self.make(self.a, "Main")
        self.client.force_login(self.owner_a)
        r = self.client.post("/app/routers/new/", self.payload(name="main"), HTTP_HOST=HOST_A)
        self.assertEqual(r.status_code, 200); self.assertEqual(Router.objects.filter(tenant=self.a).count(), 1)

    def test_default_switches_within_tenant_only(self):
        first = self.make(self.a, "R1", is_default=True); other_t = self.make(self.b, "R1", is_default=True)
        self.client.force_login(self.owner_a)
        self.client.post("/app/routers/new/", self.payload(name="R2", is_default="on"), HTTP_HOST=HOST_A)
        first.refresh_from_db(); other_t.refresh_from_db()
        self.assertFalse(first.is_default); self.assertTrue(other_t.is_default)
        self.assertTrue(Router.objects.get(tenant=self.a, name="R2").is_default)

    def test_connection_test_success(self):
        router = self.make(self.a)
        self.client.force_login(self.owner_a)
        with mock.patch(POOL) as pool:
            api = pool.return_value.get_api.return_value
            api.get_resource.return_value.get.return_value = [{"name": "MyRouter"}]
            self.client.post(f"/app/routers/{router.pk}/test/", HTTP_HOST=HOST_A)
            pool.return_value.disconnect.assert_called_once()
        router.refresh_from_db()
        self.assertTrue(router.last_test_ok); self.assertIn("MyRouter", router.last_test_message)

    def test_connection_failure_message_is_generic_and_leaks_nothing(self):
        router = self.make(self.a)
        self.client.force_login(self.owner_a)
        with mock.patch(POOL) as pool:
            pool.return_value.get_api.side_effect = Exception("login failed for api with pw-secret")
            r = self.client.post(f"/app/routers/{router.pk}/test/", HTTP_HOST=HOST_A, follow=True)
        router.refresh_from_db()
        self.assertFalse(router.last_test_ok)
        self.assertNotIn("pw-secret", router.last_test_message + r.content.decode())

    def test_disabled_router_is_never_contacted(self):
        router = self.make(self.a, is_enabled=False)
        self.client.force_login(self.owner_a)
        with mock.patch(POOL) as pool:
            self.client.post(f"/app/routers/{router.pk}/test/", HTTP_HOST=HOST_A)
            pool.assert_not_called()
        router.refresh_from_db(); self.assertFalse(router.last_test_ok)
