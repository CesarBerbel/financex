from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

FINANCIAL_TRANSACTION_TYPE_CHOICES = (
    ("income", "Entrada"),
    ("expense", "Saida"),
)


class FinancialInstitution(models.Model):
    company = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="financial_institutions",
        verbose_name="empresa",
    )
    name = models.CharField("nome do banco", max_length=140)
    is_active = models.BooleanField("ativo", default=True)
    created_at = models.DateTimeField("criado em", auto_now_add=True)

    class Meta:
        verbose_name = "banco"
        verbose_name_plural = "bancos"
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "name"],
                name="unique_financial_institution_name_per_company",
            )
        ]

    def __str__(self):
        return self.name


class FinancialAccount(models.Model):
    class AccountType(models.TextChoices):
        BANK = "bank", "Banco"
        CASH = "cash", "Caixa"
        WALLET = "wallet", "Carteira"
        OTHER = "other", "Outra"

    company = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="company_financial_accounts",
        verbose_name="empresa",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="financial_accounts",
        verbose_name="titular",
    )
    bank = models.ForeignKey(
        FinancialInstitution,
        on_delete=models.PROTECT,
        related_name="accounts",
        verbose_name="banco",
    )
    name = models.CharField("nome da conta", max_length=140)
    account_type = models.CharField(
        "tipo de conta",
        max_length=20,
        choices=AccountType.choices,
        default=AccountType.BANK,
    )
    iban = models.CharField("IBAN", max_length=34, blank=True)
    currency = models.CharField("moeda", max_length=3, default="EUR", editable=False)
    balance = models.DecimalField("saldo", max_digits=12, decimal_places=2, default=0)
    is_active = models.BooleanField("ativa", default=True)
    created_at = models.DateTimeField("criada em", auto_now_add=True)

    class Meta:
        verbose_name = "conta financeira"
        verbose_name_plural = "contas financeiras"
        ordering = ["owner__company_name", "owner__full_name", "bank__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "owner", "bank"],
                name="unique_financial_account_bank_per_owner",
            )
        ]

    @property
    def display_name(self):
        return self.bank.name

    @property
    def display_label(self):
        return f"{self.display_name} - {self.owner.display_name} ({self.currency})"

    @property
    def display_owner_label(self):
        return f"{self.display_name} - {self.owner.display_name}"

    def __str__(self):
        return self.display_label


class FinancialCategory(models.Model):
    company = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="financial_categories",
        verbose_name="empresa",
    )
    movement_type = models.CharField(
        "tipo",
        max_length=20,
        choices=FINANCIAL_TRANSACTION_TYPE_CHOICES,
        default="expense",
    )
    name = models.CharField("nome", max_length=120)
    is_active = models.BooleanField("ativa", default=True)
    created_at = models.DateTimeField("criada em", auto_now_add=True)

    class Meta:
        verbose_name = "categoria financeira"
        verbose_name_plural = "categorias financeiras"
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "movement_type", "name"],
                name="unique_financial_category_name_per_company_type",
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.get_movement_type_display()})"


class FinancialSubcategory(models.Model):
    company = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="financial_subcategories",
        verbose_name="empresa",
    )
    category = models.ForeignKey(
        FinancialCategory,
        on_delete=models.CASCADE,
        related_name="subcategories",
        verbose_name="categoria",
    )
    name = models.CharField("nome", max_length=120)
    is_active = models.BooleanField("ativa", default=True)
    created_at = models.DateTimeField("criada em", auto_now_add=True)

    class Meta:
        verbose_name = "subcategoria financeira"
        verbose_name_plural = "subcategorias financeiras"
        ordering = ["category__name", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "category", "name"],
                name="unique_financial_subcategory_name_per_category",
            )
        ]

    @property
    def movement_type(self):
        return self.category.movement_type

    def __str__(self):
        return self.name


