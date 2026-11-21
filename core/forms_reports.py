from django import forms


class DailyReportFilterForm(forms.Form):
    report_date = forms.DateField(
        required=False,
        label="Report date",
        widget=forms.DateInput(attrs={"type": "date", "class": "form-control"}),
    )


class PeriodReportFilterForm(forms.Form):
    from_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date", "class": "form-control"}),
    )
    to_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date", "class": "form-control"}),
    )

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get("from_date")
        end = cleaned_data.get("to_date")
        if start and end and start > end:
            self.add_error("to_date", "End date must be on or after the start date.")
        return cleaned_data
