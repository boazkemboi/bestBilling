import re

from django import forms
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.validators import validate_email

from .crypto import encrypt_secret
from .forms_platform import style
from .models import (
    TenantMessagingSettings,
    TenantMpesaSettings,
    TenantNotificationSettings,
)


class EncryptedSettingsFormMixin:
    SECRET_FIELDS = ()

    def _encrypt_secret(self, field_name, model_field):
        value = self.cleaned_data.get(field_name, "")
        clear_field = f"clear_{field_name}"
        if self.cleaned_data.get(clear_field):
            setattr(self, f"_encrypted_{model_field}", "")
        elif value:
            try:
                setattr(self, f"_encrypted_{model_field}", encrypt_secret(value))
            except ImproperlyConfigured:
                self.add_error(
                    field_name,
                    "Secrets cannot be saved because BA_ENCRYPTION_KEYS is missing or invalid.",
                )

    def _save_secrets(self, instance):
        for field_name in self.SECRET_FIELDS:
            encrypted_value = getattr(self, f"_encrypted_{field_name}", None)
            if encrypted_value is not None:
                setattr(instance, field_name, encrypted_value)


class TenantMpesaSettingsForm(EncryptedSettingsFormMixin, forms.ModelForm):
    consumer_key = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave blank to keep the current key.",
    )
    consumer_secret = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave blank to keep the current secret.",
    )
    passkey = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave blank to keep the current passkey.",
    )
    clear_consumer_key = forms.BooleanField(required=False)
    clear_consumer_secret = forms.BooleanField(required=False)
    clear_passkey = forms.BooleanField(required=False)

    SECRET_FIELDS = (
        "consumer_key_encrypted",
        "consumer_secret_encrypted",
        "passkey_encrypted",
    )

    class Meta:
        model = TenantMpesaSettings
        fields = ["is_enabled", "environment", "shortcode"]

    def __init__(self, *args, tenant, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        style(self)

    def clean(self):
        data = super().clean()
        for field_name, encrypted_name in (
            ("consumer_key", "consumer_key_encrypted"),
            ("consumer_secret", "consumer_secret_encrypted"),
            ("passkey", "passkey_encrypted"),
        ):
            self._encrypt_secret(field_name, encrypted_name)
            if not data.get(field_name) and not data.get(f"clear_{field_name}"):
                setattr(self, f"_encrypted_{encrypted_name}", getattr(self.instance, encrypted_name, ""))

        shortcode = data.get("shortcode", "").strip()
        if shortcode and not re.fullmatch(r"\d{5,10}", shortcode):
            self.add_error("shortcode", "Enter a 5–10 digit Safaricom shortcode.")
        if data.get("is_enabled"):
            has_values = all(
                getattr(self, f"_encrypted_{field_name}", "")
                for field_name in self.SECRET_FIELDS
            )
            if not shortcode:
                self.add_error("shortcode", "A shortcode is required when M-Pesa is enabled.")
            if not has_values:
                self.add_error(
                    None,
                    "Configure the consumer key, consumer secret, and passkey before enabling M-Pesa.",
                )
        return data

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.tenant = self.tenant
        self._save_secrets(instance)
        if commit:
            instance.save()
        return instance


class TenantMessagingSettingsForm(EncryptedSettingsFormMixin, forms.ModelForm):
    sms_api_key = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave blank to keep the current API key.",
    )
    whatsapp_access_token = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave blank to keep the current access token.",
    )
    clear_sms_api_key = forms.BooleanField(required=False)
    clear_whatsapp_access_token = forms.BooleanField(required=False)

    SECRET_FIELDS = (
        "sms_api_key_encrypted",
        "whatsapp_access_token_encrypted",
    )

    class Meta:
        model = TenantMessagingSettings
        fields = [
            "sms_username",
            "sms_sender_id",
            "whatsapp_phone_number_id",
            "whatsapp_api_version",
        ]

    def __init__(self, *args, tenant, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        style(self)

    def clean(self):
        data = super().clean()
        self._encrypt_secret("sms_api_key", "sms_api_key_encrypted")
        self._encrypt_secret(
            "whatsapp_access_token",
            "whatsapp_access_token_encrypted",
        )
        for field_name, encrypted_name in (
            ("sms_api_key", "sms_api_key_encrypted"),
            ("whatsapp_access_token", "whatsapp_access_token_encrypted"),
        ):
            if not data.get(field_name) and not data.get(f"clear_{field_name}"):
                setattr(self, f"_encrypted_{encrypted_name}", getattr(self.instance, encrypted_name, ""))

        username = data.get("sms_username", "").strip()
        has_sms_key = bool(getattr(self, "_encrypted_sms_api_key_encrypted", ""))
        if bool(username) != has_sms_key:
            self.add_error(
                "sms_username",
                "Enter both the Africa's Talking username and API key, or clear both.",
            )

        phone_number_id = data.get("whatsapp_phone_number_id", "").strip()
        has_whatsapp_token = bool(
            getattr(self, "_encrypted_whatsapp_access_token_encrypted", "")
        )
        if bool(phone_number_id) != has_whatsapp_token:
            self.add_error(
                "whatsapp_phone_number_id",
                "Enter both the WhatsApp phone number ID and access token, or clear both.",
            )
        if phone_number_id and not phone_number_id.isdigit():
            self.add_error("whatsapp_phone_number_id", "Enter the numeric WhatsApp phone number ID.")
        version = data.get("whatsapp_api_version", "")
        if version and not re.fullmatch(r"v\d{1,2}\.0", version):
            self.add_error("whatsapp_api_version", "Use a Graph API version such as v27.0.")
        return data

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.tenant = self.tenant
        self._save_secrets(instance)
        if commit:
            instance.save()
        return instance


class TenantNotificationSettingsForm(forms.ModelForm):
    recipient_emails = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Enter one or more email addresses, separated by commas or new lines.",
    )

    class Meta:
        model = TenantNotificationSettings
        fields = [
            "recipient_emails",
            "payment_notifications",
            "expiring_customer_notifications",
            "router_failure_notifications",
        ]

    def __init__(self, *args, tenant, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        if self.instance.pk:
            self.fields["recipient_emails"].initial = self.instance.recipient_emails.replace(",", "\n")
        style(self)

    def clean_recipient_emails(self):
        raw = self.cleaned_data["recipient_emails"]
        recipients = []
        for item in raw.replace(",", "\n").splitlines():
            email = item.strip()
            if not email:
                continue
            try:
                validate_email(email)
            except ValidationError:
                raise forms.ValidationError(f"Invalid email address: {email}")
            if email.lower() not in {value.lower() for value in recipients}:
                recipients.append(email)
        return "\n".join(recipients)

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.tenant = self.tenant
        if commit:
            instance.save()
        return instance
