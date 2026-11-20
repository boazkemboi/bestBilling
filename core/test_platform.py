from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from core import platform_services as svc
from core.models import Customer
from tenants.models import (
    SaaSPlan, Tenant, TenantDomain, TenantMembership, TenantSubscription,
)

PLATFORM, HOST_A = "bestallies.top", "isp-a.example.com"


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class PlatformTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        U = get_user_model()
        cls.root = U.objects.create_superuser("root", "r@example.com", "pw-root-123")
        cls.alice = U.objects.create_user("alice", password="pw-alice-123")
        cls.alpha = Tenant.objects.create(name="Alpha ISP", slug="alpha", status="active")
        TenantDomain.objects.create(tenant=cls.alpha, domain=HOST_A, is_primary=True, is_verified=True)
        TenantMembership.objects.create(tenant=cls.alpha, user=cls.alice, role="owner")
        cls.plan = SaaSPlan.objects.create(name="Starter", code="starter", price=1000)

    def test_anonymous_redirects_to_admin_login(self):
        r = self.client.get("/platform/", HTTP_HOST=PLATFORM)
        self.assertEqual(r.status_code, 302); self.assertIn("/admin/login/", r["Location"])

    def test_tenant_owner_cannot_use_platform(self):
        self.client.force_login(self.alice)
        self.assertEqual(self.client.get("/platform/", HTTP_HOST=PLATFORM).status_code, 403)

    def test_superuser_can_use_platform(self):
        self.client.force_login(self.root)
        for path in ("/platform/", "/platform/tenants/", "/platform/plans/", "/platform/tenants/new/"):
            self.assertEqual(self.client.get(path, HTTP_HOST=PLATFORM).status_code, 200, path)

    def test_platform_not_served_on_tenant_domain(self):
        self.client.force_login(self.root)
        self.assertEqual(self.client.get("/platform/", HTTP_HOST=HOST_A).status_code, 404)

    def test_onboarding_creates_everything(self):
        self.client.force_login(self.root)
        r = self.client.post("/platform/tenants/new/", {
            "name": "Charlie ISP", "slug": "charlie", "contact_email": "c@example.com",
            "domain": "charlie.example.com", "domain_verified": "on",
            "owner_username": "charlie", "owner_email": "c@example.com",
            "owner_password": "Xk9!vq2-long-pass", "plan": self.plan.pk,
            "trial_days": 14, "activate_now": "on",
        }, HTTP_HOST=PLATFORM)
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        t = Tenant.objects.get(slug="charlie")
        self.assertEqual(t.status, "active")
        self.assertTrue(TenantDomain.objects.filter(tenant=t, domain="charlie.example.com", is_verified=True).exists())
        self.assertEqual(TenantMembership.objects.get(tenant=t).role, "owner")
        self.assertEqual(t.subscriptions.get().status, "trialing")
        self.assertTrue(LogEntry.objects.filter(object_id=str(t.pk)).exists())

    def test_duplicate_or_reserved_slug_rejected(self):
        self.client.force_login(self.root)
        for slug in ("alpha", "admin"):
            r = self.client.post("/platform/tenants/new/", {
                "name": "X", "slug": slug, "owner_username": "xx", "owner_password": "Xk9!vq2-long-pass",
            }, HTTP_HOST=PLATFORM)
            self.assertEqual(r.status_code, 200)
        self.assertFalse(Tenant.objects.filter(name="X").exists())

    def test_suspension_blocks_dashboard_but_not_subscribers(self):
        cust = Customer.objects.create(tenant=self.alpha, username="u1", phone="254700000001", is_active=True)
        self.client.force_login(self.root)
        r = self.client.post(f"/platform/tenants/{self.alpha.pk}/action/suspend/", HTTP_HOST=PLATFORM)
        self.assertEqual(r.status_code, 302)
        self.alpha.refresh_from_db(); cust.refresh_from_db()
        self.assertEqual(self.alpha.status, "suspended")
        self.assertTrue(cust.is_active)
        self.client.force_login(self.alice)
        self.assertEqual(self.client.get("/app/", HTTP_HOST=HOST_A).status_code, 403)
        self.client.force_login(self.root)
        self.client.post(f"/platform/tenants/{self.alpha.pk}/action/reactivate/", HTTP_HOST=PLATFORM)
        self.client.force_login(self.alice)
        self.assertEqual(self.client.get("/app/", HTTP_HOST=HOST_A).status_code, 200)

    def test_invalid_transition_is_refused(self):
        pending = Tenant.objects.create(name="P", slug="pend")
        self.client.force_login(self.root)
        self.client.post(f"/platform/tenants/{pending.pk}/action/suspend/", HTTP_HOST=PLATFORM)
        pending.refresh_from_db(); self.assertEqual(pending.status, "pending")

    def test_actions_require_post(self):
        self.client.force_login(self.root)
        r = self.client.get(f"/platform/tenants/{self.alpha.pk}/action/suspend/", HTTP_HOST=PLATFORM)
        self.assertEqual(r.status_code, 405)

    def test_only_one_current_subscription(self):
        svc.start_subscription(self.alpha, self.plan, "trialing", 14, self.root)
        svc.start_subscription(self.alpha, self.plan, "active", 0, self.root)
        current = self.alpha.subscriptions.filter(status__in=TenantSubscription.CURRENT_STATUSES)
        self.assertEqual(current.count(), 1)
        self.assertEqual(self.alpha.subscriptions.filter(status="cancelled").count(), 1)

    def test_closed_tenant_cannot_get_subscription(self):
        svc.change_tenant_status(self.alpha.pk, "close", self.root)
        with self.assertRaises(svc.TransitionError):
            svc.start_subscription(self.alpha, self.plan, "active", 0, self.root)
