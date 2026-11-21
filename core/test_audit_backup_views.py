import json

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from tenants.models import Tenant, TenantDomain, TenantMembership

from .models import TenantAuditEvent


HOST_A = "audit-alpha.example.com"
HOST_B = "audit-bravo.example.com"


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class TenantAuditAndBackupViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tenant_a = Tenant.objects.create(
            name="Audit Alpha",
            slug="audit-alpha",
            status="active",
        )
        cls.tenant_b = Tenant.objects.create(
            name="Audit Bravo",
            slug="audit-bravo",
            status="active",
        )
        for tenant, host in ((cls.tenant_a, HOST_A), (cls.tenant_b, HOST_B)):
            TenantDomain.objects.create(
                tenant=tenant,
                domain=host,
                is_primary=True,
                is_verified=True,
            )
        User = get_user_model()
        cls.owner = User.objects.create_user("audit-owner", password="owner-password-123")
        cls.finance = User.objects.create_user("audit-finance", password="finance-password-123")
        TenantMembership.objects.create(tenant=cls.tenant_a, user=cls.owner, role="owner")
        TenantMembership.objects.create(tenant=cls.tenant_a, user=cls.finance, role="finance")
        TenantAuditEvent.objects.create(
            tenant=cls.tenant_a,
            actor=cls.owner,
            action="customer.created",
            object_type="Customer",
            object_id="1",
            summary="Alpha subscriber created.",
        )
        TenantAuditEvent.objects.create(
            tenant=cls.tenant_b,
            action="customer.created",
            object_type="Customer",
            object_id="2",
            summary="Bravo subscriber created.",
        )

    def setUp(self):
        self.client.force_login(self.owner)

    def test_system_logs_only_show_the_current_tenant(self):
        response = self.client.get("/app/system/logs/", HTTP_HOST=HOST_A)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Alpha subscriber created.")
        self.assertNotContains(response, "Bravo subscriber created.")

    def test_finance_role_cannot_access_system_logs_or_backup(self):
        self.client.force_login(self.finance)

        for path in ("/app/system/logs/", "/app/system/backup/"):
            with self.subTest(path=path):
                response = self.client.get(path, HTTP_HOST=HOST_A)
                self.assertEqual(response.status_code, 403)

    def test_backup_page_and_download_render_for_tenant_owner(self):
        page = self.client.get("/app/system/backup/", HTTP_HOST=HOST_A)
        download = self.client.get("/app/system/backup/download/", HTTP_HOST=HOST_A)

        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Router passwords")
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(download["Cache-Control"], "no-store")
        self.assertEqual(json.loads(download.content)["tenant_id"], str(self.tenant_a.pk))

    def test_integration_settings_pages_render(self):
        for path in (
            "/app/settings/payment/",
            "/app/settings/messaging/",
            "/app/settings/notifications/",
        ):
            with self.subTest(path=path):
                response = self.client.get(path, HTTP_HOST=HOST_A)
                self.assertEqual(response.status_code, 200)
