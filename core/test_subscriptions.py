from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from core import platform_services as svc
from core.models import Customer
from tenants.models import SaaSPlan, Tenant, TenantPayment, TenantSubscription

PLATFORM = "bestallies.top"


class EnforceCommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.root = get_user_model().objects.create_superuser("root", "r@example.com", "x")
        cls.plan = SaaSPlan.objects.create(name="P", code="p", price=100)
        cls.t = Tenant.objects.create(name="T", slug="t", status="active")
        cls.cust = Customer.objects.create(tenant=cls.t, username="u1", phone="254700000001", is_active=True)

    def sub(self, tenant, days_ago):
        s = svc.start_subscription(tenant, self.plan, "active", 0, self.root)
        TenantSubscription.objects.filter(pk=s.pk).update(current_period_end=timezone.now() - timedelta(days=days_ago))
        return s

    def run_cmd(self, *a):
        out = StringIO(); call_command("enforce_subscriptions", *a, stdout=out); return out.getvalue()

    def test_overdue_becomes_past_due_but_tenant_stays_active(self):
        s = self.sub(self.t, 2); self.run_cmd()
        s.refresh_from_db(); self.t.refresh_from_db()
        self.assertEqual(s.status, "past_due"); self.assertEqual(self.t.status, "active")

    def test_after_grace_subscription_expires_and_tenant_is_suspended_but_subscribers_untouched(self):
        s = self.sub(self.t, 10); self.run_cmd()
        s.refresh_from_db(); self.t.refresh_from_db(); self.cust.refresh_from_db()
        self.assertEqual(s.status, "expired"); self.assertEqual(self.t.status, "suspended")
        self.assertTrue(self.cust.is_active)

    def test_dry_run_changes_nothing(self):
        s = self.sub(self.t, 10); self.run_cmd("--dry-run")
        s.refresh_from_db(); self.t.refresh_from_db()
        self.assertEqual(s.status, "active"); self.assertEqual(self.t.status, "active")

    def test_first_tenant_is_never_touched(self):
        first = Tenant.objects.get(slug="bestallies"); s = self.sub(first, 100); self.run_cmd()
        s.refresh_from_db(); first.refresh_from_db()
        self.assertEqual(s.status, "active"); self.assertEqual(first.status, "active")

    def test_current_subscriptions_are_left_alone(self):
        s = svc.start_subscription(self.t, self.plan, "active", 0, self.root); self.run_cmd()
        s.refresh_from_db(); self.assertEqual(s.status, "active")


@override_settings(ALLOWED_HOSTS=["*"])
class RecordPaymentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        U = get_user_model()
        cls.root = U.objects.create_superuser("root", "r@example.com", "x")
        cls.user = U.objects.create_user("plain", password="x")
        cls.plan = SaaSPlan.objects.create(name="P", code="p", price=1000, billing_cycle="monthly")
        cls.t = Tenant.objects.create(name="T", slug="t", status="active")
        cls.sub = svc.start_subscription(cls.t, cls.plan, "trialing", 14, cls.root)

    def url(self):
        return f"/platform/tenants/{self.t.pk}/payment/"

    def test_payment_extends_period_and_activates(self):
        end = self.sub.current_period_end
        svc.record_subscription_payment(self.t, 1000, "ABC123", self.root)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, "active"); self.assertIsNone(self.sub.trial_end)
        self.assertEqual(self.sub.current_period_end, end + timedelta(days=30))
        p = TenantPayment.objects.get(tenant=self.t)
        self.assertEqual((p.status, p.provider, p.subscription_id), ("completed", "manual", self.sub.pk))

    def test_overdue_subscription_extends_from_now(self):
        TenantSubscription.objects.filter(pk=self.sub.pk).update(current_period_end=timezone.now() - timedelta(days=20))
        svc.record_subscription_payment(self.t, 1000, "ABC124", self.root)
        self.sub.refresh_from_db()
        self.assertGreater(self.sub.current_period_end, timezone.now() + timedelta(days=29))

    def test_manual_payment_reactivates_suspended_expired_tenant(self):
        suspended = Tenant.objects.create(name="Suspended", slug="suspended", status="suspended")
        subscription = svc.start_subscription(suspended, self.plan, "active", 0, self.root)
        TenantSubscription.objects.filter(pk=subscription.pk).update(
            status=TenantSubscription.Status.EXPIRED,
            current_period_end=timezone.now() - timedelta(days=10),
        )

        svc.record_subscription_payment(suspended, 1000, "RESUME1", self.root)

        suspended.refresh_from_db()
        subscription.refresh_from_db()
        self.assertEqual(suspended.status, Tenant.Status.ACTIVE)
        self.assertEqual(subscription.status, TenantSubscription.Status.ACTIVE)
        self.assertGreater(subscription.current_period_end, timezone.now())

    def test_underpayment_and_duplicate_reference_refused(self):
        with self.assertRaises(svc.TransitionError):
            svc.record_subscription_payment(self.t, 500, "LOW1", self.root)
        svc.record_subscription_payment(self.t, 1000, "DUP1", self.root)
        with self.assertRaises(svc.TransitionError):
            svc.record_subscription_payment(self.t, 1000, "DUP1", self.root)
        self.assertEqual(TenantPayment.objects.filter(tenant=self.t).count(), 1)

    def test_no_subscription_or_closed_tenant_refused(self):
        bare = Tenant.objects.create(name="B", slug="b", status="active")
        with self.assertRaises(svc.TransitionError):
            svc.record_subscription_payment(bare, 1000, "X1", self.root)
        svc.change_tenant_status(self.t.pk, "close", self.root)
        with self.assertRaises(svc.TransitionError):
            svc.record_subscription_payment(self.t, 1000, "X2", self.root)

    def test_view_is_superuser_only_and_records(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.url(), HTTP_HOST=PLATFORM).status_code, 403)
        self.client.force_login(self.root)
        self.assertEqual(self.client.get(self.url(), HTTP_HOST=PLATFORM).status_code, 200)
        r = self.client.post(self.url(), {"amount": "1000", "reference": "ZZ99"}, HTTP_HOST=PLATFORM)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(TenantPayment.objects.filter(tenant=self.t, provider_reference="ZZ99").exists())
