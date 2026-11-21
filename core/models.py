import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class PlatformMpesaSettings(models.Model):
    ENVIRONMENT_CHOICES = [
        ("sandbox", "Sandbox"),
        ("production", "Production"),
    ]

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    is_enabled = models.BooleanField(default=False)
    environment = models.CharField(max_length=12, choices=ENVIRONMENT_CHOICES, default="production")
    shortcode = models.CharField(max_length=20, blank=True)
    consumer_key_encrypted = models.TextField(blank=True)
    consumer_secret_encrypted = models.TextField(blank=True)
    passkey_encrypted = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class TenantReactivationRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RESOLVED = "resolved", "Resolved"

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="reactivation_requests",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="tenant_reactivation_requests",
    )
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_tenant_reactivation_requests",
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant"],
                condition=Q(status="pending"),
                name="one_pending_reactivation_per_tenant",
            ),
        ]


SERVICE_CHOICES = [
    ("hotspot", "Hotspot"),
    ("pppoe", "PPPoE"),
]


# =========================
# PACKAGE / PLANS
# =========================
class Package(models.Model):
    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.PROTECT, related_name="packages")
    name = models.CharField(max_length=100)
    price = models.DecimalField(max_digits=8, decimal_places=2)

    speed = models.CharField(max_length=50, blank=True, null=True)
    duration = models.DurationField()

    code = models.CharField(max_length=20, blank=True, null=True)
    is_active = models.BooleanField(default=True)

    # --- NEW ---
    service_type = models.CharField(max_length=10, choices=SERVICE_CHOICES, default="hotspot")
    # Name of the profile on the router: /ip hotspot user profile  OR  /ppp profile
    mikrotik_profile = models.CharField(max_length=50, default="default")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "code"],
                condition=Q(code__isnull=False) & ~Q(code=""),
                name="unique_package_code_per_tenant",
            ),
        ]

    def __str__(self):
        return f"{self.name} [{self.service_type}] - {self.price}"


class Customer(models.Model):
    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.PROTECT, related_name="customers")
    name = models.CharField(max_length=100, blank=True)
    phone = models.CharField(max_length=20)
    username = models.CharField(max_length=50)
    password = models.CharField(max_length=128, default="1234")
    credentials_reset_required = models.BooleanField(default=False)
    messaging_consent = models.BooleanField(
        default=False,
        help_text="Subscriber has agreed to receive service messages.",
    )
    account_number = models.CharField(max_length=20, null=True, blank=True)
    package = models.ForeignKey(Package, on_delete=models.SET_NULL, null=True, blank=True)

    mac_address = models.CharField(max_length=17, blank=True, null=True)
    ip_address = models.GenericIPAddressField(blank=True, null=True)
    router_id = models.IntegerField(default=2)
    mikrotik_router = models.ForeignKey("core.Router", on_delete=models.PROTECT, null=True, blank=True, related_name="customers")

    # --- NEW ---
    service_type = models.CharField(max_length=10, choices=SERVICE_CHOICES, default="hotspot")
    pppoe_username = models.CharField(max_length=50, null=True, blank=True)
    pppoe_password = models.CharField(max_length=128, blank=True, default="")

    is_active = models.BooleanField(default=False)
    expiry_date = models.DateTimeField(null=True, blank=True)
    custom_fields = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "username"], name="unique_customer_username_per_tenant"),
            models.UniqueConstraint(
                fields=["tenant", "account_number"],
                condition=Q(account_number__isnull=False) & ~Q(account_number=""),
                name="unique_customer_account_per_tenant",
            ),
            models.UniqueConstraint(
                fields=["tenant", "pppoe_username"],
                condition=Q(pppoe_username__isnull=False) & ~Q(pppoe_username=""),
                name="unique_customer_pppoe_username_per_tenant",
            ),
        ]

    def __str__(self):
        return f"{self.username} ({self.phone})"

    def save(self, *args, **kwargs):
        if self.mikrotik_router_id is None and self.tenant_id and kwargs.get("update_fields") is None:
            self.mikrotik_router = _assign_router(self.tenant_id, self.router_id)
        super().save(*args, **kwargs)

    def is_expired(self):
        from django.utils import timezone
        return bool(self.expiry_date and timezone.now() > self.expiry_date)



