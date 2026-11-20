from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from tenants.models import Tenant, TenantSubscription


class Command(BaseCommand):
    help = ("Mark overdue ISP subscriptions past_due, then expire them and suspend the ISP's dashboard "
            "after a grace period. Never touches the BestAllies tenant, subscribers or routers.")

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--grace-days", type=int, default=7)

    def handle(self, *args, **o):
        now, dry = timezone.now(), o["dry_run"]
        grace = timedelta(days=o["grace_days"])
        subs = (TenantSubscription.objects
                .filter(status__in=TenantSubscription.CURRENT_STATUSES, current_period_end__lt=now)
                .exclude(tenant__slug="bestallies").select_related("tenant"))
        past_due = expired = suspended = 0
        for sub in subs:
            if now > sub.current_period_end + grace:
                self.stdout.write(f"EXPIRE {sub.tenant.slug}: ended {sub.current_period_end:%Y-%m-%d}")
                if not dry:
                    with transaction.atomic():
                        sub.status = TenantSubscription.Status.EXPIRED
                        sub.save(update_fields=["status"])
                        suspended += Tenant.objects.filter(pk=sub.tenant_id, status="active").update(status="suspended")
                expired += 1
            elif sub.status != TenantSubscription.Status.PAST_DUE:
                self.stdout.write(f"PAST DUE {sub.tenant.slug}: ended {sub.current_period_end:%Y-%m-%d}")
                if not dry:
                    sub.status = TenantSubscription.Status.PAST_DUE
                    sub.save(update_fields=["status"])
                past_due += 1
        self.stdout.write(f"past_due={past_due} expired={expired} suspended={suspended}")
        if dry:
            self.stdout.write(self.style.WARNING("DRY RUN: no changes were made."))