class MovementSeries(models.Model):
    class Kind(models.TextChoices):
        SINGLE = "single", "Unica"
        INSTALLMENT = "installment", "Parcelada"
        FIXED = "fixed", "Fixa"

    class MovementType(models.TextChoices):
        INCOME = "income", "Entrada"
        EXPENSE = "expense", "Saida"

    class Frequency(models.TextChoices):
        DAILY = "daily", "Diaria"
        WEEKLY = "weekly", "Semanal"
        BIWEEKLY = "biweekly", "Quinzenal"
        MONTHLY = "monthly", "Mensal"
        BIMONTHLY = "bimonthly", "Bimensal"
        QUARTERLY = "quarterly", "Trimestral"
        SEMIANNUAL = "semiannual", "Semestral"
        ANNUAL = "annual", "Anual"

    company = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="movement_series",
        verbose_name="empresa",
    )
    account = models.ForeignKey(
        FinancialAccount,
        on_delete=models.PROTECT,
        related_name="movement_series",
        verbose_name="conta",
    )
    category = models.ForeignKey(
        FinancialCategory,
        on_delete=models.PROTECT,
        related_name="movement_series",
        verbose_name="categoria",
        null=True,
        blank=True,
    )
    subcategory = models.ForeignKey(
        FinancialSubcategory,
        on_delete=models.PROTECT,
        related_name="movement_series",
        verbose_name="subcategoria",
        null=True,
        blank=True,
    )
    kind = models.CharField("tipo", max_length=20, choices=Kind.choices)
    movement_type = models.CharField(
        "transacao",
        max_length=20,
        choices=MovementType.choices,
    )
    description = models.CharField("descricao", max_length=180, blank=True)
    amount = models.DecimalField(
        "valor",
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(0.01)],
    )
    occurrences = models.PositiveIntegerField("ocorrencias", default=1)
    frequency = models.CharField(
        "frequencia",
        max_length=20,
        choices=Frequency.choices,
        default=Frequency.MONTHLY,
    )
    start_date = models.DateField("data inicial")
    end_date = models.DateField(
        "data final",
        null=True,
        blank=True,
        db_index=True,
    )
    currency = models.CharField("moeda", max_length=3, default="EUR", editable=False)
    created_at = models.DateTimeField("criada em", auto_now_add=True)

    class Meta:
        verbose_name = "serie de transacoes"
        verbose_name_plural = "series de transacoes"
        ordering = ["-start_date", "-id"]

    def __str__(self):
        return self.description


class MovementSeriesSkip(models.Model):
    series = models.ForeignKey(
        MovementSeries,
        on_delete=models.CASCADE,
        related_name="skipped_months",
        verbose_name="serie",
    )
    skipped_month = models.DateField("mes ignorado")
    created_at = models.DateTimeField("criado em", auto_now_add=True)

    class Meta:
        verbose_name = "mes ignorado da serie"
        verbose_name_plural = "meses ignorados da serie"
        ordering = ["skipped_month"]
        constraints = [
            models.UniqueConstraint(
                fields=["series", "skipped_month"],
                name="unique_movement_series_skipped_month",
            )
        ]

    def __str__(self):
        return f"{self.series} - {self.skipped_month:%m/%Y}"


class FinancialTransfer(models.Model):
    company = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="financial_transfers",
        verbose_name="empresa",
    )
    from_account = models.ForeignKey(
        FinancialAccount,
        on_delete=models.PROTECT,
        related_name="outgoing_transfers",
        verbose_name="conta de origem",
    )
    to_account = models.ForeignKey(
        FinancialAccount,
        on_delete=models.PROTECT,
        related_name="incoming_transfers",
        verbose_name="conta de destino",
    )
    amount = models.DecimalField(
        "valor",
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(0.01)],
    )
    description = models.CharField("descricao", max_length=180, blank=True)
    transfer_date = models.DateField("data")
    currency = models.CharField("moeda", max_length=3, default="EUR", editable=False)
    created_at = models.DateTimeField("criada em", auto_now_add=True)

    class Meta:
        verbose_name = "transferencia"
        verbose_name_plural = "transferencias"
        ordering = ["-transfer_date", "-id"]

    def __str__(self):
        return f"{self.from_account} -> {self.to_account}"


