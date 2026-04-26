from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from accounts.models import User

from .models import (
    FinancialCreditCard,
    FinancialAccount,
    FinancialCategory,
    FinancialInstitution,
    FinancialMovement,
    FinancialSubcategory,
    MovementSeries,
)
from .services import (
    get_available_account_owners,
    get_company_accounts,
    get_company_financial_categories,
    get_company_financial_institutions,
    get_company_financial_subcategories,
)

SCOPE_THIS = "this"
SCOPE_ALL = "all"
SCOPE_FOLLOWING = "following"

MOVEMENT_SCOPE_CHOICES = (
    (SCOPE_THIS, "Somente esta parcela"),
    (SCOPE_ALL, "Todas"),
    (SCOPE_FOLLOWING, "Esta e seguintes"),
)


class MetadataSelect(forms.Select):
    option_attrs = {}

    def create_option(
        self,
        name,
        value,
        label,
        selected,
        index,
        subindex=None,
        attrs=None,
    ):
        option = super().create_option(
            name,
            value,
            label,
            selected,
            index,
            subindex=subindex,
            attrs=attrs,
        )
        if value:
            option["attrs"].update(self.option_attrs.get(str(value), {}))
        return option


def set_category_option_attrs(field):
    field.widget.option_attrs = {
        str(category.id): {"data-movement-type": category.movement_type}
        for category in field.queryset
    }


def set_subcategory_option_attrs(field):
    field.widget.option_attrs = {
        str(subcategory.id): {
            "data-category-id": str(subcategory.category_id),
            "data-movement-type": subcategory.category.movement_type,
        }
        for subcategory in field.queryset
    }


