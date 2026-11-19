from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import Payment
from core.services import sync_customer_to_router


class Command(BaseCommand):
    help = "Retry MikroTik synchronization for completed payments."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show eligible payments without contacting MikroTik.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Maximum number of payments to process.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        limit = options["limit"]

        if limit is not None and limit < 1:
            self.stderr.write(self.style.ERROR("--limit must be positive."))
            return

        payments = Payment.objects.filter(
            status="completed",
            router_sync_status__in=["pending", "failed"],
        ).select_related("customer", "package").order_by("id")

        if limit:
            payments = payments[:limit]

        total = succeeded = failed = skipped = 0

        for payment in payments.iterator():
            total += 1
            customer = payment.customer

            # Never re-enable an expired or deliberately deactivated account.
            if (
                not customer.is_active
                or not customer.expiry_date
                or customer.expiry_date <= timezone.now()
            ):
                skipped += 1
                self.stdout.write(
                    f"SKIPPED payment {payment.id}: customer inactive or expired."
                )
                continue

            # Router sync uses the customer's current package and credentials.
            if not customer.package:
                failed += 1
                if not dry_run:
                    Payment.objects.filter(
                        pk=payment.pk,
                        status="completed",
                    ).update(router_sync_status="failed")

                self.stderr.write(
                    self.style.ERROR(
                        f"FAILED payment {payment.id}: customer has no package."
                    )
                )
                continue

            if dry_run:
                self.stdout.write(
                    f"WOULD RETRY payment {payment.id}: "
                    f"customer {customer.account_number or customer.username}."
                )
                continue

            try:
                synced = sync_customer_to_router(customer)
            except Exception as exc:
                self.stderr.write(
                    self.style.ERROR(
                        f"FAILED payment {payment.id}: {exc}"
                    )
                )
                synced = False

            new_status = "succeeded" if synced else "failed"

            Payment.objects.filter(
                pk=payment.pk,
                status="completed",
            ).update(router_sync_status=new_status)

            if synced:
                succeeded += 1
                self.stdout.write(
                    self.style.SUCCESS(
                        f"SUCCESS payment {payment.id}: router synchronized."
                    )
                )
            else:
                failed += 1
                self.stderr.write(
                    self.style.ERROR(
                        f"FAILED payment {payment.id}: router synchronization unsuccessful."
                    )
                )

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Router synchronization report"))
        self.stdout.write(f"Checked:   {total}")
        self.stdout.write(f"Succeeded: {succeeded}")
        self.stdout.write(f"Failed:    {failed}")
        self.stdout.write(f"Skipped:   {skipped}")

        if dry_run:
            self.stdout.write(
                self.style.WARNING("DRY RUN: No router calls or status updates made.")
            )

