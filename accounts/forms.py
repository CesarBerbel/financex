from django import forms
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.forms import ReadOnlyPasswordHashField
from django.core.exceptions import ValidationError

from .models import CompanyMembership, User
from .services import add_or_update_company_person
from core.models import JobPosition


class CompanyAuthenticationForm(AuthenticationForm):
    username = forms.EmailField(
        label="Email",
        widget=forms.EmailInput(
            attrs={
                "autofocus": True,
                "autocomplete": "email",
                "placeholder": "pessoa@exemplo.pt",
            }
        ),
    )
    password = forms.CharField(
        label="Senha",
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "current-password",
                "placeholder": "A sua senha",
            }
        ),
    )


class CompanyRegistrationForm(forms.Form):
    company_name = forms.CharField(
        label="Nome da empresa",
        max_length=180,
        widget=forms.TextInput(attrs={"autocomplete": "organization"}),
    )
    company_nif = forms.CharField(
        label="NIF da empresa",
        max_length=9,
        min_length=9,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )
    company_email = forms.EmailField(
        label="Email de acesso",
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    company_phone = forms.CharField(
        label="Telefone da empresa",
        max_length=30,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "tel"}),
    )
    company_city = forms.CharField(
        label="Cidade",
        max_length=80,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "address-level2"}),
    )
    password1 = forms.CharField(
        label="Senha do dono responsavel",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Confirmacao da senha",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    owner_full_name = forms.CharField(
        label="Nome do dono responsavel",
        max_length=180,
        widget=forms.TextInput(attrs={"autocomplete": "name"}),
    )
    owner_nif = forms.CharField(
        label="NIF do dono responsavel",
        max_length=9,
        min_length=9,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )
    owner_email = forms.EmailField(
        label="Email do dono responsavel",
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    owner_phone = forms.CharField(
        label="Telefone do dono responsavel",
        max_length=30,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "tel"}),
    )

    def clean_company_nif(self):
        nif = self.cleaned_data["company_nif"]

        if User.objects.filter(nif=nif).exists():
            raise ValidationError("Ja existe uma conta com este NIF.")
        return nif

    def clean_owner_nif(self):
        nif = self.cleaned_data["owner_nif"]

        if User.objects.filter(nif=nif).exists():
            raise ValidationError("Ja existe uma conta com este NIF.")
        return nif

    def clean(self):
        cleaned_data = super().clean()
        company_nif = cleaned_data.get("company_nif")
        owner_nif = cleaned_data.get("owner_nif")
        password1 = cleaned_data.get("password1")
        password2 = cleaned_data.get("password2")

        if company_nif and owner_nif and company_nif == owner_nif:
            self.add_error("owner_nif", "O NIF da pessoa fisica deve ser diferente do NIF da empresa.")

        if password1 and password2 and password1 != password2:
            self.add_error("password2", "As senhas nao conferem.")

        if password1:
            owner = User(
                email=cleaned_data.get("owner_email", ""),
                nif=owner_nif or "",
                full_name=cleaned_data.get("owner_full_name", ""),
                account_type=User.AccountType.INDIVIDUAL,
            )
            try:
                validate_password(password1, owner)
            except ValidationError as error:
                self.add_error("password1", error)

        return cleaned_data

    def save(self):
        company = User.objects.create_user(
            email=self.cleaned_data["company_email"],
            password=None,
            nif=self.cleaned_data["company_nif"],
            company_name=self.cleaned_data["company_name"],
            phone=self.cleaned_data.get("company_phone", ""),
            city=self.cleaned_data.get("company_city", ""),
        )
        owner = User.objects.create_person(
            email=self.cleaned_data["owner_email"],
            nif=self.cleaned_data["owner_nif"],
            full_name=self.cleaned_data["owner_full_name"],
            phone=self.cleaned_data.get("owner_phone", ""),
        )
        owner.set_password(self.cleaned_data["password1"])
        owner.save(update_fields=["password"])
        CompanyMembership.objects.create(
            company=company,
            person=owner,
            role=CompanyMembership.Role.OWNER,
            notes="Dono responsavel criado no cadastro da empresa.",
        )
        return owner


