import os
from unittest import mock

from cryptography.fernet import Fernet
from django.test import TestCase

from core.forms_customers import CustomerCreateForm
from core.models import Router
from tenants.models import Tenant

KEY = Fernet.generate_key().decode()


class CustomerRouterFormTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        with mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": KEY}):
            cls.a = Tenant.objects.create(name="A", slug="a", status="active")
            cls.b = Tenant.objects.create(name="B", slug="b", status="active")
            cls.ra = cls.mk(cls.a, "RA", True)
            cls.rb = cls.mk(cls.b, "RB", True)

    @staticmethod
    def mk(tenant, name, default):
        r = Router(tenant=tenant, name=name, host="10.9.0.1", username="api", is_default=default)
        r.set_password("pw"); r.save(); return r

    def data(self, **kw):
        d = {"name": "N", "phone": "254700000001", "username": "u1", "password": "abcd", "service_type": "hotspot"}
        d.update(kw); return d

    def test_only_own_routers_are_offered(self):
        form = CustomerCreateForm(tenant=self.a)
        self.assertEqual(set(form.fields["mikrotik_router"].queryset), {self.ra})

    def test_other_tenants_router_is_rejected(self):
        form = CustomerCreateForm(self.data(mikrotik_router=self.rb.pk), tenant=self.a)
        self.assertFalse(form.is_valid()); self.assertIn("mikrotik_router", form.errors)

    def test_chosen_router_is_saved(self):
        form = CustomerCreateForm(self.data(mikrotik_router=self.ra.pk), tenant=self.a)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().mikrotik_router, self.ra)

    def test_blank_router_falls_back_to_tenants_default(self):
        form = CustomerCreateForm(self.data(), tenant=self.a)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().mikrotik_router, self.ra)
