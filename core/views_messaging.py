from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_GET, require_http_methods

from .audit_services import record_audit_event
from .forms_messaging import BulkMessageForm, SingleMessageForm
from .integration_services import (
    IntegrationError,
    normalize_phone_for_provider,
    send_customer_message,
)
from .models import Customer, TenantMessage
from .permissions import tenant_member_required

MESSAGE_ROLES = ("owner", "admin", "support")
MAX_BULK_CUSTOMERS = 100


def _render_message_template(body, customer, tenant):
    values = {
        "name": customer.name or customer.username,
        "user_name": customer.username,
        "phone": customer.phone,
        "company_name": tenant.name,
    }
    for key, value in values.items():
        body = body.replace(f"[[{key}]]", str(value))
    return body


@tenant_member_required(*MESSAGE_ROLES)
@require_http_methods(["GET", "POST"])
def single_message(request):
    form = SingleMessageForm(
        request.POST or None,
        tenant=request.tenant,
    )
    if request.method == "POST" and form.is_valid():
        customer = form.cleaned_data["customer"]
        body = _render_message_template(
            form.cleaned_data["body"],
            customer,
            request.tenant,
        )
        channels = (
            ("sms", "whatsapp")
            if form.cleaned_data["channel"] == "both"
            else (form.cleaned_data["channel"],)
        )
        sent = 0
        errors = []
        for channel in channels:
            try:
                message_record, succeeded, error = send_customer_message(
                    tenant=request.tenant,
                    customer=customer,
                    channel=channel,
                    body=body,
                    created_by=request.user,
                )
            except IntegrationError as exc:
                errors.append(f"{channel}: {exc.message}")
                record_audit_event(
                    tenant=request.tenant,
                    actor=request.user,
                    action="message.send_rejected",
                    object_type="Message",
                    summary=f"A {channel} send for subscriber '{customer.username}' was rejected before dispatch.",
                )
            else:
                record_audit_event(
                    tenant=request.tenant,
                    actor=request.user,
                    action="message.sent" if succeeded else "message.failed",
                    object_type="Message",
                    object_id=message_record.pk,
                    summary=f"A {channel} message for subscriber '{customer.username}' was {'accepted by the provider' if succeeded else 'not accepted by the provider'}.",
                )
                if succeeded:
                    sent += 1
                else:
                    errors.append(f"{channel}: {error}")
        if sent:
            messages.success(request, f"{sent} message channel(s) were accepted by the provider.")
        if errors:
            messages.error(request, "; ".join(errors))
        return redirect("site:message_logs")

    return render(request, "tenant_app/messaging/single.html", {
        "tenant": request.tenant,
        "page_heading": "Send a message",
        "page_subtitle": "Send to one active subscriber with recorded messaging consent",
        "form": form,
    })


@tenant_member_required(*MESSAGE_ROLES)
@require_http_methods(["GET", "POST"])
def bulk_message(request):
    form = BulkMessageForm(request.POST or None)
    queued_count = 0
    skipped_count = 0
    if request.method == "POST" and form.is_valid():
        audience = Customer.objects.filter(
            tenant=request.tenant,
            is_active=True,
            messaging_consent=True,
        ).exclude(phone="")
        if form.cleaned_data["audience"] in ("hotspot", "pppoe"):
            audience = audience.filter(service_type=form.cleaned_data["audience"])

        customers = list(audience.order_by("pk")[:MAX_BULK_CUSTOMERS + 1])
        if len(customers) > MAX_BULK_CUSTOMERS:
            form.add_error(
                "audience",
                f"Bulk sends are limited to {MAX_BULK_CUSTOMERS} subscribers per batch.",
            )
        elif not customers:
            form.add_error("audience", "No opted-in active subscribers match this audience.")
        else:
            channels = (
                ("sms", "whatsapp")
                if form.cleaned_data["channel"] == "both"
                else (form.cleaned_data["channel"],)
            )
            messages_to_create = []
            for customer in customers:
                body = _render_message_template(
                    form.cleaned_data["body"],
                    customer,
                    request.tenant,
                )
                if not body or len(body) > 4096:
                    skipped_count += len(channels)
                    continue
                try:
                    recipient = normalize_phone_for_provider(customer.phone)
                except IntegrationError:
                    skipped_count += len(channels)
                    continue
                for channel in channels:
                    messages_to_create.append(TenantMessage(
                        tenant=request.tenant,
                        customer=customer,
                        created_by=request.user,
                        channel=channel,
                        recipient=recipient[:32],
                        body=body,
                        status="pending",
                    ))

            with transaction.atomic():
                TenantMessage.objects.bulk_create(messages_to_create)
            queued_count = len(messages_to_create)
            if queued_count:
                record_audit_event(
                    tenant=request.tenant,
                    actor=request.user,
                    action="message.bulk_queued",
                    object_type="Message batch",
                    summary=f"{queued_count} subscriber messages were queued for provider delivery.",
                )
            if queued_count:
                messages.success(
                    request,
                    f"{queued_count} message(s) queued. Run the dispatch_isp_messages management command to send queued campaigns.",
                )
            if skipped_count:
                messages.warning(request, f"{skipped_count} message(s) were not queued because their numbers were invalid.")
            if not queued_count:
                messages.error(request, "No messages could be queued; the selected subscribers have invalid phone numbers.")
            return redirect("site:message_logs")

    return render(request, "tenant_app/messaging/bulk.html", {
        "tenant": request.tenant,
        "page_heading": "Bulk messaging",
        "page_subtitle": f"Queue messages for up to {MAX_BULK_CUSTOMERS} opted-in active subscribers",
        "form": form,
    })


@tenant_member_required(*MESSAGE_ROLES)
@require_GET
def message_logs(request):
    channel = request.GET.get("channel", "").strip()
    phone = request.GET.get("phone", "").strip()
    date_value = request.GET.get("date", "").strip()
    messages_qs = TenantMessage.objects.filter(
        tenant=request.tenant,
    ).select_related("customer", "created_by")
    if channel in ("sms", "whatsapp"):
        messages_qs = messages_qs.filter(channel=channel)
    if phone:
        messages_qs = messages_qs.filter(recipient__icontains=phone)
    if date_value:
        parsed_date = parse_date(date_value)
        if parsed_date:
            messages_qs = messages_qs.filter(created_at__date=parsed_date)
    page_obj = Paginator(messages_qs, 50).get_page(request.GET.get("page"))
    return render(request, "tenant_app/messaging/logs.html", {
        "tenant": request.tenant,
        "page_heading": "Message logs",
        "page_subtitle": "Provider acceptance and error history for this ISP",
        "page_obj": page_obj,
        "channel_filter": channel,
        "phone_filter": phone,
        "date_filter": date_value,
    })
