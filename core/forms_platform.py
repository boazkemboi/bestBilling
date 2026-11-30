import re

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ImproperlyConfigured, ValidationError

from tenants.models import SaaSPlan, Tenant, TenantDomain

from .crypto import encrypt_secret
from .models import PlatformMpesaSettings

RESERVED_SLUGS = {
    "www", "admin", "platform", "api", "app", "static", "mail", "root",
    "login", "billing", "register", "registration",
}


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


class ISPRegistrationForm(forms.Form):
    name = forms.CharField(max_length=150, label="ISP name")
    slug = forms.SlugField(
        max_length=80,
        label="Subdomain",
        help_text="This becomes your address, for example yourname.bestallies.top.",
    )
    contact_email = forms.EmailField(label="Business email")
    contact_phone = forms.CharField(max_length=20, required=False)
    owner_username = forms.CharField(max_length=150, label="Administrator username")
    owner_email = forms.EmailField(label="Administrator email")
    password = forms.CharField(
        label="Password",
        strip=False,
        widget=forms.PasswordInput(render_value=False),
    )
    password_confirm = forms.CharField(
        label="Confirm password",
        strip=False,
        widget=forms.PasswordInput(render_value=False),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)

    def clean_slug(self):
        slug = self.cleaned_data["slug"].lower()
        if slug in RESERVED_SLUGS or Tenant.objects.filter(slug=slug).exists():
            raise forms.ValidationError("This subdomain is unavailable.")
        if TenantDomain.objects.filter(domain=f"{slug}.bestallies.top").exists():
            raise forms.ValidationError("This subdomain is already registered.")
        return slug

    def clean_owner_username(self):
        username = self.cleaned_data["owner_username"].strip()
        if get_user_model().objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("This username is already in use.")
        return username

    def clean(self):
        data = super().clean()
        password = data.get("password")
        confirmation = data.get("password_confirm")
        username = data.get("owner_username")
        email = data.get("owner_email")
        if password and confirmation and password != confirmation:
            self.add_error("password_confirm", "The passwords do not match.")
        if password and username:
            try:
                validate_password(password, user=get_user_model()(username=username, email=email or ""))
            except ValidationError as exc:
                self.add_error("password", exc)
        return data


class PlatformMpesaSettingsForm(forms.ModelForm):
    consumer_key = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave blank to keep the current key. If no custom credentials are saved, the existing environment credentials are used.",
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

    class Meta:
        model = PlatformMpesaSettings
        fields = ["is_enabled", "environment", "shortcode"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)

    def clean(self):
        data = super().clean()
        encrypted = {}
        for field in ("consumer_key", "consumer_secret", "passkey"):
            value = data.get(field, "")
            model_field = f"{field}_encrypted"
            if value:
                try:
                    encrypted[model_field] = encrypt_secret(value)
                except ImproperlyConfigured:
                    self.add_error(
                        field,
                        "Credentials cannot be saved because BA_ENCRYPTION_KEYS is missing or invalid.",
                    )
            else:
                encrypted[model_field] = getattr(self.instance, model_field, "")

        shortcode = data.get("shortcode", "").strip()
        if shortcode and not re.fullmatch(r"\d{5,10}", shortcode):
            self.add_error("shortcode", "Enter a 5–10 digit Safaricom shortcode.")
        if data.get("is_enabled"):
            if not shortcode:
                self.add_error("shortcode", "A shortcode is required when SaaS M-Pesa is enabled.")
            if not all(encrypted.values()):
                self.add_error(None, "Configure the consumer key, consumer secret, and passkey before enabling M-Pesa.")
        self._encrypted_credentials = encrypted
        return data

    def save(self, commit=True):
        instance = super().save(commit=False)
        for field, value in getattr(self, "_encrypted_credentials", {}).items():
            setattr(instance, field, value)
        if commit:
            instance.save()
        return instance


class SaaSRenewalForm(forms.Form):
    plan = forms.ModelChoiceField(
        queryset=SaaSPlan.objects.filter(is_active=True),
        help_text="Subscription period begins or extends after M-Pesa confirms payment.",
    )
    phone = forms.CharField(max_length=20, label="M-Pesa phone number")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)


class PlanForm(forms.ModelForm):
    class Meta:
        model = SaaSPlan
        fields = ["name", "code", "description", "price", "currency", "billing_cycle",
                  "max_customers", "max_routers", "max_staff", "is_active", "is_popular"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)

    def clean_is_popular(self):
        is_popular = self.cleaned_data["is_popular"]
        if is_popular and SaaSPlan.objects.filter(is_popular=True).exclude(
            pk=self.instance.pk
        ).exists():
            raise forms.ValidationError("Only one plan can be highlighted as popular.")
        return is_popular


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
