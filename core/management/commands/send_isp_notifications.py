from django.core.management.base import BaseCommand, CommandError

from core.notification_services import send_expiry_notifications


class Command(BaseCommand):
    help = "Send deduplicated tenant email notifications for subscribers expiring soon."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=5)
        parser.add_argument("--limit", type=int, default=500)

    def handle(self, *args, **options):
        days = options["days"]
        limit = options["limit"]
        if days < 0 or days > 90:
            raise CommandError("--days must be between 0 and 90.")
        if limit < 1 or limit > 5000:
            raise CommandError("--limit must be between 1 and 5000.")

        sent, failed, skipped = send_expiry_notifications(days=days, limit=limit)
        self.stdout.write(
            self.style.SUCCESS(
                f"Expiry notices: {sent} sent, {failed} failed, {skipped} skipped."
            )
        )
