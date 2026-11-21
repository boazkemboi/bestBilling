from django import forms

from tenants.models import Tenant

from .forms_platform import style


TIMEZONE_CHOICES = [
    ("Africa/Nairobi", "Africa/Nairobi"),
    ("Africa/Kampala", "Africa/Kampala"),
    ("Africa/Dar_es_Salaam", "Africa/Dar es Salaam"),
    ("Africa/Kigali", "Africa/Kigali"),
    ("Africa/Addis_Ababa", "Africa/Addis Ababa"),
    ("UTC", "UTC"),
    ("Europe/London", "Europe/London"),
    ("America/New_York", "America/New York"),
]


class TenantSettingsForm(forms.ModelForm):
    timezone = forms.ChoiceField(
        choices=TIMEZONE_CHOICES,
        help_text="Timezone used for your business-facing settings.",
    )

    class Meta:
        model = Tenant
        fields = [
            "name",
            "legal_name",
            "contact_email",
            "contact_phone",
            "timezone",
            "currency",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        current_timezone = getattr(self.instance, "timezone", "")
        if current_timezone and current_timezone not in dict(TIMEZONE_CHOICES):
            self.fields["timezone"].choices = [
                *TIMEZONE_CHOICES,
                (current_timezone, f"{current_timezone} (current)"),
            ]
        style(self)

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if not name:
            raise forms.ValidationError("Enter a business name.")
        return name

    def clean_legal_name(self):
        return self.cleaned_data.get("legal_name", "").strip()

    def clean_currency(self):
        currency = self.cleaned_data["currency"].strip().upper()
        if len(currency) != 3 or not currency.isalpha():
            raise forms.ValidationError("Enter a three-letter currency code, such as KES.")
        return currency
