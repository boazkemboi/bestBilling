from django import forms

from .forms_platform import style
from .models import Customer, Package, Router
from .voucher_services import normalize_voucher_code


class VoucherBatchForm(forms.Form):
    batch_name = forms.CharField(max_length=100, required=False)
    package = forms.ModelChoiceField(queryset=Package.objects.none())
    router = forms.ModelChoiceField(queryset=Router.objects.none())
    quantity = forms.IntegerField(min_value=1, max_value=300, initial=20)
    expiry_days = forms.IntegerField(min_value=1, max_value=365, initial=30)

    def __init__(self, *args, tenant, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["package"].queryset = Package.objects.filter(
            tenant=tenant,
            is_active=True,
            service_type="hotspot",
        ).order_by("name")
        self.fields["router"].queryset = Router.objects.filter(
            tenant=tenant,
            is_enabled=True,
        ).order_by("name")
        style(self)


class VoucherRefillForm(forms.Form):
    customer = forms.ModelChoiceField(queryset=Customer.objects.none())
    voucher_code = forms.CharField(max_length=24)

    def __init__(self, *args, tenant, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["customer"].queryset = Customer.objects.filter(
            tenant=tenant,
            service_type="hotspot",
        ).order_by("username")
        self.fields["customer"].label_from_instance = (
            lambda customer: f"{customer.username} — {customer.phone}"
        )
        style(self)

    def clean_voucher_code(self):
        code = normalize_voucher_code(self.cleaned_data["voucher_code"])
        if not code:
            raise forms.ValidationError("Enter a valid 16-character voucher code.")
        return code
