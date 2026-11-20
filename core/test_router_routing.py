import os
from contextlib import contextmanager
from unittest import mock

from cryptography.fernet import Fernet
from django.test import TestCase

from core import mikrotik, mikrotik_pppoe, router_ops, services
from core.models import Customer, Payment, Router
from tenants.models import Tenant

KEY = Fernet.generate_key().decode()


@contextmanager
def fake_api(router):
    yield mock.MagicMock()


@mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": KEY})
class RoutingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        with mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": KEY}):
            cls.a = Tenant.objects.create(name="A", slug="a", status="active")
            cls.b = Tenant.objects.create(name="B", slug="b", status="active")
            cls.ra = cls.router(cls.a, "RA", legacy=2, default=True)
            cls.rb = cls.router(cls.b, "RB", legacy=2, default=True)

    @staticmethod
    def router(tenant, name, legacy=None, default=False, enabled=True):
        r = Router(tenant=tenant, name=name, host="10.9.0.1", username="api",
                   legacy_router_id=legacy, is_default=default, is_enabled=enabled)
        r.set_password("pw"); r.save(); return r

    def cust(self, tenant, username="u1", service="hotspot", **kw):
        return Customer.objects.create(tenant=tenant, username=username, phone="254700000001",
                                       service_type=service, pppoe_username=username if service == "pppoe" else None, **kw)

    def test_wrapper_installed_on_both_legacy_modules(self):
        self.assertTrue(mikrotik.router_api._ba_routed)
        self.assertTrue(mikrotik_pppoe.router_api._ba_routed)

    def test_new_customer_and_payment_get_own_tenants_router(self):
        ca, cb = self.cust(self.a), self.cust(self.b, "u2")
        self.assertEqual(ca.mikrotik_router, self.ra); self.assertEqual(cb.mikrotik_router, self.rb)
        pay = Payment.objects.create(tenant=self.a, customer=ca, amount=10)
        self.assertEqual(pay.mikrotik_router, self.ra)

    def test_resolution_never_crosses_tenants(self):
        c = self.cust(self.a)
        self.assertEqual(router_ops.resolve_router(c), self.ra)
        Router.objects.filter(pk=self.ra.pk).update(is_enabled=False)
        c.refresh_from_db()
        self.assertIsNone(router_ops.resolve_router(c))  # does NOT fall back to RB

    def test_tenant_without_router_fails_safely(self):
        c = self.cust(Tenant.objects.create(name="C", slug="c", status="active"), "u3")
        self.assertIsNone(c.mikrotik_router_id)
        with mock.patch("core.router_ops.router_api_for", side_effect=fake_api) as m:
            self.assertFalse(services.sync_customer_to_router(c))
            self.assertFalse(services.deactivate_customer_on_router(c))
            m.assert_not_called()

    def test_hotspot_sync_and_disable_use_the_customers_router(self):
        c = self.cust(self.a)
        with mock.patch("core.router_ops.router_api_for", side_effect=fake_api) as m:
            self.assertTrue(services.sync_customer_to_router(c))
            self.assertTrue(services.deactivate_customer_on_router(c))
            routers = {call.args[0] for call in m.call_args_list}
            self.assertEqual(routers, {self.ra})  # never RB

    def test_pppoe_operations_use_the_customers_router(self):
        c = self.cust(self.b, "p1", service="pppoe", pppoe_password="pw")
        with mock.patch("core.router_ops.router_api_for", side_effect=fake_api) as m:
            services._sync_customer_to_router_unrouted  # exists
            services.sync_customer_to_router(c)
            services.deactivate_customer_on_router(c)
            self.assertTrue(m.called)
            self.assertEqual({call.args[0] for call in m.call_args_list}, {self.rb})

    def test_connection_failure_returns_false_without_raising(self):
        c = self.cust(self.a)
        with mock.patch("core.router_ops.router_api_for", side_effect=Exception("boom")):
            self.assertFalse(services.sync_customer_to_router(c))

    def test_router_context_is_reset_after_use(self):
        c = self.cust(self.a)
        with mock.patch("core.router_ops.router_api_for", side_effect=fake_api):
            services.sync_customer_to_router(c)
        self.assertIsNone(router_ops._current.get())
