from django.db import models

class Package(models.Model):
    name = models.CharField(max_length=100)
    price = models.DecimalField(max_digits=8, decimal_places=2)
    speed = models.CharField(max_length=50)  # e.g. "5Mbps"
    duration_days = models.IntegerField()

    def __str__(self):
        return self.name


# core/models.py - Add these fields

class Customer(models.Model):
    name = models.CharField(max_length=100, blank=True)
    phone = models.CharField(max_length=20)
    username = models.CharField(max_length=50, unique=True)
    password = models.CharField(max_length=50)
    account_number = models.CharField(max_length=20, unique=True)
    package = models.ForeignKey(Package, on_delete=models.SET_NULL, null=True, blank=True)

    # New fields for MikroTik tracking
    mac_address = models.CharField(max_length=17, blank=True, null=True)
    ip_address = models.GenericIPAddressField(blank=True, null=True)
    router_id = models.IntegerField(default=2)

    is_active = models.BooleanField(default=False)
    expiry_date = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.username} ({self.phone})"

    def is_expired(self):
        from django.utils import timezone
        return self.expiry_date and timezone.now() > self.expiry_date


class Payment(models.Model):
    PAYMENT_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE)
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    mpesa_code = models.CharField(max_length=50, blank=True, null=True)
    plan_id = models.IntegerField(null=True, blank=True)
    router_id = models.IntegerField(default=2)

    status = models.CharField(max_length=20, choices=PAYMENT_STATUS_CHOICES, default="pending")
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.customer.phone} - {self.amount} ({self.status})"



