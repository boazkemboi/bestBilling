from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from tenants.models import SaaSPlan, Tenant, TenantDomain

RESERVED_SLUGS = {"www", "admin", "platform", "api", "app", "static", "mail", "root"}


def style(form):
    for field in form.fields.values():
        w = field.widget
        if isinstance(w, forms.CheckboxInput):
            w.attrs["class"] = "form-check-input"
        elif isinstance(w, forms.Select):
            w.attrs["class"] = "form-select"
        else:
            w.attrs["class"] = "form-control"
    return form


def clean_domain_value(value):
    value = (value or "").strip().lower().rstrip(".")
    if not value:
        return ""
    try:
        TenantDomain(domain=value).clean()
    except ValidationError as exc:
        raise forms.ValidationError(exc.messages)
    if TenantDomain.objects.filter(domain=value).exists():
        raise forms.ValidationError("This domain is already registered.")
    return value


class TenantCreateForm(forms.Form):
    name = forms.CharField(max_length=150)
    slug = forms.SlugField(max_length=80, help_text="Short unique name, e.g. isp1")
    contact_email = forms.EmailField(required=False)
    contact_phone = forms.CharField(max_length=20, required=False)
    domain = forms.CharField(max_length=253, required=False, help_text="e.g. isp1.bestallies.top")
    domain_verified = forms.BooleanField(required=False, help_text="Tick only once DNS and Nginx for this domain are ready.")
    owner_username = forms.CharField(max_length=150)
    owner_email = forms.EmailField(required=False)
    owner_password = forms.CharField(required=False, widget=forms.PasswordInput(render_value=False),
                                     help_text="Required for a new user. Ignored if the username already exists.")
    plan = forms.ModelChoiceField(queryset=SaaSPlan.objects.filter(is_active=True), required=False,
                                  help_text="Optional: starts a trial on this plan.")
    trial_days = forms.IntegerField(min_value=1, max_value=365, initial=14, required=False)
    activate_now = forms.BooleanField(required=False, initial=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)

    def clean_slug(self):
        slug = self.cleaned_data["slug"].lower()
        if slug in RESERVED_SLUGS or Tenant.objects.filter(slug=slug).exists():
            raise forms.ValidationError("This identifier is not available.")
        return slug

    def clean_domain(self):
        return clean_domain_value(self.cleaned_data.get("domain"))

    def clean(self):
        data = super().clean()
        username = data.get("owner_username")
        if username and not get_user_model().objects.filter(username=username).exists():
            password = data.get("owner_password")
            if not password:
                self.add_error("owner_password", "A password is required for a new owner account.")
            else:
                try:
                    validate_password(password, user=get_user_model()(
                        username=username, email=data.get("owner_email", "")))
                except ValidationError as exc:
                    self.add_error("owner_password", exc)
        return data


class PlanForm(forms.ModelForm):
    class Meta:
        model = SaaSPlan
        fields = ["name", "code", "description", "price", "currency", "billing_cycle",
                  "max_customers", "max_routers", "max_staff", "is_active"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)


class DomainForm(forms.Form):
    domain = forms.CharField(max_length=253)
    is_primary = forms.BooleanField(required=False)
    is_verified = forms.BooleanField(required=False, help_text="Tick only once DNS and Nginx are ready.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)

    def clean_domain(self):
        value = clean_domain_value(self.cleaned_data.get("domain"))
        if not value:
            raise forms.ValidationError("Enter a domain.")
        return value


class SubscriptionForm(forms.Form):
    plan = forms.ModelChoiceField(queryset=SaaSPlan.objects.filter(is_active=True))
    status = forms.ChoiceField(choices=[("trialing", "Trial"), ("active", "Active (paid)")])
    trial_days = forms.IntegerField(min_value=1, max_value=365, initial=14, required=False,
                                    help_text="Used for trials only.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)


class AdministratorCreateForm(forms.Form):
    username = forms.CharField(max_length=150, label="Administrator username")
    email = forms.EmailField(required=False)
    password = forms.CharField(
        label="Initial password",
        widget=forms.PasswordInput(render_value=False),
        strip=False,
    )
    password_confirm = forms.CharField(
        label="Confirm initial password",
        widget=forms.PasswordInput(render_value=False),
        strip=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        User = get_user_model()

        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError(
                "This username already exists. Choose another username."
            )

        return username

    def clean(self):
        data = super().clean()
        password = data.get("password")
        confirmation = data.get("password_confirm")
        username = data.get("username")
        email = data.get("email", "")

        if password and confirmation and password != confirmation:
            self.add_error("password_confirm", "The passwords do not match.")

        if password and username:
            User = get_user_model()
            candidate = User(username=username, email=email)
            try:
                validate_password(password, user=candidate)
            except ValidationError as exc:
                self.add_error("password", exc)

        return data


class PaymentRecordForm(forms.Form):
    amount = forms.DecimalField(min_value=0.01, max_digits=10, decimal_places=2)
    reference = forms.CharField(max_length=100, label="M-Pesa / bank reference")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)

    def clean_reference(self):
        return self.cleaned_data["reference"].strip().upper()
