from django.test import TestCase, override_settings

from core.models import Customer
from tenants.models import Tenant, TenantDomain


@override_settings(ALLOWED_HOSTS=["*"], ENABLE_TEST_VOUCHER=False)
class VoucherTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        tenant = Tenant.objects.create(
            name="Voucher Test ISP",
            slug="voucher-test-isp",
            status="active",
        )
        TenantDomain.objects.create(
            tenant=tenant,
            domain="voucher-test.bestallies.top",
            is_primary=True,
            is_verified=True,
        )

    def test_free_voucher_is_disabled_by_default(self):
        before = Customer.objects.count()
        r = self.client.post("/api/redeem-voucher/", data='{"voucher_code": "FREE123"}',
                             content_type="application/json", HTTP_HOST="voucher-test.bestallies.top")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Customer.objects.count(), before)
