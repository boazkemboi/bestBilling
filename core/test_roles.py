from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from tenants.models import Tenant, TenantDomain, TenantMembership

HOST_A, HOST_B = "isp-a.example.com", "isp-b.example.com"
# path -> roles allowed
MATRIX = {
    "/app/": {"owner", "admin", "support", "finance"},
    "/app/routers/": {"owner", "admin"},
    "/app/sync/": {"owner", "admin", "support"},
}


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class RoleMatrixTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        U = get_user_model()
        cls.a = Tenant.objects.create(name="A", slug="a", status="active")
        cls.b = Tenant.objects.create(name="B", slug="b", status="active")
        TenantDomain.objects.create(tenant=cls.a, domain=HOST_A, is_primary=True, is_verified=True)
        TenantDomain.objects.create(tenant=cls.b, domain=HOST_B, is_primary=True, is_verified=True)
        cls.users = {}
        for role in ("owner", "admin", "support", "finance"):
            u = U.objects.create_user(f"{role}_a", password="x")
            TenantMembership.objects.create(tenant=cls.a, user=u, role=role)
            cls.users[role] = u
        cls.outsider = U.objects.create_user("outsider", password="x")
        TenantMembership.objects.create(tenant=cls.b, user=cls.outsider, role="owner")
        cls.inactive = U.objects.create_user("inactive", password="x")
        TenantMembership.objects.create(tenant=cls.a, user=cls.inactive, role="owner", is_active=False)

    def test_role_matrix(self):
        for path, allowed in MATRIX.items():
            for role, user in self.users.items():
                self.client.force_login(user)
                want = 200 if role in allowed else 403
                self.assertEqual(self.client.get(path, HTTP_HOST=HOST_A).status_code, want, f"{role} {path}")

    def test_anonymous_is_redirected_everywhere(self):
        for path in MATRIX:
            self.assertEqual(self.client.get(path, HTTP_HOST=HOST_A).status_code, 302, path)

    def test_members_of_another_tenant_and_inactive_members_are_denied(self):
        for user in (self.outsider, self.inactive):
            self.client.force_login(user)
            for path in MATRIX:
                self.assertEqual(self.client.get(path, HTTP_HOST=HOST_A).status_code, 403, f"{user} {path}")

    def test_platform_console_is_superuser_only(self):
        self.client.force_login(self.users["owner"])
        self.assertEqual(self.client.get("/platform/", HTTP_HOST="bestallies.top").status_code, 403)