class CompanyPersonForm(forms.Form):
    full_name = forms.CharField(
        label="Nome completo",
        max_length=180,
        widget=forms.TextInput(attrs={"autocomplete": "name"}),
    )
    nif = forms.CharField(
        label="NIF",
        max_length=9,
        min_length=9,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )
    email = forms.EmailField(
        label="Email",
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    phone = forms.CharField(
        label="Telefone",
        max_length=30,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "tel"}),
    )
    roles = forms.MultipleChoiceField(
        label="Vinculos",
        choices=[
            choice
            for choice in CompanyMembership.Role.choices
            if choice[0] != CompanyMembership.Role.OWNER
        ],
        widget=forms.CheckboxSelectMultiple,
    )
    job_position = forms.ModelChoiceField(
        label="Cargo",
        queryset=JobPosition.objects.none(),
        empty_label="Selecione um cargo",
        required=False,
    )
    password1 = forms.CharField(
        label="Senha",
        required=False,
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Confirmacao da senha",
        required=False,
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args, company, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        self.existing_person = None
        self.fields["job_position"].queryset = JobPosition.objects.filter(
            company=company,
            is_active=True,
        )

    def clean_nif(self):
        nif = self.cleaned_data["nif"]

        try:
            self.existing_person = User.objects.get(nif=nif)
        except User.DoesNotExist:
            return nif

        if not self.existing_person.is_individual:
            raise ValidationError("Este NIF ja pertence a outro tipo de conta.")

        return nif

    def clean(self):
        cleaned_data = super().clean()
        roles = cleaned_data.get("roles") or []
        password1 = cleaned_data.get("password1")
        password2 = cleaned_data.get("password2")

        if password1 != password2:
            self.add_error("password2", "As senhas nao conferem.")

        if CompanyMembership.Role.EMPLOYEE in roles and not cleaned_data.get("job_position"):
            self.add_error("job_position", "Selecione o cargo do funcionario.")

        if password1:
            person = self.existing_person or User(
                email=cleaned_data.get("email", ""),
                nif=cleaned_data.get("nif", ""),
                full_name=cleaned_data.get("full_name", ""),
                account_type=User.AccountType.INDIVIDUAL,
            )
            try:
                validate_password(password1, person)
            except ValidationError as error:
                self.add_error("password1", error)

        return cleaned_data

    def save(self):
        return add_or_update_company_person(
            company=self.company,
            data=self.cleaned_data,
            existing_person=self.existing_person,
        )


class UserCreationForm(forms.ModelForm):
    password1 = forms.CharField(label="Senha", widget=forms.PasswordInput, required=False)
    password2 = forms.CharField(
        label="Confirmacao da senha",
        widget=forms.PasswordInput,
        required=False,
    )

    class Meta:
        model = User
        fields = (
            "account_type",
            "company_name",
            "full_name",
            "nif",
            "email",
            "phone",
            "address",
            "postal_code",
            "city",
            "country",
            "is_active",
            "is_staff",
        )

    def clean(self):
        cleaned_data = super().clean()
        account_type = cleaned_data.get("account_type")
        password1 = cleaned_data.get("password1")
        password2 = cleaned_data.get("password2")

        if account_type in {User.AccountType.ADMIN, User.AccountType.COMPANY} and not password1:
            self.add_error("password1", "Administradores e empresas precisam de senha.")
        if password1 != password2:
            self.add_error("password2", "As senhas nao conferem.")

        return cleaned_data

    def save(self, commit=True):
        user = super().save(commit=False)
        password = self.cleaned_data.get("password1")

        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()

        if commit:
            user.save()
        return user


class UserChangeForm(forms.ModelForm):
    password = ReadOnlyPasswordHashField(label="Senha")

    class Meta:
        model = User
        fields = "__all__"
