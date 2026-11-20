from django.db import migrations

SLUG = "bestallies"


def backfill(apps, schema_editor):
    Tenant = apps.get_model("tenants", "Tenant")
    TenantDomain = apps.get_model("tenants", "TenantDomain")
    Package = apps.get_model("core", "Package")
    Customer = apps.get_model("core", "Customer")
    Payment = apps.get_model("core", "Payment")

    tenant, _ = Tenant.objects.get_or_create(
        slug=SLUG,
        defaults={
            "name": "BestAllies Technologies",
            "legal_name": "BestAllies Technologies",
            "contact_email": "bestallies254@gmail.com",
            "contact_phone": "0726096491",
            "status": "active",
        },
    )
    TenantDomain.objects.get_or_create(
        domain="bestallies.top",
        defaults={"tenant": tenant, "is_primary": True, "is_verified": True},
    )

    # Only rows with no owner are touched, so re-running changes nothing.
    Package.objects.filter(tenant__isnull=True).update(tenant=tenant)
    Customer.objects.filter(tenant__isnull=True).update(tenant=tenant)
    Payment.objects.filter(tenant__isnull=True).update(tenant=tenant)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0011_tenant_fk_nullable"),
        ("tenants", "0002_remove_tenantpayment_unique_tenant_provider_reference_and_more"),
    ]
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
