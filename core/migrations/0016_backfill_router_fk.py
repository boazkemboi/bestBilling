from django.db import migrations


def backfill(apps, schema_editor):
    Router = apps.get_model("core", "Router")
    Customer = apps.get_model("core", "Customer")
    Payment = apps.get_model("core", "Payment")
    for r in Router.objects.exclude(legacy_router_id__isnull=True):
        Customer.objects.filter(tenant_id=r.tenant_id, router_id=r.legacy_router_id,
                                mikrotik_router__isnull=True).update(mikrotik_router=r)
        Payment.objects.filter(tenant_id=r.tenant_id, router_id=r.legacy_router_id,
                               mikrotik_router__isnull=True).update(mikrotik_router=r)


class Migration(migrations.Migration):
    dependencies = [("core", "0015_router_fk")]
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
