from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import Customer
from core.services import deactivate_customer_on_router


class Command(BaseCommand):
    help = "Disable expired Hotspot and PPPoE customers on MikroTik."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="List expired customers without contacting MikroTik.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Maximum number of customers to process.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        limit = options["limit"]

        if limit is not None and limit < 1:
            self.stderr.write(self.style.ERROR("--limit must be positive."))
            return

        customers = Customer.objects.filter(
            is_active=True,
            expiry_date__lt=timezone.now(),
        ).order_by("id")

        if limit:
            customers = customers[:limit]

        checked = disabled = failed = 0

        for customer in customers.iterator():
            checked += 1

            if dry_run:
                self.stdout.write(
                    f"WOULD DISABLE customer {customer.id}: "
                    f"{customer.username} ({customer.service_type})"
                )
                continue

            try:
                success = deactivate_customer_on_router(customer)

                if success:
                    customer.is_active = False
                    customer.save(update_fields=["is_active", "updated_at"])
                    disabled += 1

                    self.stdout.write(
                        self.style.SUCCESS(
                            f"DISABLED customer {customer.id}: "
                            f"{customer.username}"
                        )
                    )
                else:
                    failed += 1
                    self.stderr.write(
                        self.style.ERROR(
                            f"FAILED customer {customer.id}: "
                            f"{customer.username}; will retry."
                        )
                    )

            except Exception as exc:
                failed += 1
                self.stderr.write(
                    self.style.ERROR(
                        f"ERROR customer {customer.id}: {exc}"
                    )
                )

        self.stdout.write("")
        self.stdout.write("Expiry deactivation report")
        self.stdout.write(f"Checked:   {checked}")
        self.stdout.write(f"Disabled:  {disabled}")
        self.stdout.write(f"Failed:    {failed}")

        if dry_run:
            self.stdout.write(
                self.style.WARNING("DRY RUN: No changes were made.")
            )