class FinancialCreditCard(models.Model):
    class Brand(models.TextChoices):
        VISA = "visa", "Visa"
        MASTERCARD = "mastercard", "Mastercard"
        AMERICAN_EXPRESS = "amex", "American Express"
        OTHER = "other", "Outra"

    company = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="credit_cards",
        verbose_name="empresa",
    )
    account = models.ForeignKey(
        FinancialAccount,
        on_delete=models.PROTECT,
        related_name="credit_cards",
        verbose_name="conta de pagamento",
    )
    name = models.CharField("nome", max_length=120)
    brand = models.CharField(
        "bandeira",
        max_length=20,
        choices=Brand.choices,
        default=Brand.OTHER,
    )
    last_four_digits = models.CharField("ultimos 4 digitos", max_length=4, blank=True)
    credit_limit = models.DecimalField(
        "limite",
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(0)],
        default=0,
    )
    closing_day = models.PositiveSmallIntegerField(
        "dia de fecho",
        validators=[MinValueValidator(1), MaxValueValidator(28)],
    )
    due_day = models.PositiveSmallIntegerField(
        "dia de vencimento",
        validators=[MinValueValidator(1), MaxValueValidator(28)],
    )
    currency = models.CharField("moeda", max_length=3, default="EUR", editable=False)
    is_active = models.BooleanField("ativo", default=True)
    created_at = models.DateTimeField("criado em", auto_now_add=True)

    class Meta:
        verbose_name = "cartao de credito"
        verbose_name_plural = "cartoes de credito"
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "account", "name"],
                name="unique_credit_card_name_per_account",
            )
        ]

    @property
    def display_label(self):
        suffix = f" final {self.last_four_digits}" if self.last_four_digits else ""
        return f"{self.name}{suffix} - {self.account.display_owner_label}"

    def __str__(self):
        return self.display_label


class CreditCardInvoice(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pendente"
        COMPLETED = "completed", "Efetivada"
        OVERDUE = "overdue", "Atrasada"

    company = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="credit_card_invoices",
        verbose_name="empresa",
    )
    card = models.ForeignKey(
        FinancialCreditCard,
        on_delete=models.CASCADE,
        related_name="invoices",
        verbose_name="cartao",
    )
    reference_month = models.DateField("mes de referencia", db_index=True)
    due_date = models.DateField("data de vencimento")
    total_amount = models.DecimalField(
        "valor total",
        max_digits=12,
        decimal_places=2,
        default=0,
    )
    status = models.CharField(
        "status",
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    movement = models.OneToOneField(
        "FinancialMovement",
        on_delete=models.SET_NULL,
        related_name="credit_card_invoice",
        verbose_name="transacao da fatura",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField("criada em", auto_now_add=True)

    class Meta:
        verbose_name = "fatura de cartao"
        verbose_name_plural = "faturas de cartao"
        ordering = ["-reference_month", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["card", "reference_month"],
                name="unique_credit_card_invoice_per_month",
            )
        ]

    @property
    def display_label(self):
        return f"{self.card.name} - {self.reference_month:%m/%Y}"

    def __str__(self):
        return self.display_label


class CreditCardPurchase(models.Model):
    company = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="credit_card_purchases",
        verbose_name="empresa",
    )
    card = models.ForeignKey(
        FinancialCreditCard,
        on_delete=models.CASCADE,
        related_name="purchases",
        verbose_name="cartao",
    )
    invoice = models.ForeignKey(
        CreditCardInvoice,
        on_delete=models.CASCADE,
        related_name="purchases",
        verbose_name="fatura",
    )
    category = models.ForeignKey(
        FinancialCategory,
        on_delete=models.PROTECT,
        related_name="credit_card_purchases",
        verbose_name="categoria",
        null=True,
        blank=True,
    )
    subcategory = models.ForeignKey(
        FinancialSubcategory,
        on_delete=models.PROTECT,
        related_name="credit_card_purchases",
        verbose_name="subcategoria",
        null=True,
        blank=True,
    )
    description = models.CharField("descricao", max_length=180, blank=True)
    amount = models.DecimalField(
        "valor",
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(0.01)],
    )
    purchase_date = models.DateField("data da compra", db_index=True)
    installment_number = models.PositiveIntegerField("parcela", default=1)
    installment_total = models.PositiveIntegerField("total de parcelas", default=1)
    import_reference = models.CharField(
        "referencia de importacao",
        max_length=80,
        blank=True,
        default="",
        db_index=True,
    )
    currency = models.CharField("moeda", max_length=3, default="EUR", editable=False)
    created_at = models.DateTimeField("criado em", auto_now_add=True)

    class Meta:
        verbose_name = "gasto de cartao"
        verbose_name_plural = "gastos de cartao"
        ordering = ["-purchase_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "card", "import_reference"],
                condition=~Q(import_reference=""),
                name="unique_credit_card_purchase_import_reference",
            )
        ]

    @property
    def installment_label(self):
        if self.installment_total > 1:
            return f"{self.installment_number}/{self.installment_total}"
        return "Unica"

    @property
    def is_outflow(self):
        return True

    @property
    def signed_amount(self):
        return -self.amount

    def __str__(self):
        return self.description or f"Gasto {self.card.name}"


