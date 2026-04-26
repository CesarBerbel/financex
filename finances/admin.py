from django.contrib import admin

from .models import (
    CreditCardInvoice,
    CreditCardPurchase,
    FinancialAccount,
    FinancialCategory,
    FinancialCreditCard,
    FinancialInstitution,
    FinancialMovement,
    FinancialSubcategory,
    FinancialTransfer,
    MovementSeries,
    MovementSeriesSkip,
)


@admin.register(FinancialInstitution)
class FinancialInstitutionAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "company__company_name")


@admin.register(FinancialAccount)
class FinancialAccountAdmin(admin.ModelAdmin):
    list_display = ("bank", "company", "owner", "account_type", "balance", "currency", "is_active")
    list_filter = ("account_type", "currency", "is_active")
    search_fields = ("bank__name", "company__company_name", "owner__full_name", "owner__nif")


@admin.register(FinancialCreditCard)
class FinancialCreditCardAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "company",
        "account",
        "brand",
        "credit_limit",
        "closing_day",
        "due_day",
        "is_active",
    )
    list_filter = ("brand", "is_active")
    search_fields = ("name", "company__company_name", "account__bank__name")


@admin.register(CreditCardInvoice)
class CreditCardInvoiceAdmin(admin.ModelAdmin):
    list_display = ("card", "reference_month", "due_date", "total_amount", "status")
    list_filter = ("status",)
    search_fields = ("card__name", "company__company_name")


@admin.register(CreditCardPurchase)
class CreditCardPurchaseAdmin(admin.ModelAdmin):
    list_display = (
        "description",
        "card",
        "invoice",
        "amount",
        "purchase_date",
        "installment_number",
        "installment_total",
        "import_reference",
    )
    list_filter = ("card", "purchase_date")
    search_fields = ("description", "import_reference", "card__name", "company__company_name")


@admin.register(FinancialCategory)
class FinancialCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "movement_type", "company", "is_active")
    list_filter = ("movement_type", "is_active")
    search_fields = ("name", "company__company_name")


@admin.register(FinancialSubcategory)
class FinancialSubcategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "company", "is_active")
    list_filter = ("category__movement_type", "is_active")
    search_fields = ("name", "category__name", "company__company_name")


@admin.register(MovementSeries)
class MovementSeriesAdmin(admin.ModelAdmin):
    list_display = (
        "description",
        "company",
        "account",
        "kind",
        "movement_type",
        "category",
        "subcategory",
        "amount",
        "occurrences",
        "frequency",
        "end_date",
    )
    list_filter = ("kind", "movement_type", "frequency")
    search_fields = ("description", "company__company_name", "account__name")


@admin.register(MovementSeriesSkip)
class MovementSeriesSkipAdmin(admin.ModelAdmin):
    list_display = ("series", "skipped_month")
    search_fields = ("series__description",)


@admin.register(FinancialMovement)
class FinancialMovementAdmin(admin.ModelAdmin):
    list_display = (
        "description",
        "company",
        "account",
        "movement_type",
        "status",
        "category",
        "subcategory",
        "amount",
        "movement_date",
        "effective_date",
        "source",
    )
    list_filter = ("movement_type", "status", "currency", "source")
    search_fields = ("description", "company__company_name", "account__name")


@admin.register(FinancialTransfer)
class FinancialTransferAdmin(admin.ModelAdmin):
    list_display = ("company", "from_account", "to_account", "amount", "transfer_date")
    search_fields = ("company__company_name", "from_account__name", "to_account__name")