class FinancialInstitutionForm(forms.Form):
    name = forms.CharField(label="Nome do banco", max_length=140)

    def __init__(self, *args, company, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if FinancialInstitution.objects.filter(company=self.company, name__iexact=name).exists():
            raise ValidationError("Ja existe um banco com este nome.")
        return name


class FinancialCategoryForm(forms.Form):
    movement_type = forms.ChoiceField(
        label="Tipo",
        choices=MovementSeries.MovementType.choices,
    )
    name = forms.CharField(label="Nome da categoria", max_length=120)

    def __init__(self, *args, company, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        movement_type = self.cleaned_data.get("movement_type")
        if movement_type and FinancialCategory.objects.filter(
            company=self.company,
            movement_type=movement_type,
            name__iexact=name,
        ).exists():
            raise ValidationError("Ja existe uma categoria com este nome.")
        return name


class FinancialSubcategoryForm(forms.Form):
    category = forms.ModelChoiceField(
        label="Categoria",
        queryset=FinancialCategory.objects.none(),
        empty_label="Selecione a categoria",
    )
    name = forms.CharField(label="Nome da subcategoria", max_length=120)

    def __init__(self, *args, company, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        self.fields["category"].queryset = get_company_financial_categories(company)

    def clean_category(self):
        category = self.cleaned_data["category"]
        if category.company_id != self.company.id:
            raise ValidationError("A categoria selecionada nao pertence a esta empresa.")
        return category

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        category = self.cleaned_data.get("category")
        if category and FinancialSubcategory.objects.filter(
            company=self.company,
            category=category,
            name__iexact=name,
        ).exists():
            raise ValidationError("Ja existe uma subcategoria com este nome nesta categoria.")
        return name


class FinancialAccountForm(forms.Form):
    owner = forms.ModelChoiceField(
        label="Titular",
        queryset=User.objects.none(),
        empty_label="Selecione o titular",
    )
    bank = forms.ModelChoiceField(
        label="Banco",
        queryset=FinancialInstitution.objects.none(),
        empty_label="Selecione o banco",
    )
    account_type = forms.ChoiceField(
        label="Tipo de conta",
        choices=FinancialAccount.AccountType.choices,
    )
    iban = forms.CharField(label="IBAN", max_length=34, required=False)
    initial_balance = forms.DecimalField(
        label="Saldo inicial",
        max_digits=12,
        decimal_places=2,
        initial=0,
    )

    def __init__(self, *args, company, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        self.fields["owner"].queryset = get_available_account_owners(company)
        self.fields["bank"].queryset = get_company_financial_institutions(company)

    def clean(self):
        cleaned_data = super().clean()
        owner = cleaned_data.get("owner")
        bank = cleaned_data.get("bank")

        if bank and bank.company_id != self.company.id:
            self.add_error("bank", "O banco selecionado nao pertence a esta empresa.")
        if owner and bank and FinancialAccount.objects.filter(
            company=self.company,
            owner=owner,
            bank=bank,
        ).exists():
            self.add_error("bank", "Este titular ja tem uma conta para este banco.")

        return cleaned_data


class FinancialCreditCardForm(forms.Form):
    account = forms.ModelChoiceField(
        label="Conta de pagamento",
        queryset=FinancialAccount.objects.none(),
        empty_label="Selecione a conta",
    )
    name = forms.CharField(label="Nome do cartao", max_length=120)
    brand = forms.ChoiceField(label="Bandeira", choices=FinancialCreditCard.Brand.choices)
    last_four_digits = forms.CharField(
        label="Ultimos 4 digitos",
        max_length=4,
        required=False,
    )
    credit_limit = forms.DecimalField(
        label="Limite",
        max_digits=12,
        decimal_places=2,
        min_value=0,
        initial=0,
    )
    closing_day = forms.IntegerField(
        label="Dia de fecho",
        min_value=1,
        max_value=28,
    )
    due_day = forms.IntegerField(
        label="Dia de vencimento",
        min_value=1,
        max_value=28,
    )

    def __init__(self, *args, company, fixed_account=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        self.fixed_account = fixed_account
        self.fields["account"].queryset = get_company_accounts(company)
        if fixed_account is not None:
            self.fields["account"].required = False
            self.fields["account"].initial = fixed_account
            self.fields["account"].widget = forms.HiddenInput()

    def clean_account(self):
        if self.fixed_account is not None:
            return self.fixed_account
        account = self.cleaned_data["account"]
        if account.company_id != self.company.id:
            raise ValidationError("A conta selecionada nao pertence a esta empresa.")
        return account

    def clean_last_four_digits(self):
        value = self.cleaned_data.get("last_four_digits", "").strip()
        if value and (not value.isdigit() or len(value) != 4):
            raise ValidationError("Informe exatamente 4 digitos.")
        return value

    def clean(self):
        cleaned_data = super().clean()
        account = cleaned_data.get("account")
        name = cleaned_data.get("name")
        if account and name and FinancialCreditCard.objects.filter(
            company=self.company,
            account=account,
            name__iexact=name.strip(),
        ).exists():
            self.add_error("name", "Ja existe um cartao com este nome nesta conta.")
        return cleaned_data


class CreditCardPurchaseForm(forms.Form):
    card = forms.ModelChoiceField(
        label="Cartao",
        queryset=FinancialCreditCard.objects.none(),
        empty_label="Selecione o cartao",
    )
    category = forms.ModelChoiceField(
        label="Categoria",
        queryset=FinancialCategory.objects.none(),
        empty_label="Sem categoria",
        required=False,
        widget=MetadataSelect,
    )
    subcategory = forms.ModelChoiceField(
        label="Subcategoria",
        queryset=FinancialSubcategory.objects.none(),
        empty_label="Sem subcategoria",
        required=False,
        widget=MetadataSelect,
    )
    description = forms.CharField(label="Descricao", max_length=180, required=False)
    amount = forms.DecimalField(
        label="Valor",
        max_digits=12,
        decimal_places=2,
        min_value=0.01,
    )
    purchase_date = forms.DateField(
        label="Data da compra",
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    installments = forms.IntegerField(
        label="Numero de parcelas",
        min_value=1,
        initial=1,
    )

    def __init__(self, *args, company, fixed_card=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        self.fixed_card = fixed_card
        self.fields["card"].queryset = FinancialCreditCard.objects.select_related(
            "account",
            "account__bank",
            "account__owner",
        ).filter(company=company, is_active=True)
        self.fields["category"].queryset = get_company_financial_categories(
            company,
            movement_type=MovementSeries.MovementType.EXPENSE,
        )
        self.fields["subcategory"].queryset = get_company_financial_subcategories(
            company,
            movement_type=MovementSeries.MovementType.EXPENSE,
        )
        set_category_option_attrs(self.fields["category"])
        set_subcategory_option_attrs(self.fields["subcategory"])
        if fixed_card is not None:
            self.fields["card"].required = False
            self.fields["card"].initial = fixed_card
            self.fields["card"].widget = forms.HiddenInput()

    def clean_card(self):
        if self.fixed_card is not None:
            return self.fixed_card
        card = self.cleaned_data["card"]
        if card.company_id != self.company.id:
            raise ValidationError("O cartao selecionado nao pertence a esta empresa.")
        return card

    def clean(self):
        cleaned_data = super().clean()
        category = cleaned_data.get("category")
        if category and category.company_id != self.company.id:
            self.add_error("category", "A categoria selecionada nao pertence a esta empresa.")
        if category and category.movement_type != MovementSeries.MovementType.EXPENSE:
            self.add_error("category", "Gastos de cartao precisam usar categoria de saida.")

        subcategory = cleaned_data.get("subcategory")
        if subcategory and subcategory.company_id != self.company.id:
            self.add_error(
                "subcategory",
                "A subcategoria selecionada nao pertence a esta empresa.",
            )
        if subcategory and subcategory.category.movement_type != MovementSeries.MovementType.EXPENSE:
            self.add_error("subcategory", "Gastos de cartao precisam usar subcategoria de saida.")
        if subcategory and category and subcategory.category_id != category.id:
            self.add_error(
                "subcategory",
                "A subcategoria selecionada nao pertence a categoria informada.",
            )
        if subcategory and not category:
            cleaned_data["category"] = subcategory.category
        return cleaned_data


class MovementForm(forms.Form):
    account = forms.ModelChoiceField(
        label="Conta",
        queryset=FinancialAccount.objects.none(),
        empty_label="Selecione a conta",
    )
    kind = forms.ChoiceField(label="Tipo", choices=MovementSeries.Kind.choices)
    movement_type = forms.ChoiceField(label="Transacao", choices=MovementSeries.MovementType.choices)
    category = forms.ModelChoiceField(
        label="Categoria",
        queryset=FinancialCategory.objects.none(),
        empty_label="Sem categoria",
        required=False,
        widget=MetadataSelect,
    )
    subcategory = forms.ModelChoiceField(
        label="Subcategoria",
        queryset=FinancialSubcategory.objects.none(),
        empty_label="Sem subcategoria",
        required=False,
        widget=MetadataSelect,
    )
    description = forms.CharField(label="Descricao", max_length=180, required=False)
    amount = forms.DecimalField(
        label="Valor",
        max_digits=12,
        decimal_places=2,
        min_value=0.01,
    )
    start_date = forms.DateField(
        label="Data de vencimento",
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    effective_date = forms.DateField(
        label="Data de efetivacao",
        required=False,
        widget=forms.HiddenInput(),
    )
    installments = forms.IntegerField(
        label="Numero de parcelas",
        min_value=2,
        initial=2,
        required=False,
    )
    frequency = forms.ChoiceField(
        label="Frequencia",
        choices=MovementSeries.Frequency.choices,
        initial=MovementSeries.Frequency.MONTHLY,
        required=False,
    )

    def __init__(self, *args, company, fixed_account=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        self.fixed_account = fixed_account
        self.fields["account"].queryset = get_company_accounts(company)
        self.fields["category"].queryset = get_company_financial_categories(company)
        self.fields["subcategory"].queryset = get_company_financial_subcategories(company)
        set_category_option_attrs(self.fields["category"])
        set_subcategory_option_attrs(self.fields["subcategory"])
        if fixed_account is not None:
            self.fields["account"].required = False
            self.fields["account"].initial = fixed_account
            self.fields["account"].widget = forms.HiddenInput()

    def clean_account(self):
        if self.fixed_account is not None:
            return self.fixed_account

        account = self.cleaned_data["account"]
        if account.company_id != self.company.id:
            raise ValidationError("A conta selecionada nao pertence a esta empresa.")
        return account

    def clean(self):
        cleaned_data = super().clean()
        kind = cleaned_data.get("kind")

        if kind == MovementSeries.Kind.INSTALLMENT and not cleaned_data.get("installments"):
            self.add_error("installments", "Informe o numero de parcelas.")
        if kind in {MovementSeries.Kind.INSTALLMENT, MovementSeries.Kind.FIXED}:
            cleaned_data["frequency"] = (
                cleaned_data.get("frequency") or MovementSeries.Frequency.MONTHLY
            )
        else:
            cleaned_data["frequency"] = MovementSeries.Frequency.MONTHLY

        category = cleaned_data.get("category")
        if category and category.company_id != self.company.id:
            self.add_error("category", "A categoria selecionada nao pertence a esta empresa.")
        movement_type = cleaned_data.get("movement_type")
        if category and movement_type and category.movement_type != movement_type:
            self.add_error(
                "category",
                "A categoria selecionada nao pertence ao tipo desta transacao.",
            )
        subcategory = cleaned_data.get("subcategory")
        if subcategory and subcategory.company_id != self.company.id:
            self.add_error(
                "subcategory",
                "A subcategoria selecionada nao pertence a esta empresa.",
            )
        if subcategory and category and subcategory.category_id != category.id:
            self.add_error(
                "subcategory",
                "A subcategoria selecionada nao pertence a categoria informada.",
            )
        if subcategory and movement_type and subcategory.category.movement_type != movement_type:
            self.add_error(
                "subcategory",
                "A subcategoria selecionada nao pertence ao tipo desta transacao.",
            )
        if subcategory and not category:
            cleaned_data["category"] = subcategory.category
        return cleaned_data


class TransferForm(forms.Form):
    from_account = forms.ModelChoiceField(
        label="Conta de origem",
        queryset=FinancialAccount.objects.none(),
        empty_label="Selecione a origem",
    )
    to_account = forms.ModelChoiceField(
        label="Conta de destino",
        queryset=FinancialAccount.objects.none(),
        empty_label="Selecione o destino",
    )
    amount = forms.DecimalField(
        label="Valor",
        max_digits=12,
        decimal_places=2,
        min_value=0.01,
    )
    description = forms.CharField(label="Descricao", max_length=180, required=False)
    transfer_date = forms.DateField(
        label="Data de vencimento",
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )

    def __init__(self, *args, company, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        accounts = get_company_accounts(company)
        self.fields["from_account"].queryset = accounts
        self.fields["to_account"].queryset = accounts

    def clean(self):
        cleaned_data = super().clean()
        from_account = cleaned_data.get("from_account")
        to_account = cleaned_data.get("to_account")

        if from_account and from_account.company_id != self.company.id:
            self.add_error("from_account", "A conta de origem nao pertence a esta empresa.")
        if to_account and to_account.company_id != self.company.id:
            self.add_error("to_account", "A conta de destino nao pertence a esta empresa.")
        if from_account and to_account and from_account.id == to_account.id:
            self.add_error("to_account", "Selecione contas diferentes.")

        return cleaned_data


class SantanderStatementImportForm(forms.Form):
    statement_file = forms.FileField(label="Extrato consolidado")
    auto_classify = forms.BooleanField(
        label="Classificar categoria automaticamente pela descricao",
        required=False,
        initial=True,
    )
    update_account_balance_from_statement = forms.BooleanField(
        label="Atualizar saldo pelo saldo do extrato",
        required=False,
    )


class SantanderCreditCardPDFImportForm(forms.Form):
    statement_file = forms.FileField(label="PDF de movimentos do cartao")
    auto_classify = forms.BooleanField(
        label="Classificar categoria automaticamente pela descricao",
        required=False,
        initial=True,
    )


class MovementEditForm(forms.Form):
    account = forms.ModelChoiceField(
        label="Conta",
        queryset=FinancialAccount.objects.none(),
        empty_label="Selecione a conta",
    )
    movement_type = forms.ChoiceField(label="Transacao", choices=MovementSeries.MovementType.choices)
    category = forms.ModelChoiceField(
        label="Categoria",
        queryset=FinancialCategory.objects.none(),
        empty_label="Sem categoria",
        required=False,
        widget=MetadataSelect,
    )
    subcategory = forms.ModelChoiceField(
        label="Subcategoria",
        queryset=FinancialSubcategory.objects.none(),
        empty_label="Sem subcategoria",
        required=False,
        widget=MetadataSelect,
    )
    description = forms.CharField(label="Descricao", max_length=180, required=False)
    amount = forms.DecimalField(
        label="Valor",
        max_digits=12,
        decimal_places=2,
        min_value=0.01,
    )
    movement_date = forms.DateField(
        label="Data de vencimento",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    effective_date = forms.DateField(
        label="Data de efetivacao",
        required=False,
        widget=forms.HiddenInput(),
    )
    frequency = forms.ChoiceField(
        label="Frequencia",
        choices=MovementSeries.Frequency.choices,
        initial=MovementSeries.Frequency.MONTHLY,
        required=False,
    )
    scope = forms.ChoiceField(
        label="Aplicar alteracao",
        choices=MOVEMENT_SCOPE_CHOICES,
        initial=SCOPE_THIS,
        required=False,
        widget=forms.RadioSelect,
    )

    def __init__(self, *args, company, movement=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        self.movement = movement
        self.category_only = (
            movement is not None
            and movement.status == FinancialMovement.Status.COMPLETED
        )
        self.fields["account"].queryset = get_company_accounts(company)
        if self.category_only:
            self.fields["category"].queryset = get_company_financial_categories(
                company,
                movement_type=movement.movement_type,
            )
            self.fields["subcategory"].queryset = get_company_financial_subcategories(
                company,
                movement_type=movement.movement_type,
            )
        else:
            self.fields["category"].queryset = get_company_financial_categories(company)
            self.fields["subcategory"].queryset = get_company_financial_subcategories(company)
        set_category_option_attrs(self.fields["category"])
        set_subcategory_option_attrs(self.fields["subcategory"])
        if not self.has_series_scope():
            self.fields["scope"].widget = forms.HiddenInput()
            self.fields["scope"].initial = SCOPE_THIS
            self.fields["frequency"].widget = forms.HiddenInput()
            self.fields["frequency"].initial = MovementSeries.Frequency.MONTHLY

        if movement is not None and not self.is_bound:
            self.initial.update(
                {
                    "account": movement.account,
                    "movement_type": movement.movement_type,
                    "category": movement.category,
                    "subcategory": movement.subcategory,
                    "description": movement.description,
                    "amount": movement.amount,
                    "movement_date": movement.movement_date,
                    "effective_date": movement.effective_date,
                    "frequency": (
                        movement.series.frequency
                        if movement.series_id
                        else MovementSeries.Frequency.MONTHLY
                    ),
                    "scope": SCOPE_THIS,
                }
            )
        if self.category_only:
            for field_name in (
                "account",
                "movement_type",
                "description",
                "amount",
                "movement_date",
                "effective_date",
                "frequency",
                "scope",
            ):
                self.fields[field_name].required = False
                self.fields[field_name].widget = forms.HiddenInput()

    def has_series_scope(self):
        return (
            self.movement is not None
            and self.movement.series_id is not None
            and not self.category_only
            and self.movement.series.kind
            in {MovementSeries.Kind.INSTALLMENT, MovementSeries.Kind.FIXED}
        )

    def clean_account(self):
        if self.category_only:
            return self.movement.account
        account = self.cleaned_data["account"]
        if account.company_id != self.company.id:
            raise ValidationError("A conta selecionada nao pertence a esta empresa.")
        return account

    def clean(self):
        cleaned_data = super().clean()

        if self.movement and self.movement.transfer_id:
            raise ValidationError("Transferencias pendentes devem ser recriadas para alterar valores.")
        if not self.has_series_scope():
            cleaned_data["scope"] = SCOPE_THIS
            cleaned_data["frequency"] = (
                self.movement.series.frequency
                if self.movement and self.movement.series_id
                else MovementSeries.Frequency.MONTHLY
            )
        elif not cleaned_data.get("scope"):
            self.add_error("scope", "Informe como aplicar a alteracao.")
        elif not cleaned_data.get("frequency"):
            cleaned_data["frequency"] = self.movement.series.frequency

        category = cleaned_data.get("category")
        movement_type = cleaned_data.get("movement_type")
        if self.category_only and self.movement:
            movement_type = self.movement.movement_type
        if category and category.company_id != self.company.id:
            self.add_error("category", "A categoria selecionada nao pertence a esta empresa.")
        if category and movement_type and category.movement_type != movement_type:
            self.add_error(
                "category",
                "A categoria selecionada nao pertence ao tipo desta transacao.",
            )
        subcategory = cleaned_data.get("subcategory")
        if subcategory and subcategory.company_id != self.company.id:
            self.add_error(
                "subcategory",
                "A subcategoria selecionada nao pertence a esta empresa.",
            )
        if subcategory and category and subcategory.category_id != category.id:
            self.add_error(
                "subcategory",
                "A subcategoria selecionada nao pertence a categoria informada.",
            )
        if subcategory and movement_type and subcategory.category.movement_type != movement_type:
            self.add_error(
                "subcategory",
                "A subcategoria selecionada nao pertence ao tipo desta transacao.",
            )
        if subcategory and not category:
            cleaned_data["category"] = subcategory.category

        return cleaned_data


class MovementDeleteForm(forms.Form):
    scope = forms.ChoiceField(
        label="Apagar",
        choices=MOVEMENT_SCOPE_CHOICES,
        initial=SCOPE_THIS,
        required=False,
        widget=forms.RadioSelect,
    )

    def __init__(self, *args, company, movement=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        self.movement = movement
        if not self.has_series_scope():
            self.fields["scope"].widget = forms.HiddenInput()
            self.fields["scope"].initial = SCOPE_THIS

    def has_series_scope(self):
        return (
            self.movement is not None
            and self.movement.series_id is not None
            and self.movement.series.kind
            in {MovementSeries.Kind.INSTALLMENT, MovementSeries.Kind.FIXED}
        )

    def clean(self):
        cleaned_data = super().clean()
        if self.movement and self.movement.status == FinancialMovement.Status.COMPLETED:
            raise ValidationError("Transacoes efetivadas nao podem ser apagadas.")
        if self.movement and self.movement.transfer_id:
            raise ValidationError("Transferencias pendentes devem ser recriadas para alterar valores.")
        if not self.has_series_scope():
            cleaned_data["scope"] = SCOPE_THIS
        elif not cleaned_data.get("scope"):
            self.add_error("scope", "Informe como apagar a transacao.")
        return cleaned_data
