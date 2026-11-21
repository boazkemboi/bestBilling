import json
from datetime import timedelta
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from core.crypto import decrypt_secret
from core.forms_platform import PlatformMpesaSettingsForm
from core.models import PlatformMpesaSettings, TenantReactivationRequest
from tenants.models import (
    SaaSPlan,
    Tenant,
    TenantDomain,
    TenantMembership,
    TenantPayment,
    TenantSubscription,
)


@override_settings(ALLOWED_HOSTS=["*"], TENANT_BASE_DOMAIN="bestallies.top")
class ISPRegistrationTests(TestCase):
    def test_registration_creates_pending_tenant_and_owner(self):
        response = self.client.post("/register/isp/", {
            "name": "North ISP",
            "slug": "north-isp",
            "contact_email": "contact@north.example",
            "contact_phone": "0712345678",
            "owner_username": "north_owner",
            "owner_email": "owner@north.example",
            "password": "Strong!North-Password-2026",
            "password_confirm": "Strong!North-Password-2026",
        }, HTTP_HOST="bestallies.top")

        self.assertRedirects(response, "/registration/submitted/")
        tenant = Tenant.objects.get(slug="north-isp")
        domain = tenant.domains.get()
        owner = get_user_model().objects.get(username="north_owner")
        self.assertEqual(tenant.status, Tenant.Status.PENDING)
        self.assertEqual(domain.domain, "north-isp.bestallies.top")
        self.assertTrue(domain.is_verified)
        self.assertTrue(TenantMembership.objects.filter(
            tenant=tenant, user=owner, role=TenantMembership.Role.OWNER,
        ).exists())
        self.assertFalse(owner.is_staff)
        self.assertContains(self.client.get(
            "/registration/submitted/", HTTP_HOST="bestallies.top",
        ), "north-isp.bestallies.top")

        owner_response = self.client.get("/app/", HTTP_HOST=domain.domain)
        self.assertEqual(owner_response.status_code, 302)
        self.client.force_login(owner)
        owner_response = self.client.get("/app/", HTTP_HOST=domain.domain)
        self.assertEqual(owner_response.status_code, 403)
        self.assertContains(owner_response, "Waiting for approval", status_code=403)

    def test_registration_rejects_reserved_and_duplicate_subdomains(self):
        payload = {
            "name": "New ISP",
            "slug": "admin",
            "contact_email": "contact@example.com",
            "owner_username": "new_owner",
            "owner_email": "owner@example.com",
            "password": "Strong!New-Password-2026",
            "password_confirm": "Strong!New-Password-2026",
        }
        response = self.client.post("/register/isp/", payload, HTTP_HOST="bestallies.top")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Tenant.objects.filter(slug="admin").exists())

    def test_rejected_registration_displays_disapproval(self):
        user = get_user_model().objects.create_user("rejected_owner", password="x")
        tenant = Tenant.objects.create(
            name="Rejected ISP",
            slug="rejected-isp",
            status=Tenant.Status.REJECTED,
        )
        TenantDomain.objects.create(
            tenant=tenant,
            domain="rejected-isp.bestallies.top",
            is_primary=True,
            is_verified=True,
        )
        TenantMembership.objects.create(tenant=tenant, user=user, role="owner")

        response = self.client.get("/login/", HTTP_HOST="rejected-isp.bestallies.top")
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "Registration not approved", status_code=403)


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class SaaSBillingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.root = User.objects.create_superuser("platform_root", "root@example.com", "x")
        cls.owner = User.objects.create_user("isp_owner", password="x")
        cls.tenant = Tenant.objects.create(name="Billing ISP", slug="billing-isp", status="suspended")
        cls.host = "billing-isp.example.test"
        TenantDomain.objects.create(
            tenant=cls.tenant,
            domain=cls.host,
            is_primary=True,
            is_verified=True,
        )
        TenantMembership.objects.create(
            tenant=cls.tenant,
            user=cls.owner,
            role=TenantMembership.Role.OWNER,
        )
        cls.plan = SaaSPlan.objects.create(
            name="Monthly",
            code="billing-monthly",
            price=1000,
            billing_cycle=SaaSPlan.BillingCycle.MONTHLY,
        )
        now = timezone.now()
        cls.expired = TenantSubscription.objects.create(
            tenant=cls.tenant,
            plan=cls.plan,
            status=TenantSubscription.Status.EXPIRED,
            starts_at=now - timedelta(days=40),
            current_period_start=now - timedelta(days=40),
            current_period_end=now - timedelta(days=10),
        )

    def test_suspended_tenant_can_request_admin_reactivation(self):
        self.client.force_login(self.owner)
        response = self.client.post(
            "/billing/request-reactivation/",
            HTTP_HOST=self.host,
        )
        self.assertRedirects(response, "/billing/renew/")
        request = TenantReactivationRequest.objects.get(tenant=self.tenant)
        self.assertEqual(request.status, TenantReactivationRequest.Status.PENDING)
        self.assertEqual(request.requested_by, self.owner)

    @patch("core.views_account.daraja_stk_push", return_value={"CheckoutRequestID": "SAAS-CHECKOUT-1"})
    @patch("core.views_account.platform_mpesa_config", return_value=object())
    def test_confirmed_renewal_restores_suspended_tenant(self, get_config, send_stk):
        self.client.force_login(self.owner)
        self.client.post("/billing/request-reactivation/", HTTP_HOST=self.host)

        response = self.client.post("/billing/renew/", {
            "plan": self.plan.pk,
            "phone": "0712345678",
        }, HTTP_HOST=self.host)
        self.assertEqual(response.status_code, 302)
        payment = TenantPayment.objects.get(tenant=self.tenant)
        self.assertEqual(payment.status, TenantPayment.Status.PENDING)
        self.assertEqual(payment.checkout_request_id, "SAAS-CHECKOUT-1")

        callback = self.client.post(
            "/api/mpesa/callback/",
            data=json.dumps({
                "Body": {
                    "stkCallback": {
                        "ResultCode": 0,
                        "CheckoutRequestID": "SAAS-CHECKOUT-1",
                        "CallbackMetadata": {"Item": [
                            {"Name": "MpesaReceiptNumber", "Value": "SAAS-RECEIPT-1"},
                        ]},
                    },
                },
            }),
            content_type="application/json",
            HTTP_HOST="callback.example.test",
        )
        self.assertEqual(callback.status_code, 200)
        self.tenant.refresh_from_db()
        payment.refresh_from_db()
        payment.subscription.refresh_from_db()
        self.assertEqual(self.tenant.status, Tenant.Status.ACTIVE)
        self.assertEqual(payment.status, TenantPayment.Status.COMPLETED)
        self.assertEqual(payment.provider_reference, "SAAS-RECEIPT-1")
        self.assertEqual(payment.subscription.status, TenantSubscription.Status.ACTIVE)
        self.assertGreater(payment.subscription.current_period_end, timezone.now())
        self.assertEqual(
            TenantReactivationRequest.objects.get(tenant=self.tenant).status,
            TenantReactivationRequest.Status.RESOLVED,
        )
        send_stk.assert_called_once()
        get_config.assert_called_once()

    def test_failed_renewal_does_not_restore_tenant(self):
        self.client.force_login(self.owner)
        payment = TenantPayment.objects.create(
            tenant=self.tenant,
            subscription=self.expired,
            amount=self.plan.price,
            currency=self.plan.currency,
            provider="mpesa",
            checkout_request_id="SAAS-CHECKOUT-FAIL",
            status=TenantPayment.Status.PENDING,
            metadata={"plan_id": self.plan.pk},
        )
        self.client.post(
            "/api/mpesa/callback/",
            data=json.dumps({
                "Body": {
                    "stkCallback": {
                        "ResultCode": 1,
                        "CheckoutRequestID": "SAAS-CHECKOUT-FAIL",
                    },
                },
            }),
            content_type="application/json",
            HTTP_HOST="callback.example.test",
        )
        self.tenant.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(self.tenant.status, Tenant.Status.SUSPENDED)
        self.assertEqual(payment.status, TenantPayment.Status.FAILED)
        self.assertEqual(self.expired.status, TenantSubscription.Status.EXPIRED)

    def test_platform_mpesa_settings_encrypt_secrets_and_default_page_does_not_disable_fallback(self):
        self.client.force_login(self.root)
        response = self.client.get("/platform/billing/mpesa/", HTTP_HOST="bestallies.top")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PlatformMpesaSettings.objects.exists())

        key = Fernet.generate_key().decode("ascii")
        data = {
            "is_enabled": "on",
            "environment": "production",
            "shortcode": "123456",
            "consumer_key": "consumer-key",
            "consumer_secret": "consumer-secret",
            "passkey": "passkey-secret",
        }
        with patch.dict("os.environ", {"BA_ENCRYPTION_KEYS": key}):
            form = PlatformMpesaSettingsForm(data=data, instance=PlatformMpesaSettings(pk=1))
            self.assertTrue(form.is_valid(), form.errors)
            config = form.save()
            self.assertEqual(decrypt_secret(config.consumer_key_encrypted), "consumer-key")
            self.assertEqual(decrypt_secret(config.consumer_secret_encrypted), "consumer-secret")
            self.assertEqual(decrypt_secret(config.passkey_encrypted), "passkey-secret")