class Payment(models.Model):
    PAYMENT_STATUS_CHOICES = [
        ("pending", "Pending"),
        ("completed", "Completed"),
        ("failed", "Failed"),
    ]

    ROUTER_SYNC_CHOICES = [
        ("not_required", "Not Required"),
        ("pending", "Pending"),
        ("succeeded", "Succeeded"),
        ("failed", "Failed"),
    ]

    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.PROTECT, related_name="isp_payments")
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE)
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    PAYMENT_METHOD_CHOICES = [
        ("mpesa", "M-Pesa"),
        ("cash", "Cash"),
        ("bank", "Bank"),
        ("other", "Other"),
    ]

    payment_method = models.CharField(
        max_length=20,
        choices=PAYMENT_METHOD_CHOICES,
        default="mpesa",
    )
    payment_reference = models.CharField(
        max_length=100,
        blank=True,
    )
    mpesa_code = models.CharField(max_length=50, blank=True, null=True)
    package = models.ForeignKey(
        Package,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    router_id = models.IntegerField(default=2)
    mikrotik_router = models.ForeignKey("core.Router", on_delete=models.PROTECT, null=True, blank=True, related_name="payments")

    status = models.CharField(
        max_length=20,
        choices=PAYMENT_STATUS_CHOICES,
        default="pending",
    )

    router_sync_status = models.CharField(
        max_length=20,
        choices=ROUTER_SYNC_CHOICES,
        default="not_required",
        db_index=True,
    )

    checkout_request_id = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    def save(self, *args, **kwargs):
        if self.mikrotik_router_id is None and kwargs.get("update_fields") is None:
            if self.customer_id and self.customer.mikrotik_router_id:
                self.mikrotik_router_id = self.customer.mikrotik_router_id
            elif self.tenant_id:
                self.mikrotik_router = _assign_router(self.tenant_id, self.router_id)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.customer.phone} - {self.amount} ({self.status})"


class TenantVoucher(models.Model):
    STATUS_CHOICES = [
        ("unused", "Unused"),
        ("redeemed", "Redeemed"),
        ("expired", "Expired"),
        ("revoked", "Revoked"),
    ]

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.PROTECT,
        related_name="vouchers",
    )
    package = models.ForeignKey(
        Package,
        on_delete=models.PROTECT,
        related_name="vouchers",
    )
    router = models.ForeignKey(
        "core.Router",
        on_delete=models.PROTECT,
        related_name="vouchers",
    )
    customer = models.ForeignKey(
        Customer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="redeemed_vouchers",
    )
    batch_id = models.UUIDField(default=uuid.uuid4, db_index=True)
    batch_name = models.CharField(max_length=100, blank=True)
    code_hash = models.CharField(max_length=64)
    code_suffix = models.CharField(max_length=4)
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default="unused",
        db_index=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_isp_vouchers",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    redeemed_at = models.DateTimeField(null=True, blank=True)
    router_sync_status = models.CharField(
        max_length=20,
        choices=Payment.ROUTER_SYNC_CHOICES,
        default="not_required",
    )

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "code_hash"],
                name="unique_voucher_hash_per_tenant",
            ),
        ]


class TenantCustomerField(models.Model):
    FIELD_TYPE_CHOICES = [
        ("text", "Text"),
        ("number", "Number"),
        ("date", "Date"),
        ("boolean", "Yes / no"),
        ("choice", "Dropdown"),
    ]

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="customer_fields",
    )
    label = models.CharField(max_length=80)
    slug = models.SlugField(max_length=40)
    field_type = models.CharField(max_length=10, choices=FIELD_TYPE_CHOICES)
    options = models.JSONField(default=list, blank=True)
    is_required = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    position = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["position", "label"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "slug"],
                name="unique_customer_field_slug_per_tenant",
            ),
        ]

    def __str__(self):
        return self.label


class TenantMpesaSettings(models.Model):
    ENVIRONMENT_CHOICES = [
        ("sandbox", "Sandbox"),
        ("production", "Production"),
    ]

    tenant = models.OneToOneField(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="mpesa_settings",
    )
    is_enabled = models.BooleanField(default=True)
    environment = models.CharField(
        max_length=12,
        choices=ENVIRONMENT_CHOICES,
        default="sandbox",
    )
    shortcode = models.CharField(max_length=20)
    consumer_key_encrypted = models.TextField(blank=True)
    consumer_secret_encrypted = models.TextField(blank=True)
    passkey_encrypted = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class TenantMessagingSettings(models.Model):
    tenant = models.OneToOneField(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="messaging_settings",
    )
    sms_username = models.CharField(max_length=100, blank=True)
    sms_api_key_encrypted = models.TextField(blank=True)
    sms_sender_id = models.CharField(max_length=16, blank=True)
    whatsapp_phone_number_id = models.CharField(max_length=100, blank=True)
    whatsapp_access_token_encrypted = models.TextField(blank=True)
    whatsapp_api_version = models.CharField(max_length=8, default="v27.0")
    updated_at = models.DateTimeField(auto_now=True)


class TenantNotificationSettings(models.Model):
    tenant = models.OneToOneField(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="notification_settings",
    )
    recipient_emails = models.TextField(blank=True)
    payment_notifications = models.BooleanField(default=True)
    expiring_customer_notifications = models.BooleanField(default=True)
    router_failure_notifications = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)


class TenantNotificationLog(models.Model):
    EVENT_TYPE_CHOICES = [
        ("payment", "Payment"),
        ("customer_expiry", "Customer expiry"),
        ("router_failure", "Router failure"),
    ]
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("processing", "Processing"),
        ("sent", "Sent"),
        ("failed", "Failed"),
        ("skipped", "Skipped"),
    ]

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.PROTECT,
        related_name="notification_logs",
    )
    customer = models.ForeignKey(
        Customer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notification_logs",
    )
    event_type = models.CharField(max_length=32, choices=EVENT_TYPE_CHOICES, db_index=True)
    dedupe_key = models.CharField(max_length=160)
    recipient = models.TextField(blank=True)
    subject = models.CharField(max_length=200)
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default="pending",
        db_index=True,
    )
    error_message = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "dedupe_key"],
                name="unique_notification_dedupe_per_tenant",
            ),
        ]


