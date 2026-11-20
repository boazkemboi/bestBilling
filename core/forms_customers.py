from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q

from .models import Customer, Package, Router


class CustomerCreateForm(forms.ModelForm):
    password = forms.CharField(
        min_length=4,
        strip=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Initial subscriber password. It will not be displayed in the customer list.",
    )

    class Meta:
        model = Customer
        fields = [
            "name",
            "phone",
            "username",
            "password",
            "account_number",
            "service_type",
            "package",
            "mac_address",
            "ip_address",
            "mikrotik_router",
            "pppoe_username",
            "pppoe_password",
        ]
        widgets = {
            "pppoe_password": forms.PasswordInput(render_value=False),
        }

    def __init__(self, *args, tenant, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant

        self.fields["package"].queryset = Package.objects.filter(
            tenant=tenant,
            is_active=True,
        ).order_by("name")
        self.fields["package"].required = False

        self.fields["name"].required = False
        self.fields["account_number"].required = False
        self.fields["mac_address"].required = False
        self.fields["ip_address"].required = False
        self.fields["pppoe_username"].required = False
        self.fields["pppoe_password"].required = False

        self.fields["mikrotik_router"].queryset = Router.objects.filter(tenant=tenant, is_enabled=True).order_by("name")
        self.fields["mikrotik_router"].required = False
        self.fields["mikrotik_router"].empty_label = "Default router"
        self.fields["mikrotik_router"].label = "Router"

        self.fields["service_type"].widget.attrs["class"] = "form-select"

        for field in self.fields.values():
            if isinstance(field.widget, forms.Select):
                field.widget.attrs["class"] = "form-select"
            elif isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs["class"] = "form-check-input"
            else:
                field.widget.attrs["class"] = "form-control"

    def clean_username(self):
        username = self.cleaned_data["username"].strip()

        if Customer.objects.filter(
            tenant=self.tenant,
            username=username,
        ).exists():
            raise ValidationError("This username is already registered for this ISP.")

        return username

    def clean_account_number(self):
        account_number = (self.cleaned_data.get("account_number") or "").strip()

        if account_number and Customer.objects.filter(
            tenant=self.tenant,
            account_number=account_number,
        ).exists():
            raise ValidationError("This account number is already in use.")

        return account_number or None

    def clean_pppoe_username(self):
        username = (self.cleaned_data.get("pppoe_username") or "").strip()

        if username and Customer.objects.filter(
            tenant=self.tenant,
            pppoe_username=username,
        ).exists():
            raise ValidationError("This PPPoE username is already in use.")

        return username or None

    def clean(self):
        cleaned = super().clean()

        from .limits import check_can_add
        limit_msg = check_can_add(self.tenant, "customers")
        if limit_msg:
            raise ValidationError(limit_msg)

        package = cleaned.get("package")
        service_type = cleaned.get("service_type")

        if package and service_type and package.service_type != service_type:
            self.add_error(
                "package",
                "The selected package does not match the subscriber's service type.",
            )

        if service_type == "pppoe":
            if not cleaned.get("pppoe_username"):
                self.add_error("pppoe_username", "Enter the PPPoE username.")
            if not cleaned.get("pppoe_password"):
                self.add_error("pppoe_password", "Enter the PPPoE password.")

        return cleaned

    def save(self, commit=True):
        customer = super().save(commit=False)
        customer.tenant = self.tenant

        # Registration does not activate service or synchronize a router.
        customer.is_active = False
        customer.expiry_date = None

        if commit:
            customer.save()
            self.save_m2m()

        return customer


class CustomerUpdateForm(forms.ModelForm):
    """Edit subscriber details without exposing or changing stored passwords."""

    class Meta:
        model = Customer
        fields = [
            "name",
            "phone",
            "username",
            "account_number",
            "service_type",
            "package",
            "mac_address",
            "ip_address",
            "mikrotik_router",
            "pppoe_username",
        ]

    def __init__(self, *args, tenant, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant

        package_filter = Q(is_active=True)
        if self.instance and self.instance.pk and self.instance.package_id:
            package_filter |= Q(pk=self.instance.package_id)

        self.fields["package"].queryset = Package.objects.filter(
            tenant=tenant,
        ).filter(package_filter).order_by("name")
        self.fields["package"].required = False
        self.fields["name"].required = False
        self.fields["account_number"].required = False
        self.fields["mac_address"].required = False
        self.fields["ip_address"].required = False
        self.fields["pppoe_username"].required = False
        self.fields["mikrotik_router"].queryset = Router.objects.filter(tenant=tenant).order_by("name")
        self.fields["mikrotik_router"].required = False
        self.fields["mikrotik_router"].empty_label = "Default router"
        self.fields["mikrotik_router"].label = "Router"

        for field in self.fields.values():
            if isinstance(field.widget, forms.Select):
                field.widget.attrs["class"] = "form-select"
            else:
                field.widget.attrs["class"] = "form-control"

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        duplicate = Customer.objects.filter(
            tenant=self.tenant,
            username=username,
        ).exclude(pk=self.instance.pk)

        if duplicate.exists():
            raise ValidationError(
                "This username is already registered for this ISP."
            )
        return username

    def clean_account_number(self):
        account_number = (
            self.cleaned_data.get("account_number") or ""
        ).strip()

        if account_number and Customer.objects.filter(
            tenant=self.tenant,
            account_number=account_number,
        ).exclude(pk=self.instance.pk).exists():
            raise ValidationError("This account number is already in use.")

        return account_number or None

    def clean_pppoe_username(self):
        username = (
            self.cleaned_data.get("pppoe_username") or ""
        ).strip()

        if username and Customer.objects.filter(
            tenant=self.tenant,
            pppoe_username=username,
        ).exclude(pk=self.instance.pk).exists():
            raise ValidationError("This PPPoE username is already in use.")

        return username or None

    def clean(self):
        cleaned = super().clean()
        package = cleaned.get("package")
        service_type = cleaned.get("service_type")

        if package and service_type and package.service_type != service_type:
            self.add_error(
                "package",
                "The selected package does not match the subscriber's service type.",
            )

        if service_type == "pppoe" and not cleaned.get("pppoe_username"):
            self.add_error(
                "pppoe_username",
                "Enter the PPPoE username for this subscriber.",
            )

        return cleaned

    def save(self, commit=True):
        customer = super().save(commit=False)
        customer.tenant = self.tenant

        if commit:
            customer.save()
            self.save_m2m()

        return customer

class CustomerActivationForm(forms.Form):
    package = forms.ModelChoiceField(
        queryset=Package.objects.none(),
        label="Subscription package",
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    payment_method = forms.ChoiceField(
        choices=[
            ("cash", "Cash"),
            ("bank", "Bank"),
            ("other", "Other"),
        ],
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    payment_reference = forms.CharField(
        max_length=100,
        required=False,
        label="Payment reference / receipt (optional)",
        widget=forms.TextInput(attrs={
            "class": "form-control",
            "placeholder": "Receipt number or transaction reference",
        }),
    )

    def __init__(self, *args, tenant, customer, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["package"].queryset = Package.objects.filter(
            tenant=tenant,
            is_active=True,
            service_type=customer.service_type,
        ).order_by("price", "name")
