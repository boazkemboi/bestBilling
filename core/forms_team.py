from django import forms

from tenants.models import TenantMembership

from .forms_platform import style

LABELS = dict(TenantMembership.Role.choices)
PASSWORD_WIDGET = lambda: forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"})


def _choices(roles):
    return [(r, LABELS[r]) for r in roles]


class TeamAddForm(forms.Form):
    username = forms.CharField(max_length=150)
    email = forms.EmailField(required=False)
    role = forms.ChoiceField(choices=[])
    password = forms.CharField(widget=PASSWORD_WIDGET(), strip=False,
                               help_text="Share this with the person securely. They can sign in straight away.")

    def __init__(self, *args, allowed_roles, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].choices = _choices(allowed_roles)
        style(self)


class RoleForm(forms.Form):
    role = forms.ChoiceField(choices=[])

    def __init__(self, *args, allowed_roles, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].choices = _choices(allowed_roles)
        style(self)


class PasswordForm(forms.Form):
    password = forms.CharField(label="New password", widget=PASSWORD_WIDGET(), strip=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)