class FinancialMovement(models.Model):
    class MovementType(models.TextChoices):
        INCOME = "income", "Entrada"
        EXPENSE = "expense", "Saida"
        TRANSFER_IN = "transfer_in", "Transferencia recebida"
        TRANSFER_OUT = "transfer_out", "Transferencia enviada"

    class Status(models.TextChoices):
        PENDING = "pending", "Pendente"
        COMPLETED = "completed", "Efetivada"
        OVERDUE = "overdue", "Atrasada"

    company = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="financial_movements",
        verbose_name="empresa",
    )
    account = models.ForeignKey(
        FinancialAccount,
        on_delete=models.PROTECT,
        related_name="movements",
        verbose_name="conta",
    )
    category = models.ForeignKey(
        FinancialCategory,
        on_delete=models.PROTECT,
        related_name="movements",
        verbose_name="categoria",
        null=True,
        blank=True,
    )
    subcategory = models.ForeignKey(
        FinancialSubcategory,
        on_delete=models.PROTECT,
        related_name="movements",
        verbose_name="subcategoria",
        null=True,
        blank=True,
    )
    series = models.ForeignKey(
        MovementSeries,
        on_delete=models.CASCADE,
        related_name="movements",
        verbose_name="serie",
        null=True,
        blank=True,
    )
    transfer = models.ForeignKey(
        FinancialTransfer,
        on_delete=models.CASCADE,
        related_name="movements",
        verbose_name="transferencia",
        null=True,
        blank=True,
    )
    movement_type = models.CharField(
        "tipo",
        max_length=20,
        choices=MovementType.choices,
    )
    description = models.CharField("descricao", max_length=180, blank=True)
    amount = models.DecimalField(
        "valor",
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(0.01)],
    )
    movement_date = models.DateField("data de vencimento")
    effective_date = models.DateField(
        "data de efetivacao",
        null=True,
        blank=True,
        db_index=True,
    )
    status = models.CharField(
        "status",
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    installment_number = models.PositiveIntegerField("parcela", default=1)
    installment_total = models.PositiveIntegerField("total de parcelas", default=1)
    currency = models.CharField("moeda", max_length=3, default="EUR", editable=False)
    source = models.CharField("origem", max_length=40, default="manual")
    import_reference = models.CharField(
        "referencia de importacao",
        max_length=80,
        blank=True,
        db_index=True,
    )
    created_at = models.DateTimeField("criado em", auto_now_add=True)

    class Meta:
        verbose_name = "transacao financeira"
        verbose_name_plural = "transacoes financeiras"
        ordering = ["-movement_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "account", "import_reference"],
                condition=~Q(import_reference=""),
                name="unique_financial_movement_import_reference",
            )
        ]

    def __str__(self):
        return self.description

    @property
    def display_date(self):
        return self.effective_date or self.movement_date

    @property
    def source_display(self):
        if self.source == "credit_card":
            return "Cartao de credito"
        if self.import_reference or self.source != "manual":
            return "Importacao"
        return "Manual"

    @property
    def display_description(self):
        credit_card_invoice = getattr(self, "credit_card_invoice", None)
        if credit_card_invoice is not None:
            return f"Fatura {credit_card_invoice.card.name} - {credit_card_invoice.reference_month:%m/%Y}"
        if self.transfer_id:
            return (
                "Transferencia: saida de "
                f"{self.transfer.from_account.display_owner_label} para "
                f"{self.transfer.to_account.display_owner_label}"
            )
        return self.description

    @property
    def installment_label(self):
        if self.series_id and self.series.kind == MovementSeries.Kind.FIXED:
            return "Fixa"
        if self.installment_total > 1:
            return f"{self.installment_number}/{self.installment_total}"
        return "Unica"

    @property
    def is_outflow(self):
        return self.movement_type in {
            self.MovementType.EXPENSE,
            self.MovementType.TRANSFER_OUT,
        }

    @property
    def signed_amount(self):
        return -self.amount if self.is_outflow else self.amount
