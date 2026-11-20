from datetime import timedelta

from django.db import models
from django.db.models import Q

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


def _assign_router(tenant_id, legacy_router_id):
    """Router for a new row: the tenant's router with this legacy id, else its default. Never another tenant's."""
    candidates = Router.objects.filter(tenant_id=tenant_id, is_enabled=True)
    return (candidates.filter(legacy_router_id=legacy_router_id).first()
            or candidates.filter(is_default=True).first())
