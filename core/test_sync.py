import os
from datetime import timedelta
from unittest import mock

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Customer, Package, Payment, Router
from tenants.models import Tenant, TenantDomain, TenantMembership

KEY = Fernet.generate_key().decode()
HOST_A, HOST_B, PLATFORM = "isp-a.example.com", "isp-b.example.com", "bestallies.top"
SYNC = "core.views_sync.sync_customer_to_router"


@mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": KEY})
@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class SyncMonitorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        with mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": KEY}):
            U = get_user_model()
            cls.a = Tenant.objects.create(name="Alpha", slug="alpha", status="active")
            cls.b = Tenant.objects.create(name="Bravo", slug="bravo", status="active")
            for t, h in ((cls.a, HOST_A), (cls.b, HOST_B)):
                TenantDomain.objects.create(tenant=t, domain=h, is_primary=True, is_verified=True)
                r = Router(tenant=t, name="R", host="10.9.0.1", username="api", is_default=True)
                r.set_password("pw"); r.save()
            cls.owner = U.objects.create_user("owner", password="x")
            cls.support = U.objects.create_user("support", password="x")
            cls.root = U.objects.create_superuser("root", "r@example.com", "x")
            cls.plain = U.objects.create_user("plain", password="x")
            TenantMembership.objects.create(tenant=cls.a, user=cls.owner, role="owner")
            TenantMembership.objects.create(tenant=cls.a, user=cls.support, role="support")
            cls.pay_a = cls.make_payment(cls.a, "ua")
            cls.pay_b = cls.make_payment(cls.b, "ub")

    @classmethod
    def make_payment(cls, tenant, username, expired=False, sync="failed"):
        pkg = Package.objects.create(tenant=tenant, name=f"P-{username}", price=10,
                                     duration=timedelta(days=1))
        exp = timezone.now() + (timedelta(days=-1) if expired else timedelta(days=1))
        c = Customer.objects.create(tenant=tenant, username=username, phone="254700000001",
                                    package=pkg, is_active=True, expiry_date=exp)
        return Payment.objects.create(tenant=tenant, customer=c, package=pkg, amount=10,
                                      status="completed", router_sync_status=sync,
                                      completed_at=timezone.now())

    def test_anonymous_and_non_members_blocked(self):
        self.assertEqual(self.client.get("/app/sync/", HTTP_HOST=HOST_A).status_code, 302)
        self.client.force_login(self.plain)
        self.assertEqual(self.client.get("/app/sync/", HTTP_HOST=HOST_A).status_code, 403)

    def test_monitor_is_tenant_scoped(self):
        self.client.force_login(self.owner)
        body = self.client.get("/app/sync/", HTTP_HOST=HOST_A).content.decode()
        self.assertIn("P-ua", body); self.assertNotIn("P-ub", body)

    def test_support_can_view_but_not_retry(self):
        self.client.force_login(self.support)
        self.assertEqual(self.client.get("/app/sync/", HTTP_HOST=HOST_A).status_code, 200)
        with mock.patch(SYNC) as m:
            self.assertEqual(self.client.post(f"/app/sync/{self.pay_a.pk}/retry/", HTTP_HOST=HOST_A).status_code, 403)
            m.assert_not_called()

    def test_retry_success_and_failure_update_status(self):
        self.client.force_login(self.owner)
        with mock.patch(SYNC, return_value=True) as m:
            self.client.post(f"/app/sync/{self.pay_a.pk}/retry/", HTTP_HOST=HOST_A)
            m.assert_called_once()
        self.pay_a.refresh_from_db(); self.assertEqual(self.pay_a.router_sync_status, "succeeded")
        with mock.patch(SYNC, return_value=False):
            self.client.post(f"/app/sync/{self.pay_a.pk}/retry/", HTTP_HOST=HOST_A)
        self.pay_a.refresh_from_db(); self.assertEqual(self.pay_a.router_sync_status, "failed")

    def test_retry_exception_is_handled(self):
        self.client.force_login(self.owner)
        with mock.patch(SYNC, side_effect=Exception("boom")):
            r = self.client.post(f"/app/sync/{self.pay_a.pk}/retry/", HTTP_HOST=HOST_A)
        self.assertEqual(r.status_code, 302)
        self.pay_a.refresh_from_db(); self.assertEqual(self.pay_a.router_sync_status, "failed")

    def test_other_tenants_payment_is_404_and_never_synced(self):
        self.client.force_login(self.owner)
        with mock.patch(SYNC) as m:
            self.assertEqual(self.client.post(f"/app/sync/{self.pay_b.pk}/retry/", HTTP_HOST=HOST_A).status_code, 404)
            m.assert_not_called()

    def test_expired_customer_is_not_resynced(self):
        pay = self.make_payment(self.a, "uexp", expired=True)
        self.client.force_login(self.owner)
        with mock.patch(SYNC) as m:
            self.client.post(f"/app/sync/{pay.pk}/retry/", HTTP_HOST=HOST_A)
            m.assert_not_called()
        pay.refresh_from_db(); self.assertEqual(pay.router_sync_status, "failed")

    def test_retry_requires_post(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(f"/app/sync/{self.pay_a.pk}/retry/", HTTP_HOST=HOST_A).status_code, 405)

    def test_legacy_mikrotik_pages_are_superuser_only(self):
        for path in ("/api/mikrotik/", "/api/mikrotik-status/"):
            r = self.client.get(path, HTTP_HOST=PLATFORM)
            self.assertEqual(r.status_code, 302); self.assertIn("/admin/login/", r["Location"])
            self.client.force_login(self.plain)
            self.assertEqual(self.client.get(path, HTTP_HOST=PLATFORM).status_code, 403)
            self.client.logout()
