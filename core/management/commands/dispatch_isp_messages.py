from django.core.management.base import BaseCommand, CommandError

from core.integration_services import dispatch_message
from core.models import TenantMessage


class Command(BaseCommand):
    help = "Send a bounded batch of queued tenant SMS and WhatsApp messages."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=25)

    def handle(self, *args, **options):
        limit = options["limit"]
        if limit < 1 or limit > 100:
            raise CommandError("--limit must be between 1 and 100.")

        pending = TenantMessage.objects.filter(
            status="pending",
        ).order_by("created_at", "pk")[:limit]
        sent = 0
        failed = 0
        skipped = 0
        for message in pending:
            _, succeeded, error = dispatch_message(message)
            if succeeded:
                sent += 1
            elif error == "This message is not pending.":
                skipped += 1
            else:
                failed += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Message batch complete: {sent} accepted, {failed} failed, {skipped} skipped."
            )
        )
