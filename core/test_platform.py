from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from core import platform_services as svc
from core.forms_platform import PlanForm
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

    def test_platform_allows_only_one_popular_plan(self):
        SaaSPlan.objects.create(
            name="Growth",
            code="growth",
            price=2000,
            is_popular=True,
        )
        form = PlanForm(data={
            "name": self.plan.name,
            "code": self.plan.code,
            "description": self.plan.description,
            "price": str(self.plan.price),
            "currency": self.plan.currency,
            "billing_cycle": self.plan.billing_cycle,
            "max_customers": self.plan.max_customers,
            "max_routers": self.plan.max_routers,
            "max_staff": self.plan.max_staff,
            "is_active": "on",
            "is_popular": "on",
        }, instance=self.plan)

        self.assertFalse(form.is_valid())
        self.assertIn("is_popular", form.errors)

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

    def test_onboarding_generates_verified_wildcard_subdomain(self):
        self.client.force_login(self.root)
        response = self.client.post("/platform/tenants/new/", {
            "name": "Delta ISP",
            "slug": "delta",
            "owner_username": "delta_owner",
            "owner_email": "delta@example.com",
            "owner_password": "Xk9!vq2-long-pass",
        }, HTTP_HOST=PLATFORM)

        self.assertEqual(response.status_code, 302)
        tenant = Tenant.objects.get(slug="delta")
        domain = tenant.domains.get()

        self.assertEqual(domain.domain, "delta.bestallies.top")
        self.assertTrue(domain.is_primary)
        self.assertTrue(domain.is_verified)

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
        svc.start_subscription(self.alpha, self.plan, "trialing", 14, self.root)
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

    def test_platform_can_reject_registration(self):
        pending = Tenant.objects.create(name="Reject me", slug="reject-me", status="pending")
        TenantDomain.objects.create(
            tenant=pending,
            domain="reject-me.example.com",
            is_primary=True,
            is_verified=True,
        )
        self.client.force_login(self.root)

        response = self.client.post(
            f"/platform/tenants/{pending.pk}/action/reject/",
            HTTP_HOST=PLATFORM,
        )

        self.assertEqual(response.status_code, 302)
        pending.refresh_from_db()
        self.assertEqual(pending.status, Tenant.Status.REJECTED)
        applicant_page = self.client.get("/login/", HTTP_HOST="reject-me.example.com")
        self.assertEqual(applicant_page.status_code, 403)
        self.assertContains(applicant_page, "Registration not approved", status_code=403)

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

    def test_platform_superuser_can_create_isp_administrator(self):
        self.client.force_login(self.root)
        url = f"/platform/tenants/{self.alpha.pk}/administrators/new/"

        response = self.client.get(url, HTTP_HOST=PLATFORM)
        self.assertEqual(response.status_code, 200)

        response = self.client.post(url, {
            "username": "newispadmin",
            "email": "admin@alpha.example.com",
            "password": "N7!vR2#pL9@qX4$w",
            "password_confirm": "N7!vR2#pL9@qX4$w",
        }, HTTP_HOST=PLATFORM)

        self.assertEqual(response.status_code, 302)
        user = get_user_model().objects.get(username="newispadmin")
        membership = TenantMembership.objects.get(tenant=self.alpha, user=user)

        self.assertEqual(membership.role, TenantMembership.Role.ADMIN)
        self.assertTrue(membership.is_active)
        self.assertTrue(user.check_password("N7!vR2#pL9@qX4$w"))
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.is_staff)
        self.assertEqual(user.tenant_memberships.count(), 1)
        self.assertTrue(LogEntry.objects.filter(
            object_id=str(self.alpha.pk),
            change_message__contains="ISP administrator created: newispadmin",
        ).exists())

    def test_tenant_owner_cannot_create_isp_administrator(self):
        self.client.force_login(self.alice)
        url = f"/platform/tenants/{self.alpha.pk}/administrators/new/"
        response = self.client.get(url, HTTP_HOST=PLATFORM)
        self.assertEqual(response.status_code, 403)

    def test_duplicate_username_is_rejected_for_isp_administrator(self):
        self.client.force_login(self.root)
        url = f"/platform/tenants/{self.alpha.pk}/administrators/new/"
        response = self.client.post(url, {
            "username": "alice",
            "email": "duplicate@example.com",
            "password": "N7!vR2#pL9@qX4$w",
            "password_confirm": "N7!vR2#pL9@qX4$w",
        }, HTTP_HOST=PLATFORM)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        self.assertEqual(
            get_user_model().objects.filter(username__iexact="alice").count(), 1
        )
        self.assertEqual(TenantMembership.objects.filter(tenant=self.alpha).count(), 1)
