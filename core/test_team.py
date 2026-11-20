from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from core import platform_services as psvc
from core import team_services as team
from tenants.models import SaaSPlan, Tenant, TenantDomain, TenantMembership

HOST_A, HOST_B = "isp-a.example.com", "isp-b.example.com"
PW = "Tq7#mZp2-lantern"


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class TeamTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        U = get_user_model()
        cls.a = Tenant.objects.create(name="A", slug="a", status="active")
        cls.b = Tenant.objects.create(name="B", slug="b", status="active")
        TenantDomain.objects.create(tenant=cls.a, domain=HOST_A, is_primary=True, is_verified=True)
        TenantDomain.objects.create(tenant=cls.b, domain=HOST_B, is_primary=True, is_verified=True)
        cls.u, cls.m = {}, {}
        for role in ("owner", "admin", "support", "finance"):
            cls.u[role] = U.objects.create_user(f"{role}_a", password="old-pass-1")
            cls.m[role] = TenantMembership.objects.create(tenant=cls.a, user=cls.u[role], role=role)
        cls.owner_b = U.objects.create_user("owner_b", password="x")
        cls.m_b = TenantMembership.objects.create(tenant=cls.b, user=cls.owner_b, role="owner")
        cls.shared = U.objects.create_user("shared", password="old-pass-1")
        cls.m_shared = TenantMembership.objects.create(tenant=cls.a, user=cls.shared, role="support")
        TenantMembership.objects.create(tenant=cls.b, user=cls.shared, role="support")
        cls.root = U.objects.create_superuser("root", "r@example.com", "x")

    def login(self, role):
        self.client.force_login(self.u[role])

    def add(self, **kw):
        d = {"username": "newbie", "email": "n@example.com", "role": "support", "password": PW}
        d.update(kw)
        return self.client.post("/app/team/add/", d, HTTP_HOST=HOST_A)

    def test_access_matrix(self):
        self.assertEqual(self.client.get("/app/team/", HTTP_HOST=HOST_A).status_code, 302)
        for role, want in (("owner", 200), ("admin", 200), ("support", 403), ("finance", 403)):
            self.login(role)
            self.assertEqual(self.client.get("/app/team/", HTTP_HOST=HOST_A).status_code, want, role)

    def test_admin_adds_support_with_hashed_password_never_shown(self):
        self.login("admin")
        self.assertEqual(self.add().status_code, 302)
        user = get_user_model().objects.get(username="newbie")
        self.assertTrue(user.check_password(PW)); self.assertNotEqual(user.password, PW)
        self.assertEqual(TenantMembership.objects.get(user=user).tenant, self.a)
        self.assertNotIn(PW, self.client.get("/app/team/", HTTP_HOST=HOST_A).content.decode())

    def test_admin_cannot_assign_owner_or_admin(self):
        self.login("admin")
        for role in ("owner", "admin"):
            self.assertEqual(self.add(role=role, username=f"x{role}").status_code, 200)
        self.assertFalse(get_user_model().objects.filter(username__startswith="x").exists())

    def test_owner_can_add_admin(self):
        self.login("owner")
        self.assertEqual(self.add(role="admin").status_code, 302)

    def test_weak_password_and_duplicate_username_rejected(self):
        self.login("owner")
        self.assertEqual(self.add(password="12345678").status_code, 200)
        self.assertEqual(self.add(username="admin_a").status_code, 200)

    def test_staff_limit_enforced(self):
        plan = SaaSPlan.objects.create(name="P", code="p", price=1, max_staff=1)
        psvc.start_subscription(self.a, plan, "active", 0, self.root)
        self.login("owner")
        r = self.add()
        self.assertEqual(r.status_code, 200); self.assertContains(r, "allows up to 1 staff members")
        self.assertFalse(get_user_model().objects.filter(username="newbie").exists())

    def test_admin_cannot_manage_owner_or_other_admin(self):
        self.login("admin")
        self.client.post(f"/app/team/{self.m['owner'].pk}/toggle/", HTTP_HOST=HOST_A)
        self.client.post(f"/app/team/{self.m['owner'].pk}/role/", {"role": "support"}, HTTP_HOST=HOST_A)
        self.m["owner"].refresh_from_db()
        self.assertTrue(self.m["owner"].is_active); self.assertEqual(self.m["owner"].role, "owner")

    def test_cannot_change_own_membership(self):
        self.login("owner")
        self.client.post(f"/app/team/{self.m['owner'].pk}/toggle/", HTTP_HOST=HOST_A)
        self.m["owner"].refresh_from_db(); self.assertTrue(self.m["owner"].is_active)

    def test_last_owner_is_protected(self):
        fake_actor = TenantMembership(tenant=self.a, user=self.root, role="owner")
        with self.assertRaises(team.TeamError):
            team.change_role(self.a, fake_actor, self.m["owner"].pk, "support")
        with self.assertRaises(team.TeamError):
            team.set_active(self.a, fake_actor, self.m["owner"].pk, False)

    def test_other_tenants_member_is_404(self):
        self.login("owner")
        self.assertEqual(self.client.post(f"/app/team/{self.m_b.pk}/toggle/", HTTP_HOST=HOST_A).status_code, 404)
        self.assertEqual(self.client.get(f"/app/team/{self.m_b.pk}/password/", HTTP_HOST=HOST_A).status_code, 404)

    def test_deactivated_member_loses_access(self):
        self.login("owner")
        self.client.post(f"/app/team/{self.m['support'].pk}/toggle/", HTTP_HOST=HOST_A)
        self.login("support")
        self.assertEqual(self.client.get("/app/", HTTP_HOST=HOST_A).status_code, 403)

    def test_password_reset_rules(self):
        self.login("owner")
        r = self.client.post(f"/app/team/{self.m['support'].pk}/password/", {"password": PW}, HTTP_HOST=HOST_A)
        self.assertEqual(r.status_code, 302)
        self.u["support"].refresh_from_db(); self.assertTrue(self.u["support"].check_password(PW))
        # a person who also belongs to another ISP can never be taken over
        r = self.client.post(f"/app/team/{self.m_shared.pk}/password/", {"password": PW}, HTTP_HOST=HOST_A)
        self.assertEqual(r.status_code, 200)
        self.shared.refresh_from_db(); self.assertTrue(self.shared.check_password("old-pass-1"))
        # admins cannot reset an owner's password
        self.login("admin")
        self.client.post(f"/app/team/{self.m['owner'].pk}/password/", {"password": PW}, HTTP_HOST=HOST_A)
        self.u["owner"].refresh_from_db(); self.assertTrue(self.u["owner"].check_password("old-pass-1"))