class TenantMessage(models.Model):
    CHANNEL_CHOICES = [
        ("sms", "SMS"),
        ("whatsapp", "WhatsApp"),
    ]
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("processing", "Processing"),
        ("sent", "Accepted by provider"),
        ("failed", "Failed"),
    ]

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.PROTECT,
        related_name="messages",
    )
    customer = models.ForeignKey(
        Customer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="outbound_messages",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_isp_messages",
    )
    channel = models.CharField(max_length=12, choices=CHANNEL_CHOICES)
    recipient = models.CharField(max_length=32)
    body = models.TextField()
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default="pending",
        db_index=True,
    )
    provider_reference = models.CharField(max_length=150, blank=True)
    error_message = models.CharField(max_length=300, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class TenantAuditEvent(models.Model):
    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.PROTECT,
        related_name="audit_events",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="isp_audit_events",
    )
    action = models.CharField(max_length=80, db_index=True)
    object_type = models.CharField(max_length=80, blank=True)
    object_id = models.CharField(max_length=80, blank=True)
    summary = models.CharField(max_length=300)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]



# =========================
# TENANT-OWNED MIKROTIK ROUTERS
# =========================
from django.core.validators import MaxValueValidator, MinValueValidator  # noqa: E402

from .crypto import decrypt_secret, encrypt_secret  # noqa: E402
from .router_validators import validate_router_host  # noqa: E402


class Router(models.Model):
    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.PROTECT, related_name="routers")
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=255, blank=True)

    host = models.CharField(max_length=253, validators=[validate_router_host])
    api_port = models.PositiveIntegerField(default=8728, validators=[MinValueValidator(1), MaxValueValidator(65535)])
    use_ssl = models.BooleanField(default=False)
    username = models.CharField(max_length=64)
    password_encrypted = models.TextField(blank=True, editable=False)

    is_enabled = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)
    # Maps the legacy integer router_id on Customer/Payment to this router.
    legacy_router_id = models.PositiveIntegerField(null=True, blank=True)

    last_test_at = models.DateTimeField(null=True, blank=True)
    last_test_ok = models.BooleanField(null=True, blank=True)
    last_test_message = models.CharField(max_length=200, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "name"], name="unique_router_name_per_tenant"),
            models.UniqueConstraint(
                fields=["tenant", "legacy_router_id"],
                condition=Q(legacy_router_id__isnull=False),
                name="unique_router_legacy_id_per_tenant",
            ),
            models.UniqueConstraint(
                fields=["tenant"], condition=Q(is_default=True),
                name="one_default_router_per_tenant",
            ),
        ]

    def __str__(self):
        return self.name

    def set_password(self, raw):
        self.password_encrypted = encrypt_secret(raw)

    def get_password(self):
        """Decrypt for the connection layer ONLY. Never log, render or return this."""
        return decrypt_secret(self.password_encrypted)

    @property
    def has_password(self):
        return bool(self.password_encrypted)


class HotspotPortalSettings(models.Model):
    COLOR_CHOICES = [
        ("green", "Green"),
        ("brown", "Brown"),
        ("orange", "Orange"),
        ("red", "Red"),
        ("blue", "Blue"),
        ("black", "Black"),
        ("yellow", "Yellow"),
        ("pink", "Pink"),
        ("purple", "Purple"),
        ("teal", "Teal"),
        ("cyan", "Cyan"),
        ("lime", "Lime"),
        ("indigo", "Indigo"),
        ("gray", "Gray"),
        ("white", "White"),
    ]
    CARD_SHAPE_CHOICES = [
        ("square", "Square"),
        ("rectangle", "Rectangle"),
        ("circle", "Circle"),
        ("oval", "Oval"),
    ]
    PACKAGE_DISPLAY_CHOICES = [
        ("auto", "Automatically show active hotspot packages"),
        ("manual", "Manually edit plans in the downloaded file"),
    ]

    router = models.OneToOneField(
        Router,
        on_delete=models.CASCADE,
        related_name="hotspot_portal_settings",
    )
    portal_title = models.CharField(max_length=100)
    description = models.CharField(max_length=200, blank=True)
    color_scheme = models.CharField(
        max_length=16,
        choices=COLOR_CHOICES,
        default="orange",
    )
    card_shape = models.CharField(
        max_length=16,
        choices=CARD_SHAPE_CHOICES,
        default="oval",
    )
    package_display_mode = models.CharField(
        max_length=16,
        choices=PACKAGE_DISPLAY_CHOICES,
        default="auto",
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.portal_title} ({self.router})"


def _assign_router(tenant_id, legacy_router_id):
    """Router for a new row: the tenant's router with this legacy id, else its default. Never another tenant's."""
    candidates = Router.objects.filter(tenant_id=tenant_id, is_enabled=True)
    return (candidates.filter(legacy_router_id=legacy_router_id).first()
            or candidates.filter(is_default=True).first())
