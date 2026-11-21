from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tenants", "0002_remove_tenantpayment_unique_tenant_provider_reference_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="logo_url",
            field=models.URLField(blank=True),
        ),
    ]
