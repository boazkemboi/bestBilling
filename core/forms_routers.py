from django import forms
from django.db import transaction

from .forms_platform import style
from .models import Router
from .router_validators import validate_router_target


class RouterForm(forms.ModelForm):
    password = forms.CharField(
        required=False, label="API password",
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}),
        help_text="Never shown after saving. Leave blank when editing to keep the current password.",
    )

    class Meta:
        model = Router
        fields = ["name", "description", "host", "api_port", "use_ssl",
                  "username", "password", "is_enabled", "is_default"]

    def __init__(self, *args, tenant, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        style(self)

    def clean_host(self):
        host = self.cleaned_data["host"].strip()
        validate_router_target(host)
        return host

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        clash = Router.objects.filter(tenant=self.tenant, name__iexact=name)
        if self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("You already have a router with this name.")
        return name

    def clean(self):
        data = super().clean()
        if not self.instance.pk:
            from .limits import check_can_add
            limit_msg = check_can_add(self.tenant, "routers")
            if limit_msg:
                raise forms.ValidationError(limit_msg)
        if not self.instance.pk and not data.get("password"):
            self.add_error("password", "A password is required.")
        return data

    def save(self, commit=True):
        router = super().save(commit=False)
        router.tenant = self.tenant
        password = self.cleaned_data.get("password")
        if password:
            router.set_password(password)
        if commit:
            with transaction.atomic():
                others = Router.objects.filter(tenant=self.tenant)
                if not others.exclude(pk=router.pk).exists():
                    router.is_default = True  # the first router is the default
                if router.is_default:
                    others.filter(is_default=True).exclude(pk=router.pk).update(is_default=False)
                router.save()
        return router
