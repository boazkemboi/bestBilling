from django import forms

from .forms_platform import style
from .models import HotspotPortalSettings, Router


class HotspotPortalSettingsForm(forms.ModelForm):
    class Meta:
        model = HotspotPortalSettings
        fields = [
            "router",
            "portal_title",
            "description",
            "color_scheme",
            "card_shape",
            "package_display_mode",
        ]
        widgets = {
            "description": forms.TextInput(attrs={"placeholder": "A short welcome message"}),
        }

    def __init__(self, *args, tenant, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["router"].queryset = Router.objects.filter(
            tenant=tenant,
        ).order_by("name")
        self.fields["router"].help_text = "Settings and downloads are kept separate for each router."
        self.fields["package_display_mode"].help_text = (
            "Automatic mode includes active hotspot packages. Manual mode leaves plan content for you to edit in the downloaded file."
        )
        style(self)

    def clean_portal_title(self):
        title = self.cleaned_data["portal_title"].strip()
        if not title:
            raise forms.ValidationError("Enter a title for the hotspot login page.")
        return title
