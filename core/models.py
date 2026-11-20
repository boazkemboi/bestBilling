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
    mpesa_code = models.CharField(max_length=50, blank=True, null=True)
    package = models.ForeignKey(
        Package,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    router_id = models.IntegerField(default=2)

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

    def __str__(self):
        return f"{self.customer.phone} - {self.amount} ({self.status})"

