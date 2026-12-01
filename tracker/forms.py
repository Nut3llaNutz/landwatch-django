from datetime import date

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from .models import Project, Remark


class ProjectForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = ["title", "district", "project_type", "start_date", "total_owners",
                  "owners_consented", "compensation_total", "compensation_paid", "has_litigation"]
        widgets = {"start_date": forms.DateInput(attrs={"type": "date"})}

    # Data validation (Unit IV)
    def clean(self):
        data = super().clean()
        total, consented = data.get("total_owners"), data.get("owners_consented")
        if total is not None and consented is not None and consented > total:
            self.add_error("owners_consented", "Consented owners cannot be more than total owners.")
        comp, paid = data.get("compensation_total"), data.get("compensation_paid")
        if comp is not None and paid is not None and paid > comp:
            self.add_error("compensation_paid", "Compensation paid cannot exceed the total compensation.")
        return data

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            css = "form-check-input" if name == "has_litigation" else "form-control"
            if name in ("district", "project_type"):
                css = "form-select"
            field.widget.attrs["class"] = css


class StageCompleteForm(forms.Form):
    actual_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date", "class": "form-control form-control-sm"}))

    def __init__(self, *args, project=None, **kwargs):
        self.project = project
        super().__init__(*args, **kwargs)

    def clean_actual_date(self):
        d = self.cleaned_data["actual_date"]
        if d > date.today():
            raise forms.ValidationError("Completion date cannot be in the future.")
        if self.project and d < self.project.start_date:
            raise forms.ValidationError("Completion date cannot be earlier than project start date.")
        return d


class RemarkForm(forms.ModelForm):
    class Meta:
        model = Remark
        fields = ["text"]
        widgets = {"text": forms.Textarea(attrs={"rows": 2, "class": "form-control",
                                                 "placeholder": "Add a note, e.g. reason for delay..."})}


class RegisterForm(UserCreationForm):
    email = forms.EmailField(required=True, label="Email address")

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password1"].label = "Password"
        self.fields["password2"].label = "Confirm password"
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-control"

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()
