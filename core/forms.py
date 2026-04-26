from django import forms
from django.core.exceptions import ValidationError

from .models import HierarchyLevel, JobPosition


class HierarchyLevelForm(forms.Form):
    name = forms.CharField(
        label="Nivel de hierarquia",
        max_length=120,
        widget=forms.TextInput(attrs={"placeholder": "Ex.: Direcao"}),
    )
    order = forms.IntegerField(
        label="Ordem",
        min_value=0,
        initial=0,
        widget=forms.NumberInput(attrs={"inputmode": "numeric"}),
    )

    def __init__(self, *args, company, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company

    def clean_name(self):
        name = self.cleaned_data["name"].strip()

        if HierarchyLevel.objects.filter(company=self.company, name__iexact=name).exists():
            raise ValidationError("Ja existe um nivel de hierarquia com este nome.")

        return name


class JobPositionForm(forms.Form):
    name = forms.CharField(
        label="Cargo",
        max_length=140,
        widget=forms.TextInput(attrs={"placeholder": "Ex.: Gestor comercial"}),
    )
    hierarchy_level = forms.ModelChoiceField(
        label="Nivel de hierarquia",
        queryset=HierarchyLevel.objects.none(),
        empty_label="Selecione um nivel",
    )

    def __init__(self, *args, company, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        self.fields["hierarchy_level"].queryset = HierarchyLevel.objects.filter(
            company=company,
            is_active=True,
        )

    def clean_name(self):
        name = self.cleaned_data["name"].strip()

        if JobPosition.objects.filter(company=self.company, name__iexact=name).exists():
            raise ValidationError("Ja existe um cargo com este nome.")

        return name

    def clean_hierarchy_level(self):
        hierarchy_level = self.cleaned_data["hierarchy_level"]

        if hierarchy_level.company_id != self.company.id:
            raise ValidationError("Selecione um nivel de hierarquia desta empresa.")

        return hierarchy_level
