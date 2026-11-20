import csv
import io

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from core.models import Customer, Payment
from tenants.models import Tenant, TenantDomain, TenantMembership

HOST_A, HOST_B = "isp-a.example.com", "isp-b.example.com"


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class ExportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        U = get_user_model()
        cls.a = Tenant.objects.create(name="A", slug="a", status="active")
        cls.b = Tenant.objects.create(name="B", slug="b", status="active")
        TenantDomain.objects.create(tenant=cls.a, domain=HOST_A, is_primary=True, is_verified=True)
        TenantDomain.objects.create(tenant=cls.b, domain=HOST_B, is_primary=True, is_verified=True)
        cls.users = {}
        for role in ("owner", "support", "finance"):
            cls.users[role] = U.objects.create_user(f"{role}_a", password="x")
            TenantMembership.objects.create(tenant=cls.a, user=cls.users[role], role=role)
        ca = Customer.objects.create(tenant=cls.a, username="ua", phone="254700000001", name="=cmd()",
                                     password="secretpw-A", pppoe_password="pppoe-secret",
                                     service_type="pppoe", pppoe_username="ua", is_active=True)
        cb = Customer.objects.create(tenant=cls.b, username="ub", phone="254700000002", name="Bee")
        Payment.objects.create(tenant=cls.a, customer=ca, amount=10, status="completed", mpesa_code="QWEA123")
        Payment.objects.create(tenant=cls.b, customer=cb, amount=10, status="completed", mpesa_code="QWEB456")

    def get(self, role, path, **extra):
        self.client.force_login(self.users[role])
        return self.client.get(path, HTTP_HOST=HOST_A, **extra)

    def test_customers_csv_scoped_safe_and_secret_free(self):
        r = self.get("support", "/app/export/customers.csv")
        self.assertEqual(r.status_code, 200); self.assertIn("text/csv", r["Content-Type"])
        body = r.content.decode()
        self.assertIn("ua", body); self.assertNotIn("ub", body)
        self.assertNotIn("secretpw-A", body); self.assertNotIn("pppoe-secret", body)
        self.assertNotIn("password", body.splitlines()[0].lower())
        rows = list(csv.reader(io.StringIO(body)))
        self.assertIn("'=cmd()", [c for row in rows for c in row])

    def test_payments_csv_scoped_and_filtered(self):
        body = self.get("finance", "/app/export/payments.csv").content.decode()
        self.assertIn("QWEA123", body); self.assertNotIn("QWEB456", body)
        empty = self.get("finance", "/app/export/payments.csv?from=2999-01-01").content.decode()
        self.assertEqual(len(empty.strip().splitlines()), 1)

    def test_role_restrictions(self):
        self.assertEqual(self.get("finance", "/app/export/customers.csv").status_code, 403)
        self.assertEqual(self.get("support", "/app/export/payments.csv").status_code, 403)
        self.assertEqual(self.get("owner", "/app/export/payments.csv").status_code, 200)

    def test_anonymous_redirected(self):
        for p in ("customers", "payments"):
            self.assertEqual(self.client.get(f"/app/export/{p}.csv", HTTP_HOST=HOST_A).status_code, 302)
