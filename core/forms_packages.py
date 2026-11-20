from datetime import timedelta

from django import forms
from django.core.exceptions import ValidationError

from .models import Package


class PackageForm(forms.ModelForm):
    class Meta:
        model = Package
        fields = [
            "name",
            "price",
            "speed",
            "duration",
            "code",
            "service_type",
            "mikrotik_profile",
        ]
        widgets = {
            "duration": forms.TextInput(attrs={
                "placeholder": "1:00:00",
            }),
            "price": forms.NumberInput(attrs={
                "min": "0",
                "step": "0.01",
            }),
        }
        help_texts = {
            "duration": "Enter a duration such as 1:00:00 (one hour) or 1 00:00:00 (one day).",
            "code": "Optional. Must be unique within this ISP.",
            "mikrotik_profile": "The corresponding Hotspot or PPP profile on your router.",
        }

    def __init__(self, *args, tenant, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant

        for field in self.fields.values():
            if isinstance(field.widget, forms.Select):
                field.widget.attrs["class"] = "form-select"
            else:
                field.widget.attrs["class"] = "form-control"

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if not name:
            raise ValidationError("Enter a package name.")
        return name

    def clean_code(self):
        code = (self.cleaned_data.get("code") or "").strip()

        if code:
            duplicate = Package.objects.filter(
                tenant=self.tenant,
                code=code,
            )
            if self.instance and self.instance.pk:
                duplicate = duplicate.exclude(pk=self.instance.pk)

            if duplicate.exists():
                raise ValidationError(
                    "This package code is already used by your ISP."
                )

        return code or None

    def clean_duration(self):
        duration = self.cleaned_data["duration"]
        if duration <= timedelta(0):
            raise ValidationError("Package duration must be greater than zero.")
        return duration

    def clean_price(self):
        price = self.cleaned_data["price"]
        if price < 0:
            raise ValidationError("Package price cannot be negative.")
        return price

    def save(self, commit=True):
        package = super().save(commit=False)
        package.tenant = self.tenant

        if commit:
            package.save()
            self.save_m2m()

        return package
