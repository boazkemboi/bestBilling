import os
from decimal import Decimal
from unittest import mock

from cryptography.fernet import Fernet
from django.test import TestCase
from django.test import override_settings

from tenants.models import Tenant

from .crypto import decrypt_secret, encrypt_secret
from .forms_integrations import TenantMpesaSettingsForm
from .integration_services import (
    IntegrationError,
    daraja_stk_push,
    dispatch_message,
    queue_customer_message,
)
from .models import (
    Customer,
    TenantMessagingSettings,
    TenantMpesaSettings,
)


@override_settings(MPESA_CALLBACK_URL="https://billing.example.test/api/mpesa/callback/")
class TenantIntegrationTests(TestCase):
    def setUp(self):
        self.encryption_key = Fernet.generate_key().decode("ascii")
        self.env_patch = mock.patch.dict(
            os.environ,
            {"BA_ENCRYPTION_KEYS": self.encryption_key},
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.tenant = Tenant.objects.create(
            name="Integration ISP",
            slug="integration-isp",
            status="active",
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            phone="0712345678",
            username="subscriber",
            password="initial-pass",
            is_active=True,
            messaging_consent=True,
        )

    def test_mpesa_settings_form_encrypts_secrets(self):
        form = TenantMpesaSettingsForm(
            {
                "is_enabled": "on",
                "environment": "sandbox",
                "shortcode": "123456",
                "consumer_key": "consumer-key-value",
                "consumer_secret": "consumer-secret-value",
                "passkey": "passkey-value",
            },
            tenant=self.tenant,
        )

        self.assertTrue(form.is_valid(), form.errors)
        config = form.save()
        self.assertNotEqual(config.consumer_key_encrypted, "consumer-key-value")
        self.assertEqual(decrypt_secret(config.consumer_key_encrypted), "consumer-key-value")
        self.assertNotIn("consumer-key-value", str(config))

    @mock.patch("core.integration_services.requests.post")
    @mock.patch("core.integration_services.requests.get")
    def test_daraja_stk_push_uses_tenant_credentials_and_sanitized_result(
        self,
        get_request,
        post_request,
    ):
        config = TenantMpesaSettings.objects.create(
            tenant=self.tenant,
            environment="sandbox",
            shortcode="123456",
            consumer_key_encrypted=encrypt_secret("tenant-consumer-key"),
            consumer_secret_encrypted=encrypt_secret("tenant-consumer-secret"),
            passkey_encrypted=encrypt_secret("tenant-passkey"),
        )
        token_response = mock.Mock()
        token_response.json.return_value = {"access_token": "temporary-access-token"}
        token_response.raise_for_status.return_value = None
        get_request.return_value = token_response
        push_response = mock.Mock()
        push_response.json.return_value = {"CheckoutRequestID": "ws_CO_test"}
        push_response.raise_for_status.return_value = None
        post_request.return_value = push_response

        result = daraja_stk_push(config, "0712345678", Decimal("100"), "ACCT-123")

        self.assertEqual(result["CheckoutRequestID"], "ws_CO_test")
        get_request.assert_called_once()
        self.assertEqual(
            get_request.call_args.kwargs["auth"],
            ("tenant-consumer-key", "tenant-consumer-secret"),
        )
        payload = post_request.call_args.kwargs["json"]
        self.assertEqual(payload["PartyA"], "254712345678")
        self.assertEqual(payload["Amount"], 100)
        self.assertEqual(payload["BusinessShortCode"], "123456")
        self.assertNotIn("tenant-passkey", str(payload))

    def test_sms_delivery_uses_tenant_settings_and_requires_consent(self):
        config = TenantMessagingSettings.objects.create(
            tenant=self.tenant,
            sms_username="isp-account",
            sms_api_key_encrypted=encrypt_secret("sms-api-key"),
        )
        response = mock.Mock()
        response.json.return_value = {
            "SMSMessageData": {
                "Recipients": [{
                    "statusCode": 101,
                    "messageId": "provider-id",
                }],
            },
        }
        response.raise_for_status.return_value = None
        with mock.patch("core.integration_services.requests.post", return_value=response) as post:
            message = queue_customer_message(
                tenant=self.tenant,
                customer=self.customer,
                channel="sms",
                body="Your service is active.",
                created_by=None,
            )
            result, succeeded, error = dispatch_message(message)

        self.assertTrue(succeeded, error)
        self.assertEqual(result.status, "sent")
        self.assertEqual(result.provider_reference, "provider-id")
        self.assertEqual(post.call_args.kwargs["headers"]["apiKey"], "sms-api-key")
        self.assertEqual(post.call_args.kwargs["data"]["to"], "254712345678")
        self.assertNotIn("sms-api-key", result.error_message)
        self.assertTrue(config.sms_api_key_encrypted)

        self.customer.messaging_consent = False
        self.customer.save(update_fields=["messaging_consent"])
        with self.assertRaises(IntegrationError):
            queue_customer_message(
                tenant=self.tenant,
                customer=self.customer,
                channel="sms",
                body="A follow-up.",
                created_by=None,
            )

    def test_withdrawn_consent_prevents_queued_dispatch(self):
        TenantMessagingSettings.objects.create(
            tenant=self.tenant,
            sms_username="isp-account",
            sms_api_key_encrypted=encrypt_secret("sms-api-key"),
        )
        message = queue_customer_message(
            tenant=self.tenant,
            customer=self.customer,
            channel="sms",
            body="Service message.",
            created_by=None,
        )
        Customer.objects.filter(pk=self.customer.pk).update(messaging_consent=False)

        with mock.patch("core.integration_services.requests.post") as post:
            result, succeeded, error = dispatch_message(message)

        self.assertFalse(succeeded)
        self.assertEqual(error, "Subscriber messaging consent has been withdrawn.")
        self.assertEqual(result.status, "failed")
        post.assert_not_called()

    @mock.patch("core.integration_services.requests.post")
    def test_whatsapp_delivery_uses_tenant_phone_number_and_access_token(self, post_request):
        TenantMessagingSettings.objects.create(
            tenant=self.tenant,
            whatsapp_phone_number_id="987654321",
            whatsapp_access_token_encrypted=encrypt_secret("tenant-whatsapp-token"),
            whatsapp_api_version="v27.0",
        )
        response = mock.Mock()
        response.json.return_value = {"messages": [{"id": "wamid.example"}]}
        response.raise_for_status.return_value = None
        post_request.return_value = response
        message = queue_customer_message(
            tenant=self.tenant,
            customer=self.customer,
            channel="whatsapp",
            body="Your account is active.",
            created_by=None,
        )

        result, succeeded, error = dispatch_message(message)

        self.assertTrue(succeeded, error)
        self.assertEqual(result.provider_reference, "wamid.example")
        self.assertIn(
            "/v27.0/987654321/messages",
            post_request.call_args.args[0],
        )
        self.assertEqual(
            post_request.call_args.kwargs["headers"]["Authorization"],
            "Bearer tenant-whatsapp-token",
        )
        self.assertEqual(
            post_request.call_args.kwargs["json"]["text"]["body"],
            "Your account is active.",
        )

    def test_message_queue_rejects_cross_tenant_customer(self):
        other_tenant = Tenant.objects.create(
            name="Other ISP",
            slug="other-integration-isp",
            status="active",
        )

        with self.assertRaises(IntegrationError):
            queue_customer_message(
                tenant=other_tenant,
                customer=self.customer,
                channel="sms",
                body="Service message.",
                created_by=None,
            )
