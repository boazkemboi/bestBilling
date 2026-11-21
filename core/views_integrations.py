from django.conf import settings
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from .audit_services import record_audit_event
from .forms_integrations import (
    TenantMessagingSettingsForm,
    TenantMpesaSettingsForm,
    TenantNotificationSettingsForm,
)
from .integration_services import IntegrationError, daraja_access_token
from .models import (
    TenantMessagingSettings,
    TenantMpesaSettings,
    TenantNotificationLog,
    TenantNotificationSettings,
)
from .permissions import tenant_member_required


@tenant_member_required("owner", "admin")
@require_http_methods(["GET", "POST"])
def payment_setup(request):
    instance = TenantMpesaSettings.objects.filter(
        tenant=request.tenant,
    ).first()
    form = TenantMpesaSettingsForm(
        request.POST or None,
        instance=instance,
        tenant=request.tenant,
    )
    if request.method == "POST" and form.is_valid():
        instance = form.save()
        record_audit_event(
            tenant=request.tenant,
            actor=request.user,
            action="integration.payment_settings.updated",
            object_type="M-Pesa settings",
            object_id=instance.pk,
            summary="Tenant M-Pesa settings were updated; secret values are not recorded.",
        )
        messages.success(
            request,
            "Tenant M-Pesa settings were saved. Credentials are encrypted at rest.",
        )
        return redirect("site:payment_setup")

    return render(request, "tenant_app/integrations/payment_setup.html", {
        "tenant": request.tenant,
        "page_heading": "Payment setup",
        "page_subtitle": "Configure this ISP's Safaricom Daraja account",
        "form": form,
        "callback_url": settings.MPESA_CALLBACK_URL,
        "shared_credentials_enabled": settings.MPESA_ALLOW_SHARED_CREDENTIALS,
        "configured": bool(instance and instance.is_enabled),
    })


@tenant_member_required("owner", "admin")
@require_POST
def test_mpesa_connection(request):
    config = get_object_or_404(
        TenantMpesaSettings.objects.filter(tenant=request.tenant),
    )
    try:
        daraja_access_token(config)
    except IntegrationError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, "Safaricom authenticated these Daraja credentials successfully.")
    return redirect("site:payment_setup")


@tenant_member_required("owner", "admin")
@require_http_methods(["GET", "POST"])
def messaging_setup(request):
    instance = TenantMessagingSettings.objects.filter(
        tenant=request.tenant,
    ).first()
    form = TenantMessagingSettingsForm(
        request.POST or None,
        instance=instance,
        tenant=request.tenant,
    )
    if request.method == "POST" and form.is_valid():
        instance = form.save()
        record_audit_event(
            tenant=request.tenant,
            actor=request.user,
            action="integration.messaging_settings.updated",
            object_type="Messaging settings",
            object_id=instance.pk,
            summary="Tenant messaging provider settings were updated; secret values are not recorded.",
        )
        messages.success(
            request,
            "Messaging provider settings were saved. Secret values are encrypted and never displayed.",
        )
        return redirect("site:messaging_setup")

    sms_configured = bool(
        instance and instance.sms_username and instance.sms_api_key_encrypted
    )
    whatsapp_configured = bool(
        instance
        and instance.whatsapp_phone_number_id
        and instance.whatsapp_access_token_encrypted
    )
    return render(request, "tenant_app/integrations/messaging_setup.html", {
        "tenant": request.tenant,
        "page_heading": "Messaging provider setup",
        "page_subtitle": "Configure Africa's Talking SMS and Meta WhatsApp Cloud API",
        "form": form,
        "sms_configured": sms_configured,
        "whatsapp_configured": whatsapp_configured,
    })


@tenant_member_required("owner", "admin")
@require_http_methods(["GET", "POST"])
def notification_settings(request):
    instance = TenantNotificationSettings.objects.filter(
        tenant=request.tenant,
    ).first()
    form = TenantNotificationSettingsForm(
        request.POST or None,
        instance=instance,
        tenant=request.tenant,
    )
    if request.method == "POST" and form.is_valid():
        instance = form.save()
        record_audit_event(
            tenant=request.tenant,
            actor=request.user,
            action="settings.notifications.updated",
            object_type="Notification settings",
            object_id=instance.pk,
            summary="Tenant notification preferences were updated.",
        )
        messages.success(request, "Notification preferences were saved.")
        return redirect("site:notification_settings")

    return render(request, "tenant_app/integrations/notification_settings.html", {
        "tenant": request.tenant,
        "page_heading": "User notifications",
        "page_subtitle": "Choose service events and email recipients for this ISP",
        "form": form,
        "email_backend_configured": bool(
            getattr(settings, "EMAIL_HOST", "")
            and getattr(settings, "DEFAULT_FROM_EMAIL", "")
        ),
        "notification_logs": TenantNotificationLog.objects.filter(
            tenant=request.tenant,
        )[:10],
    })
