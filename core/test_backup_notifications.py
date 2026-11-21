import json
import os
from datetime import timedelta
from unittest import mock

from cryptography.fernet import Fernet
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from tenants.models import Tenant

from .backup_services import (
    BackupRestoreError,
    build_tenant_backup,
    restore_tenant_backup,
)
from .crypto import encrypt_secret
from .forms_customers import CustomerActivationForm
from .models import (
    Customer,
    Package,
    Router,
    TenantMessagingSettings,
    TenantMpesaSettings,
    TenantNotificationSettings,
)
from .notification_services import send_expiry_notifications, send_tenant_notification


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="billing@example.test",
)
class BackupAndNotificationTests(TestCase):
    def setUp(self):
        self.encryption_key = Fernet.generate_key().decode("ascii")
        self.env_patch = mock.patch.dict(
            os.environ,
            {"BA_ENCRYPTION_KEYS": self.encryption_key},
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

        self.tenant = Tenant.objects.create(
            name="Backup Tenant",
            slug="backup-tenant",
            status="active",
        )
        self.package = Package.objects.create(
            tenant=self.tenant,
            name="Monthly hotspot",
            price="100.00",
            duration=timedelta(days=30),
            service_type="hotspot",
        )
        self.router = Router(
            tenant=self.tenant,
            name="Backup router",
            host="10.20.0.1",
            username="router-api",
            is_default=True,
        )
        self.router.set_password("router-secret-value")
        self.router.save()
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Subscriber",
            phone="0712345678",
            username="subscriber-1",
            password="customer-secret-value",
            pppoe_password="pppoe-secret-value",
            package=self.package,
            mikrotik_router=self.router,
            is_active=True,
            messaging_consent=True,
        )
        TenantMpesaSettings.objects.create(
            tenant=self.tenant,
            shortcode="123456",
            consumer_key_encrypted=encrypt_secret("daraja-key-value"),
            consumer_secret_encrypted=encrypt_secret("daraja-secret-value"),
            passkey_encrypted=encrypt_secret("daraja-passkey-value"),
        )
        TenantMessagingSettings.objects.create(
            tenant=self.tenant,
            sms_username="backup-tenant",
            sms_api_key_encrypted=encrypt_secret("sms-secret-value"),
            whatsapp_phone_number_id="123456",
            whatsapp_access_token_encrypted=encrypt_secret("whatsapp-secret-value"),
        )

    def test_backup_excludes_router_subscriber_and_provider_secrets(self):
        backup = build_tenant_backup(self.tenant)
        serialized = json.dumps(backup)

        for secret in (
            "router-secret-value",
            "customer-secret-value",
            "pppoe-secret-value",
            "daraja-key-value",
            "daraja-secret-value",
            "daraja-passkey-value",
            "sms-secret-value",
            "whatsapp-secret-value",
        ):
            self.assertNotIn(secret, serialized)
        self.assertNotIn("password_encrypted", serialized)
        self.assertNotIn("consumer_key_encrypted", serialized)

    def test_restore_adds_missing_customer_inactive_without_passwords(self):
        backup = build_tenant_backup(self.tenant)
        customer_id = self.customer.pk
        self.customer.delete()

        restored = restore_tenant_backup(self.tenant, backup)

        customer = Customer.objects.get(pk=customer_id, tenant=self.tenant)
        self.assertEqual(restored["customers"], 1)
        self.assertFalse(customer.is_active)
        self.assertTrue(customer.credentials_reset_required)
        self.assertNotEqual(customer.password, "customer-secret-value")
        self.assertEqual(customer.pppoe_password, "")
        self.assertEqual(customer.package_id, self.package.pk)
        self.assertEqual(customer.mikrotik_router_id, self.router.pk)
        activation_form = CustomerActivationForm(
            {
                "package": str(self.package.pk),
                "payment_method": "cash",
            },
            tenant=self.tenant,
            customer=customer,
        )
        self.assertFalse(activation_form.is_valid())
        self.assertIn("Reset this subscriber", str(activation_form.non_field_errors()))

    def test_restore_never_reenables_router_or_provider_secrets(self):
        backup = build_tenant_backup(self.tenant)
        router_id = self.router.pk
        self.customer.delete()
        self.router.delete()
        TenantMpesaSettings.objects.filter(tenant=self.tenant).delete()
        TenantMessagingSettings.objects.filter(tenant=self.tenant).delete()

        restored = restore_tenant_backup(self.tenant, backup)

        restored_router = Router.objects.get(pk=router_id, tenant=self.tenant)
        self.assertEqual(restored["routers"], 1)
        self.assertFalse(restored_router.is_enabled)
        self.assertFalse(restored_router.is_default)
        self.assertEqual(restored_router.password_encrypted, "")
        mpesa = TenantMpesaSettings.objects.get(tenant=self.tenant)
        self.assertFalse(mpesa.is_enabled)
        self.assertEqual(mpesa.consumer_key_encrypted, "")
        messaging = TenantMessagingSettings.objects.get(tenant=self.tenant)
        self.assertEqual(messaging.sms_api_key_encrypted, "")
        self.assertEqual(messaging.whatsapp_access_token_encrypted, "")

    def test_restore_rejects_backup_from_another_tenant(self):
        backup = build_tenant_backup(self.tenant)
        other_tenant = Tenant.objects.create(
            name="Other ISP",
            slug="other-backup-tenant",
            status="active",
        )

        with self.assertRaises(BackupRestoreError):
            restore_tenant_backup(other_tenant, backup)

    def test_notification_delivery_is_deduplicated_per_tenant_event(self):
        TenantNotificationSettings.objects.create(
            tenant=self.tenant,
            recipient_emails="ops@example.test",
        )
        kwargs = {
            "tenant": self.tenant,
            "event_type": "payment",
            "dedupe_key": "payment:10:completed",
            "subject": "Payment completed",
            "body": "A payment was completed.",
        }

        first, first_delivered = send_tenant_notification(**kwargs)
        second, second_delivered = send_tenant_notification(**kwargs)

        self.assertEqual(first.pk, second.pk)
        self.assertTrue(first_delivered)
        self.assertFalse(second_delivered)
        self.assertEqual(first.status, "sent")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["ops@example.test"])

    def test_disabled_notification_is_logged_as_skipped(self):
        TenantNotificationSettings.objects.create(
            tenant=self.tenant,
            recipient_emails="ops@example.test",
            payment_notifications=False,
        )

        result = send_tenant_notification(
            tenant=self.tenant,
            event_type="payment",
            dedupe_key="payment:11:completed",
            subject="Payment completed",
            body="A payment was completed.",
        )

        self.assertEqual(result[0].status, "skipped")
        self.assertEqual(mail.outbox, [])

    def test_expiry_command_service_sends_one_notice_for_each_expiry_date(self):
        TenantNotificationSettings.objects.create(
            tenant=self.tenant,
            recipient_emails="ops@example.test",
        )
        self.customer.expiry_date = timezone.now() + timedelta(days=2)
        self.customer.save(update_fields=["expiry_date"])

        first = send_expiry_notifications(days=5, limit=10)
        second = send_expiry_notifications(days=5, limit=10)

        self.assertEqual(first[0], 1)
        self.assertEqual(second[0], 0)
        self.assertEqual(second[2], 1)
        self.assertEqual(len(mail.outbox), 1)
