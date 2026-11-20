from django.core.management.base import BaseCommand, CommandError

from core import mikrotik_pppoe as legacy
from core.models import Router
from tenants.models import Tenant


class Command(BaseCommand):
    help = ("Create a tenant's first Router from the live legacy global MikroTik configuration. "
            "Dry run unless --apply is given. Never prints the password.")

    def add_arguments(self, parser):
        parser.add_argument("--tenant", default="bestallies")
        parser.add_argument("--name", default="Main router")
        parser.add_argument("--legacy-id", type=int, default=2)
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **o):
        try:
            tenant = Tenant.objects.get(slug=o["tenant"])
        except Tenant.DoesNotExist:
            raise CommandError("Tenant not found.")
        if Router.objects.filter(tenant=tenant, legacy_router_id=o["legacy_id"]).exists():
            self.stdout.write("Already imported; nothing to do.")
            return
        if not legacy.ROUTER_PASS:
            raise CommandError("The legacy configuration has no password set.")
        self.stdout.write(f"Tenant: {tenant.slug} | name: {o['name']} | host: {legacy.ROUTER_HOST} "
                          f"| port: {legacy.ROUTER_PORT} | user: {legacy.ROUTER_USER} | password: present")
        if not o["apply"]:
            self.stdout.write(self.style.WARNING("DRY RUN: re-run with --apply to create it."))
            return
        router = Router(
            tenant=tenant, name=o["name"], host=legacy.ROUTER_HOST, api_port=legacy.ROUTER_PORT,
            username=legacy.ROUTER_USER, legacy_router_id=o["legacy_id"],
            is_default=not Router.objects.filter(tenant=tenant, is_default=True).exists(),
            description="Imported from the legacy global configuration",
        )
        router.set_password(legacy.ROUTER_PASS)
        router.full_clean()
        router.save()
        self.stdout.write(self.style.SUCCESS(f"Created router #{router.pk} (legacy id {o['legacy_id']})."))
