from django import forms

from .forms_platform import style
from .models import Customer


CHANNEL_CHOICES = [
    ("sms", "SMS"),
    ("whatsapp", "WhatsApp"),
    ("both", "WhatsApp and SMS"),
]


class SingleMessageForm(forms.Form):
    customer = forms.ModelChoiceField(queryset=Customer.objects.none())
    channel = forms.ChoiceField(choices=CHANNEL_CHOICES)
    body = forms.CharField(
        max_length=4096,
        widget=forms.Textarea(attrs={"rows": 5}),
        help_text="Placeholders: [[name]], [[user_name]], [[phone]], [[company_name]].",
    )

    def __init__(self, *args, tenant, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["customer"].queryset = Customer.objects.filter(
            tenant=tenant,
            is_active=True,
            messaging_consent=True,
        ).order_by("username")[:1000]
        style(self)


class BulkMessageForm(forms.Form):
    audience = forms.ChoiceField(choices=[
        ("all", "All opted-in active subscribers"),
        ("hotspot", "Opted-in active hotspot subscribers"),
        ("pppoe", "Opted-in active PPPoE subscribers"),
    ])
    channel = forms.ChoiceField(choices=CHANNEL_CHOICES)
    body = forms.CharField(
        max_length=4096,
        widget=forms.Textarea(attrs={"rows": 5}),
        help_text="Only subscribers with recorded messaging consent will be included.",
    )
    confirm_send = forms.BooleanField(
        required=True,
        label="I confirm sending this message to the selected audience.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)
