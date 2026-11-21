import logging
import smtplib
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.mail import BadHeaderError, send_mail
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from .models import (
    Customer,
    TenantNotificationLog,
    TenantNotificationSettings,
)

logger = logging.getLogger(__name__)

NOTIFICATION_PREFERENCES = {
    "payment": "payment_notifications",
    "customer_expiry": "expiring_customer_notifications",
    "router_failure": "router_failure_notifications",
}


def _recipient_list(raw_value):
    recipients = [
        item.strip()
        for item in raw_value.replace(";", ",").replace("\n", ",").split(",")
        if item.strip()
    ]
    for recipient in recipients:
        try:
            validate_email(recipient)
        except ValidationError:
            raise ValueError("The notification recipient list contains an invalid email address.")
    return recipients


def send_tenant_notification(
    *,
    tenant,
    event_type,
    dedupe_key,
    subject,
    body,
    customer=None,
):
    preference_field = NOTIFICATION_PREFERENCES.get(event_type)
    if preference_field is None:
        raise ValueError("Unsupported tenant notification event.")
    if customer is not None and customer.tenant_id != tenant.pk:
        raise ValueError("Notification customer does not belong to this tenant.")

    configuration = TenantNotificationSettings.objects.filter(
        tenant=tenant,
    ).first()
    recipients = []
    skipped_reason = ""
    if configuration is None:
        skipped_reason = "Notification preferences have not been configured."
    elif not getattr(configuration, preference_field):
        skipped_reason = "This notification type is disabled."
    else:
        try:
            recipients = _recipient_list(configuration.recipient_emails)
        except ValueError as exc:
            skipped_reason = str(exc)
        if not skipped_reason and not recipients:
            skipped_reason = "No notification recipients are configured."

    log_entry, created = TenantNotificationLog.objects.get_or_create(
        tenant=tenant,
        dedupe_key=dedupe_key[:160],
        defaults={
            "customer": customer,
            "event_type": event_type,
            "recipient": ", ".join(recipients),
            "subject": subject[:200],
            "status": "pending" if not skipped_reason else "skipped",
            "error_message": skipped_reason[:300],
        },
    )
    if not created:
        if log_entry.status in ("sent", "skipped", "processing"):
            return log_entry, False
        if log_entry.status == "failed":
            return log_entry, False
        log_entry.customer = customer
        log_entry.recipient = ", ".join(recipients)
        log_entry.subject = subject[:200]
        log_entry.error_message = ""

    if skipped_reason:
        return log_entry, False

    with transaction.atomic():
        log_entry = TenantNotificationLog.objects.select_for_update().get(
            pk=log_entry.pk,
            tenant=tenant,
        )
        if log_entry.status != "pending":
            return log_entry, False
        log_entry.status = "processing"
        log_entry.save(update_fields=["status", "customer", "recipient", "subject", "error_message"])

    try:
        sent_count = send_mail(
            subject=subject[:200],
            message=body,
            from_email=getattr(settings, "DEFAULT_FROM_EMAIL", ""),
            recipient_list=recipients,
            fail_silently=False,
        )
    except (
        BadHeaderError,
        ImproperlyConfigured,
        OSError,
        smtplib.SMTPException,
        ValueError,
    ):
        logger.warning(
            "Tenant notification email delivery failed for log %s",
            log_entry.pk,
        )
        log_entry.status = "failed"
        log_entry.error_message = "Email delivery failed. Check the deployment mail settings."
        log_entry.save(update_fields=["status", "error_message"])
        return log_entry, False

    if sent_count != 1:
        log_entry.status = "failed"
        log_entry.error_message = "The configured email backend did not confirm delivery."
        log_entry.save(update_fields=["status", "error_message"])
        return log_entry, False

    log_entry.status = "sent"
    log_entry.sent_at = timezone.now()
    log_entry.save(update_fields=["status", "sent_at", "error_message"])
    return log_entry, True


def send_expiry_notifications(*, days=5, limit=500):
    if days < 0 or days > 90:
        raise ValueError("Expiry notification days must be between 0 and 90.")
    if limit < 1 or limit > 5000:
        raise ValueError("Notification batch limit must be between 1 and 5000.")

    today = timezone.localdate()
    end_date = today + timedelta(days=days)
    customers = Customer.objects.filter(
        is_active=True,
        expiry_date__date__range=(today, end_date),
    ).select_related("tenant").order_by("tenant_id", "expiry_date", "pk")[:limit]
    sent = skipped = failed = 0
    for customer in customers:
        expiry_day = timezone.localtime(customer.expiry_date).date()
        log_entry, delivered = send_tenant_notification(
            tenant=customer.tenant,
            event_type="customer_expiry",
            dedupe_key=f"customer:{customer.pk}:expiry:{expiry_day.isoformat()}",
            subject=f"Subscriber service expires on {expiry_day.isoformat()}",
            body=(
                f"Subscriber {customer.username} has service expiring on "
                f"{expiry_day.isoformat()}."
            ),
            customer=customer,
        )
        if delivered:
            sent += 1
        elif log_entry.status == "failed":
            failed += 1
        else:
            skipped += 1
    return sent, failed, skipped
