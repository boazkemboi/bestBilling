from django import forms
from django.utils.text import slugify

from .forms_platform import style
from .models import TenantCustomerField


class TenantCustomerFieldForm(forms.ModelForm):
    choice_options = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text="For dropdowns, enter one option per line.",
    )

    class Meta:
        model = TenantCustomerField
        fields = ["label", "field_type", "is_required", "position"]

    def __init__(self, *args, tenant, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        if self.instance.pk:
            self.fields["choice_options"].initial = "\n".join(
                self.instance.options
            )
        style(self)

    def clean(self):
        data = super().clean()
        field_type = data.get("field_type")
        raw_options = data.get("choice_options", "")
        options = [option.strip() for option in raw_options.splitlines()]
        options = list(dict.fromkeys(option for option in options if option))

        if field_type == "choice":
            if len(options) < 2:
                self.add_error("choice_options", "Enter at least two dropdown options.")
            if len(options) > 30 or any(len(option) > 80 for option in options):
                self.add_error(
                    "choice_options",
                    "Use up to 30 options, each no longer than 80 characters.",
                )
        elif options:
            self.add_error(
                "choice_options",
                "Dropdown options are only available for the dropdown field type.",
            )

        data["options"] = options if field_type == "choice" else []
        label = data.get("label", "").strip()
        slug = slugify(label)[:40]
        if not slug:
            self.add_error("label", "Use a label that can form a field identifier.")
        elif TenantCustomerField.objects.filter(
            tenant=self.tenant,
            slug=slug,
        ).exclude(pk=self.instance.pk).exists():
            self.add_error("label", "A custom field with this label already exists.")
        data["slug"] = slug
        return data

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.tenant = self.tenant
        instance.slug = self.cleaned_data["slug"]
        instance.options = self.cleaned_data["options"]
        if commit:
            instance.save()
        return instance
