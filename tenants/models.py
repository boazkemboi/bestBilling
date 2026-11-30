
import uuid
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import models
from django.db.models import Q


class Tenant(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACTIVE = "active", "Active"
        SUSPENDED = "suspended", "Suspended"
        CLOSED = "closed", "Closed"
        REJECTED = "rejected", "Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=150)
    legal_name = models.CharField(max_length=200, blank=True)
    slug = models.SlugField(max_length=80, unique=True)

    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=20, blank=True)
    logo_url = models.URLField(blank=True)
    needs_subscription = models.BooleanField(default=False)

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )

    timezone = models.CharField(max_length=50, default="Africa/Nairobi")
    currency = models.CharField(max_length=3, default="KES")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class TenantDomain(models.Model):
    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="domains",
    )
    domain = models.CharField(max_length=253, unique=True)
    is_primary = models.BooleanField(default=False)
    is_verified = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant"],
                condition=Q(is_primary=True),
                name="one_primary_domain_per_tenant",
            ),
        ]

    def clean(self):
        super().clean()

        if not self.domain:
            return

        self.domain = self.domain.strip().lower().rstrip(".")

        # Accept a hostname only, not a URL, path, port or credentials.
        if any(char in self.domain for char in "/:@?#"):
            raise ValidationError({
                "domain": "Enter a hostname without a scheme, path or port."
            })

        try:
            URLValidator(schemes=["https"])(
                f"https://{self.domain}"
            )
        except ValidationError:
            raise ValidationError({
                "domain": "Enter a valid domain or subdomain."
            })

        parsed = urlsplit(f"https://{self.domain}")

        if parsed.hostname != self.domain or not parsed.netloc:
            raise ValidationError({
                "domain": "Enter a valid hostname."
            })

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.domain


class TenantMembership(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        ADMIN = "admin", "Administrator"
        SUPPORT = "support", "Support"
        FINANCE = "finance", "Finance"

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tenant_memberships",
    )
    role = models.CharField(max_length=20, choices=Role.choices)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "user"],
                name="unique_user_per_tenant",
            ),
        ]

    def __str__(self):
        return f"{self.user} - {self.tenant} ({self.role})"


class SaaSPlan(models.Model):
    class BillingCycle(models.TextChoices):
        MONTHLY = "monthly", "Monthly"
        ANNUAL = "annual", "Annual"

    name = models.CharField(max_length=100)
    code = models.SlugField(max_length=50, unique=True)
    description = models.TextField(blank=True)

    price = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default="KES")
    billing_cycle = models.CharField(
        max_length=10,
        choices=BillingCycle.choices,
        default=BillingCycle.MONTHLY,
    )

    max_customers = models.PositiveIntegerField(default=100)
    max_routers = models.PositiveIntegerField(default=2)
    max_staff = models.PositiveIntegerField(default=3)

    features = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    is_popular = models.BooleanField(
        default=False,
        help_text="Highlight this plan on the public pricing page.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["price"]
        constraints = [
            models.UniqueConstraint(
                fields=["is_popular"],
                condition=Q(is_popular=True),
                name="one_popular_saas_plan",
            ),
        ]

    def __str__(self):
        return self.name


class TenantSubscription(models.Model):
    class Status(models.TextChoices):
        TRIALING = "trialing", "Trialing"
        ACTIVE = "active", "Active"
        PAST_DUE = "past_due", "Past Due"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"

    CURRENT_STATUSES = [
        Status.TRIALING,
        Status.ACTIVE,
        Status.PAST_DUE,
    ]

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.PROTECT,
        related_name="subscriptions",
    )
    plan = models.ForeignKey(
        SaaSPlan,
        on_delete=models.PROTECT,
        related_name="subscriptions",
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.TRIALING,
        db_index=True,
    )

    starts_at = models.DateTimeField()
    current_period_start = models.DateTimeField()
    current_period_end = models.DateTimeField()
    trial_end = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    auto_renew = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant"],
                condition=Q(status__in=["trialing", "active", "past_due"]),
                name="one_current_subscription_per_tenant",
            ),
        ]

    def __str__(self):
        return f"{self.tenant} - {self.plan}"


class TenantPayment(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.PROTECT,
        related_name="payments",
    )
    subscription = models.ForeignKey(
        TenantSubscription,
        on_delete=models.PROTECT,
        related_name="payments",
        null=True,
        blank=True,
    )

    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default="KES")
    provider = models.CharField(max_length=30, default="mpesa")

    provider_reference = models.CharField(
        max_length=100,
        null=True,
        blank=True,
    )
    checkout_request_id = models.CharField(
        max_length=100,
        null=True,
        blank=True,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )

    metadata = models.JSONField(default=dict, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "provider", "provider_reference"],
                condition=(
                    Q(provider_reference__isnull=False)
                    & ~Q(provider_reference="")
                ),
                name="unique_tenant_provider_reference",
            ),
            models.UniqueConstraint(
                fields=["tenant", "provider", "checkout_request_id"],
                condition=(
                    Q(checkout_request_id__isnull=False)
                    & ~Q(checkout_request_id="")
                ),
                name="unique_tenant_checkout_request",
            ),
        ]

    def clean(self):
        super().clean()

        if (
            self.subscription_id
            and self.tenant_id
            and self.subscription.tenant_id != self.tenant_id
        ):
            raise ValidationError({
                "subscription": (
                    "The subscription must belong to the same tenant."
                )
            })

    def __str__(self):
        return f"{self.tenant} - {self.amount} {self.currency}"

