import os
from unittest import mock

from cryptography.fernet import Fernet
from django.test import TestCase

from core import limits
from core.forms_customers import CustomerCreateForm
from core.forms_routers import RouterForm
from core.models import Customer, Router
from core import platform_services as svc
from django.contrib.auth import get_user_model
from tenants.models import SaaSPlan, Tenant

KEY = Fernet.generate_key().decode()


@mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": KEY})
class LimitTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.root = get_user_model().objects.create_superuser("root", "r@example.com", "x")
        cls.t = Tenant.objects.create(name="T", slug="t", status="active")
        cls.plan = SaaSPlan.objects.create(name="Tiny", code="tiny", price=100, max_customers=1, max_routers=1)

    def cdata(self, u):
        return {"name": "N", "phone": "254700000001", "username": u, "password": "abcd", "service_type": "hotspot"}

    def test_no_subscription_means_unlimited(self):
        self.assertIsNone(limits.limit_for(self.t, "customers"))

    def test_customer_form_blocks_over_limit_only_when_subscribed(self):
        Customer.objects.create(tenant=self.t, username="u0", phone="254700000000")
        self.assertTrue(CustomerCreateForm(self.cdata("u1"), tenant=self.t).is_valid())  # unlimited
        svc.start_subscription(self.t, self.plan, "active", 0, self.root)
        form = CustomerCreateForm(self.cdata("u1"), tenant=self.t)
        self.assertFalse(form.is_valid())
        self.assertIn("allows up to 1 customers", str(form.errors))

    def test_router_form_blocks_over_limit(self):
        svc.start_subscription(self.t, self.plan, "active", 0, self.root)
        r = Router(tenant=self.t, name="R1", host="10.9.0.1", username="api"); r.set_password("pw"); r.save()
        form = RouterForm({"name": "R2", "host": "10.9.0.2", "api_port": 8728, "username": "api",
                           "password": "pw", "is_enabled": "on"}, tenant=self.t)
        self.assertFalse(form.is_valid())
        self.assertIn("allows up to 1 routers", str(form.errors))

    def test_editing_an_existing_router_is_not_blocked(self):
        svc.start_subscription(self.t, self.plan, "active", 0, self.root)
        r = Router(tenant=self.t, name="R1", host="10.9.0.1", username="api"); r.set_password("pw"); r.save()
        form = RouterForm({"name": "R1", "host": "10.9.0.3", "api_port": 8728, "username": "api",
                           "is_enabled": "on"}, instance=r, tenant=self.t)
        self.assertTrue(form.is_valid(), form.errors)

    def test_first_tenant_is_never_limited(self):
        first = Tenant.objects.get(slug="bestallies")
        svc.start_subscription(first, self.plan, "active", 0, self.root)
        self.assertIsNone(limits.limit_for(first, "customers"))
