import base64
import logging
import re
from decimal import Decimal
from types import SimpleNamespace

import requests
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone

from .crypto import CryptoError, decrypt_secret
from .models import PlatformMpesaSettings, TenantMessage, TenantMessagingSettings

logger = logging.getLogger(__name__)

DARAJA_BASE_URLS = {
    "sandbox": "https://sandbox.safaricom.co.ke",
    "production": "https://api.safaricom.co.ke",
}


class IntegrationError(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


def _decrypt(value, secret_label):
    try:
        return decrypt_secret(value)
    except (CryptoError, ImproperlyConfigured):
        raise IntegrationError(
            f"Stored {secret_label} cannot be read. Check the encryption key configuration."
        ) from None


def _daraja_credentials(config):
    if not config.is_enabled:
        raise IntegrationError("M-Pesa is disabled for this ISP.")
    plain_credentials = (
        getattr(config, "consumer_key", ""),
        getattr(config, "consumer_secret", ""),
        getattr(config, "passkey", ""),
    )
    if all(plain_credentials):
        return plain_credentials
    consumer_key = _decrypt(config.consumer_key_encrypted, "M-Pesa consumer key")
    consumer_secret = _decrypt(config.consumer_secret_encrypted, "M-Pesa consumer secret")
    passkey = _decrypt(config.passkey_encrypted, "M-Pesa passkey")
    if not all((config.shortcode, consumer_key, consumer_secret, passkey)):
        raise IntegrationError("M-Pesa configuration is incomplete.")
    return consumer_key, consumer_secret, passkey


def platform_mpesa_config():
    config = PlatformMpesaSettings.objects.filter(pk=1).first()
    if config is not None:
        if not config.is_enabled:
            raise IntegrationError("SaaS M-Pesa payments are disabled.")
        return config

    credentials = (
        settings.MPESA_CONSUMER_KEY,
        settings.MPESA_CONSUMER_SECRET,
        settings.MPESA_PASSKEY,
    )
    if not all(credentials) or not settings.MPESA_SHORTCODE:
        raise IntegrationError("SaaS M-Pesa is not configured. Contact BestAllies support.")
    environment = "sandbox" if "sandbox" in settings.MPESA_BASE_URL.lower() else "production"
    return SimpleNamespace(
        is_enabled=True,
        environment=environment,
        shortcode=settings.MPESA_SHORTCODE,
        consumer_key=credentials[0],
        consumer_secret=credentials[1],
        passkey=credentials[2],
        tenant_id="platform",
    )


def daraja_access_token(config):
    consumer_key, consumer_secret, _ = _daraja_credentials(config)
    base_url = DARAJA_BASE_URLS.get(config.environment)
    if not base_url:
        raise IntegrationError("Select a supported M-Pesa environment.")
    try:
        response = requests.get(
            f"{base_url}/oauth/v1/generate?grant_type=client_credentials",
            auth=(consumer_key, consumer_secret),
            timeout=(5, 15),
        )
        response.raise_for_status()
        payload = response.json()
        token = payload.get("access_token") if isinstance(payload, dict) else None
    except (requests.RequestException, ValueError):
        logger.warning("Daraja access token request failed for %s", getattr(config, "tenant_id", "platform"))
        raise IntegrationError("Safaricom could not authenticate these credentials.") from None
    if not token:
        raise IntegrationError("Safaricom did not return an access token.")
    return token


def daraja_stk_push(config, phone, amount, account_reference):
    _, _, passkey = _daraja_credentials(config)
    callback_url = getattr(settings, "MPESA_CALLBACK_URL", "")
    if not callback_url:
        raise IntegrationError("The M-Pesa callback URL is not configured.")
    try:
        amount_value = Decimal(str(amount))
    except (TypeError, ValueError):
        raise IntegrationError("The payment amount is invalid.") from None
    if amount_value <= 0 or amount_value != amount_value.to_integral_value():
        raise IntegrationError("M-Pesa payments require a positive whole-shilling amount.")

    normalized_phone = re.sub(r"\D", "", str(phone))
    if normalized_phone.startswith("0"):
        normalized_phone = f"254{normalized_phone[1:]}"
    if not re.fullmatch(r"254(?:7|1)\d{8}", normalized_phone):
        raise IntegrationError("Enter a valid Kenyan mobile number.")

    token = daraja_access_token(config)
    timestamp = timezone.localtime().strftime("%Y%m%d%H%M%S")
    password = base64.b64encode(
        f"{config.shortcode}{passkey}{timestamp}".encode("utf-8")
    ).decode("ascii")
    base_url = DARAJA_BASE_URLS[config.environment]
    payload = {
        "BusinessShortCode": config.shortcode,
        "Password": password,
        "Timestamp": timestamp,
        "TransactionType": "CustomerPayBillOnline",
        "Amount": int(amount_value),
        "PartyA": normalized_phone,
        "PartyB": config.shortcode,
        "PhoneNumber": normalized_phone,
        "CallBackURL": callback_url,
        "AccountReference": str(account_reference)[:12],
        "TransactionDesc": "Internet subscription",
    }
    try:
        response = requests.post(
            f"{base_url}/mpesa/stkpush/v1/processrequest",
            json=payload,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            timeout=(5, 20),
        )
        response.raise_for_status()
        result = response.json()
    except (requests.RequestException, ValueError):
        logger.warning("Daraja STK request failed for %s", getattr(config, "tenant_id", "platform"))
        raise IntegrationError("Safaricom could not process the payment request.") from None
    if not isinstance(result, dict):
        raise IntegrationError("Safaricom returned an invalid payment response.")
    if not result.get("CheckoutRequestID"):
        raise IntegrationError("Safaricom rejected the payment request.")
    return result


def normalize_phone_for_provider(phone):
    digits = re.sub(r"\D", "", str(phone or ""))
    if digits.startswith("0"):
        digits = f"254{digits[1:]}"
    if not re.fullmatch(r"254(?:7|1)\d{8}", digits):
        raise IntegrationError("The subscriber phone number is not a valid Kenyan mobile number.")
    return digits


def _sms_result(config, recipient, body):
    api_key = _decrypt(config.sms_api_key_encrypted, "Africa's Talking API key")
    if not config.sms_username or not api_key:
        raise IntegrationError("Africa's Talking is not configured for this ISP.")
    data = {
        "username": config.sms_username,
        "to": recipient,
        "message": body,
    }
    if config.sms_sender_id:
        data["from"] = config.sms_sender_id
    try:
        response = requests.post(
            "https://api.africastalking.com/version1/messaging",
            data=data,
            headers={
                "apiKey": api_key,
                "Accept": "application/json",
            },
            timeout=(5, 20),
        )
        response.raise_for_status()
        result = response.json()
    except (requests.RequestException, ValueError):
        raise IntegrationError("Africa's Talking could not accept the message.") from None
    if not isinstance(result, dict):
        raise IntegrationError("Africa's Talking returned an invalid response.")
    message_data = result.get("SMSMessageData")
    recipients = message_data.get("Recipients") if isinstance(message_data, dict) else None
    recipient_result = recipients[0] if isinstance(recipients, list) and recipients else None
    if (
        not isinstance(recipient_result, dict)
        or str(recipient_result.get("statusCode")) not in ("100", "101")
    ):
        raise IntegrationError("Africa's Talking rejected the message. Check account balance and sender ID.")
    return str(recipient_result.get("messageId", ""))[:150]


def _whatsapp_result(config, recipient, body):
    token = _decrypt(
        config.whatsapp_access_token_encrypted,
        "WhatsApp access token",
    )
    if not config.whatsapp_phone_number_id or not token:
        raise IntegrationError("WhatsApp Cloud API is not configured for this ISP.")
    version = config.whatsapp_api_version
    if not re.fullmatch(r"v\d{1,2}\.0", version):
        raise IntegrationError("The WhatsApp Graph API version is invalid.")
    try:
        response = requests.post(
            f"https://graph.facebook.com/{version}/{config.whatsapp_phone_number_id}/messages",
            json={
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": recipient,
                "type": "text",
                "text": {"preview_url": False, "body": body},
            },
            headers={"Authorization": f"Bearer {token}"},
            timeout=(5, 20),
        )
        response.raise_for_status()
        result = response.json()
    except (requests.RequestException, ValueError):
        raise IntegrationError("WhatsApp Cloud API could not accept the message.") from None
    if not isinstance(result, dict):
        raise IntegrationError("WhatsApp Cloud API returned an invalid response.")
    messages = result.get("messages")
    first_message = messages[0] if isinstance(messages, list) and messages else None
    if not isinstance(first_message, dict) or not first_message.get("id"):
        raise IntegrationError("WhatsApp Cloud API rejected the message.")
    return str(first_message["id"])[:150]


def queue_customer_message(*, tenant, customer, channel, body, created_by):
    if customer.tenant_id != tenant.pk:
        raise IntegrationError("Subscriber does not belong to this ISP.")
    if not customer.messaging_consent:
        raise IntegrationError("The subscriber has not opted in to service messages.")
    recipient = normalize_phone_for_provider(customer.phone)
    if channel not in ("sms", "whatsapp"):
        raise IntegrationError("Select a supported message channel.")
    if not body or len(body) > 4096:
        raise IntegrationError("Message text must contain 1–4096 characters.")

    message = TenantMessage.objects.create(
        tenant=tenant,
        customer=customer,
        created_by=created_by,
        channel=channel,
        recipient=recipient,
        body=body,
        status="pending",
    )
    return message


def dispatch_message(message):
    with transaction.atomic():
        message = TenantMessage.objects.select_for_update(of=("self",)).select_related(
            "customer",
        ).get(pk=message.pk)
        if message.status != "pending":
            return message, False, "This message is not pending."
        message.status = "processing"
        message.attempts += 1
        message.save(update_fields=["status", "attempts"])

    if message.customer_id is None:
        message.status = "failed"
        message.error_message = "Subscriber record is no longer available."
        message.save(update_fields=["status", "error_message"])
        return message, False, message.error_message
    if message.customer.tenant_id != message.tenant_id:
        message.status = "failed"
        message.error_message = "Subscriber does not belong to this ISP."
        message.save(update_fields=["status", "error_message"])
        return message, False, message.error_message
    if not message.customer.is_active:
        message.status = "failed"
        message.error_message = "Subscriber is no longer active."
        message.save(update_fields=["status", "error_message"])
        return message, False, message.error_message
    if not message.customer.messaging_consent:
        message.status = "failed"
        message.error_message = "Subscriber messaging consent has been withdrawn."
        message.save(update_fields=["status", "error_message"])
        return message, False, message.error_message

    config = TenantMessagingSettings.objects.filter(
        tenant_id=message.tenant_id,
    ).first()
    try:
        if config is None:
            raise IntegrationError("Configure a messaging provider before sending messages.")
        if message.channel == "sms":
            provider_reference = _sms_result(
                config,
                message.recipient,
                message.body,
            )
        else:
            provider_reference = _whatsapp_result(
                config,
                message.recipient,
                message.body,
            )
    except IntegrationError as exc:
        message.status = "failed"
        message.error_message = exc.message[:300]
        message.save(update_fields=["status", "error_message"])
        return message, False, exc.message

    message.status = "sent"
    message.provider_reference = provider_reference
    message.sent_at = timezone.now()
    message.save(update_fields=["status", "provider_reference", "sent_at"])
    return message, True, ""


def send_customer_message(*, tenant, customer, channel, body, created_by):
    message = queue_customer_message(
        tenant=tenant,
        customer=customer,
        channel=channel,
        body=body,
        created_by=created_by,
    )
    return dispatch_message(message)
