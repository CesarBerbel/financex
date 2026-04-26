import csv
import hashlib
import html
import io
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib
from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import DateField, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from accounts.models import CompanyMembership, User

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


CENT = Decimal("0.01")
SANTANDER_PT_SOURCE = "santander_pt_consolidated"
CREDIT_CARD_SOURCE = "credit_card"
SANTANDER_FIXED_AMOUNT_RE = re.compile(r"[+-]\d{18}")
PDF_STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
SANTANDER_CARD_DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")
SANTANDER_CARD_AMOUNT_RE = re.compile(r"\d+[.,]\d{2}")
SCOPE_THIS = "this"
SCOPE_ALL = "all"
SCOPE_FOLLOWING = "following"
MONTH_NAMES_PT = (
    "Janeiro",
    "Fevereiro",
    "Marco",
    "Abril",
    "Maio",
    "Junho",
    "Julho",
    "Agosto",
    "Setembro",
    "Outubro",
    "Novembro",
    "Dezembro",
)


@dataclass(frozen=True)
class SantanderStatementRow:
    movement_date: object
    description: str
    signed_amount: Decimal
    balance: Decimal | None
    raw: dict


@dataclass(frozen=True)
class SantanderCreditCardPDFRow:
    purchase_date: object
    transaction_type: str
    description: str
    statement_month: str
    operation_type: str
    signed_amount: Decimal
    raw: dict


@dataclass(frozen=True)
class FinancialMonthContext:
    start_date: object
    end_date: object
    label: str
    value: str
    previous_value: str
    next_value: str


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def add_months(date, months):
    month_index = date.month - 1 + months
    year = date.year + month_index // 12
    month = month_index % 12 + 1
    day = min(date.day, monthrange(year, month)[1])
    return date.replace(year=year, month=month, day=day)


def add_frequency(date, frequency, steps=1):
    day_steps = {
        MovementSeries.Frequency.DAILY: 1,
        MovementSeries.Frequency.WEEKLY: 7,
        MovementSeries.Frequency.BIWEEKLY: 14,
    }
    month_steps = {
        MovementSeries.Frequency.MONTHLY: 1,
        MovementSeries.Frequency.BIMONTHLY: 2,
        MovementSeries.Frequency.QUARTERLY: 3,
        MovementSeries.Frequency.SEMIANNUAL: 6,
        MovementSeries.Frequency.ANNUAL: 12,
    }

    if frequency in day_steps:
        return date + timedelta(days=day_steps[frequency] * steps)
    return add_months(date, month_steps.get(frequency, 1) * steps)


def get_available_account_owners(company):
    person_ids = CompanyMembership.objects.filter(
        company=company,
        is_active=True,
    ).values_list("person_id", flat=True)
    return User.objects.filter(id__in=[company.id, *person_ids]).order_by(
        "account_type",
        "company_name",
        "full_name",
    )


def get_company_financial_institutions(company):
    return FinancialInstitution.objects.filter(company=company, is_active=True)


def get_company_financial_categories(company, movement_type=None):
    queryset = FinancialCategory.objects.filter(company=company, is_active=True)
    if movement_type:
        queryset = queryset.filter(movement_type=movement_type)
    return queryset


def get_company_financial_subcategories(company, category=None, movement_type=None):
    queryset = FinancialSubcategory.objects.select_related("category").filter(
        company=company,
        is_active=True,
        category__is_active=True,
    )
    if category:
        queryset = queryset.filter(category=category)
    if movement_type:
        queryset = queryset.filter(category__movement_type=movement_type)
    return queryset


def get_company_accounts(company):
    return FinancialAccount.objects.select_related("owner", "bank").filter(
        company=company,
        is_active=True,
    )


def get_company_credit_cards(company):
    return FinancialCreditCard.objects.select_related(
        "account",
        "account__bank",
        "account__owner",
    ).filter(company=company, is_active=True)


def get_financial_month_context(month_value=None):
    today = timezone.localdate()
    start_date = today.replace(day=1)

    if month_value:
        try:
            start_date = datetime.strptime(month_value, "%Y-%m").date().replace(day=1)
        except ValueError:
            pass

    end_date = add_months(start_date, 1)
    previous_date = add_months(start_date, -1)
    next_date = add_months(start_date, 1)

    return FinancialMonthContext(
        start_date=start_date,
        end_date=end_date,
        label=f"{MONTH_NAMES_PT[start_date.month - 1]} / {start_date.year}",
        value=start_date.strftime("%Y-%m"),
        previous_value=previous_date.strftime("%Y-%m"),
        next_value=next_date.strftime("%Y-%m"),
    )


def financial_month_label(date_value):
    return f"{MONTH_NAMES_PT[date_value.month - 1]} / {date_value.year}"


def get_movement_display_date_filter(start_date, end_date=None):
    query = Q(effective_date__gte=start_date) | Q(
        effective_date__isnull=True,
        movement_date__gte=start_date,
    )
    if end_date is not None:
        query &= Q(effective_date__lt=end_date) | Q(
            effective_date__isnull=True,
            movement_date__lt=end_date,
        )
    return query


def get_movement_display_date_before_filter(end_date):
    return Q(effective_date__lt=end_date) | Q(
        effective_date__isnull=True,
        movement_date__lt=end_date,
    )


def with_display_date(queryset):
    return queryset.annotate(
        display_month_date=Coalesce(
            "effective_date",
            "movement_date",
            output_field=DateField(),
        )
    )


def get_classified_movements_for_month(company, month_context):
    return (
        with_display_date(
            FinancialMovement.objects.select_related("category", "subcategory__category").filter(
                company=company,
                transfer__isnull=True,
            ).exclude(source=CREDIT_CARD_SOURCE)
        )
        .filter(get_movement_display_date_filter(month_context.start_date, month_context.end_date))
        .order_by("-display_month_date", "-id")
    )


def get_company_movements_for_month(company, month_context):
    return (
        with_display_date(
            FinancialMovement.objects.select_related(
                "account",
                "account__bank",
                "account__owner",
                "category",
                "subcategory",
                "subcategory__category",
                "series",
                "transfer",
                "transfer__from_account",
                "transfer__from_account__bank",
                "transfer__from_account__owner",
                "transfer__to_account",
                "transfer__to_account__bank",
                "transfer__to_account__owner",
            ).filter(company=company)
        )
        .filter(get_movement_display_date_filter(month_context.start_date, month_context.end_date))
        .filter(
            Q(transfer__isnull=True)
            | Q(movement_type=FinancialMovement.MovementType.TRANSFER_OUT)
        )
        .order_by("-display_month_date", "-id")
    )


def summarize_movements_by_dimension(movements, dimension_name, empty_label):
    totals = defaultdict(lambda: Decimal("0.00"))
    for movement in movements:
        dimension = getattr(movement, dimension_name)
        if dimension_name == "subcategory" and dimension:
            label = f"{dimension.category.name} / {dimension.name}"
        elif dimension_name == "category" and dimension:
            label = f"{dimension.name} ({dimension.get_movement_type_display()})"
        else:
            label = dimension.name if dimension else empty_label
        if hasattr(movement, "signed_amount"):
            signed_amount = movement.signed_amount
        else:
            signed_amount = movement_signed_amount(movement.movement_type, movement.amount)
        totals[label] += signed_amount

    return [
        {
            "name": name,
            "total": money(total),
            "is_negative": total < 0,
        }
        for name, total in sorted(totals.items(), key=lambda item: item[0].lower())
    ]


def get_company_month_classification_summary(company, month_context):
    movements = list(get_classified_movements_for_month(company, month_context))
    movements.extend(
        CreditCardPurchase.objects.select_related(
            "category",
            "subcategory__category",
        ).filter(
            company=company,
            purchase_date__gte=month_context.start_date,
            purchase_date__lt=month_context.end_date,
        )
    )
    return {
        "categories": summarize_movements_by_dimension(
            movements,
            "category",
            "Sem categoria",
        ),
        "subcategories": summarize_movements_by_dimension(
            movements,
            "subcategory",
            "Sem subcategoria",
        ),
    }


def get_account_movements_for_month(account, month_context):
    return (
        with_display_date(
            account.movements.select_related(
                "account",
                "account__bank",
                "account__owner",
                "category",
                "subcategory",
                "subcategory__category",
                "series",
                "transfer",
                "transfer__from_account",
                "transfer__from_account__bank",
                "transfer__from_account__owner",
                "transfer__to_account",
                "transfer__to_account__bank",
                "transfer__to_account__owner",
            ).filter(company=account.company)
        )
        .filter(get_movement_display_date_filter(month_context.start_date, month_context.end_date))
        .order_by("-display_month_date", "-id")
    )


def months_between(start_date, end_date):
    return (end_date.year - start_date.year) * 12 + end_date.month - start_date.month


def month_start(date_value):
    return date_value.replace(day=1)


def fixed_series_due_dates_for_month(series, month_context):
    due_dates = []
    occurrence_index = 0
    due_date = series.start_date

    while due_date < month_context.start_date:
        occurrence_index += 1
        due_date = add_frequency(series.start_date, series.frequency, occurrence_index)

    while due_date < month_context.end_date:
        if series.end_date is None or due_date <= series.end_date:
            due_dates.append(due_date)
        occurrence_index += 1
        due_date = add_frequency(series.start_date, series.frequency, occurrence_index)

    return due_dates


def fixed_movement_exists_for_due_date(series, due_date):
    skipped_dates = [due_date]
    legacy_skipped_month = month_start(due_date)
    if (
        series.frequency == MovementSeries.Frequency.MONTHLY
        and legacy_skipped_month != due_date
    ):
        skipped_dates.append(legacy_skipped_month)

    if MovementSeriesSkip.objects.filter(
        series=series,
        skipped_month__in=skipped_dates,
    ).exists():
        return True

    return FinancialMovement.objects.filter(
        company=series.company,
        series=series,
        movement_date=due_date,
    ).exists()


def movement_type_from_series(series):
    if series.movement_type == MovementSeries.MovementType.INCOME:
        return FinancialMovement.MovementType.INCOME
    return FinancialMovement.MovementType.EXPENSE


def movement_status_for_due_date(due_date):
    if due_date < timezone.localdate():
        return FinancialMovement.Status.OVERDUE
    return FinancialMovement.Status.PENDING


@transaction.atomic
def ensure_fixed_movements_for_month(company, month_context, account=None):
    if account is not None:
        ensure_account_belongs_to_company(account, company)

    series_queryset = MovementSeries.objects.select_related(
        "account",
        "category",
        "subcategory",
    ).filter(
        company=company,
        kind=MovementSeries.Kind.FIXED,
        account__is_active=True,
        start_date__lt=month_context.end_date,
    ).filter(Q(end_date__isnull=True) | Q(end_date__gte=month_context.start_date))
    if account is not None:
        series_queryset = series_queryset.filter(account=account)

    created_movements = []
    for series in series_queryset:
        for due_date in fixed_series_due_dates_for_month(series, month_context):
            if fixed_movement_exists_for_due_date(series, due_date):
                continue

            created_movements.append(
                FinancialMovement.objects.create(
                    company=company,
                    account=series.account,
                    category=series.category,
                    subcategory=series.subcategory,
                    series=series,
                    movement_type=movement_type_from_series(series),
                    description=series.description,
                    amount=series.amount,
                    movement_date=due_date,
                    status=movement_status_for_due_date(due_date),
                )
            )

    return created_movements


def ensure_account_belongs_to_company(account, company):
    if account.company_id != company.id:
        raise ValidationError("A conta selecionada nao pertence a esta empresa.")


def apply_balance(account, movement_type, amount):
    if movement_type in {
        FinancialMovement.MovementType.INCOME,
        FinancialMovement.MovementType.TRANSFER_IN,
    }:
        account.balance = money(account.balance + amount)
    else:
        account.balance = money(account.balance - amount)
    account.save(update_fields=["balance"])


def apply_movement_balance(movement):
    apply_balance(movement.account, movement.movement_type, movement.amount)


def movement_signed_amount(movement_type, amount):
    amount = money(amount)
    if movement_type in {
        FinancialMovement.MovementType.INCOME,
        FinancialMovement.MovementType.TRANSFER_IN,
    }:
        return amount
    return -amount


def validate_movement_classification(company, movement_type, category=None, subcategory=None):
    if category and category.company_id != company.id:
        raise ValidationError("A categoria selecionada nao pertence a esta empresa.")
    if category and category.movement_type != movement_type:
        raise ValidationError("A categoria selecionada nao pertence ao tipo desta transacao.")
    if subcategory and subcategory.company_id != company.id:
        raise ValidationError("A subcategoria selecionada nao pertence a esta empresa.")
    if subcategory and subcategory.category.movement_type != movement_type:
        raise ValidationError("A subcategoria selecionada nao pertence ao tipo desta transacao.")
    if subcategory and category and subcategory.category_id != category.id:
        raise ValidationError("A subcategoria selecionada nao pertence a categoria informada.")
    if subcategory and category is None:
        category = subcategory.category
    return category, subcategory


def summarize_movement_net(movements):
    totals_by_account = defaultdict(lambda: Decimal("0.00"))
    income_total = Decimal("0.00")
    expense_total = Decimal("0.00")
    movement_count = 0

    for movement in movements:
        signed_amount = movement_signed_amount(movement.movement_type, movement.amount)
        totals_by_account[movement.account_id] += signed_amount
        movement_count += 1

        if signed_amount >= 0:
            income_total += movement.amount
        else:
            expense_total += movement.amount

    return {
        "totals_by_account": totals_by_account,
        "income_total": money(income_total),
        "expense_total": money(expense_total),
        "movement_count": movement_count,
    }


def get_company_month_projection(company, month_context):
    accounts = list(get_company_accounts(company))
    account_ids = [account.id for account in accounts]
    current_month_start = timezone.localdate().replace(day=1)
    is_future_month = month_context.start_date > current_month_start

    completed_after_month = FinancialMovement.objects.filter(
        company=company,
        account_id__in=account_ids,
        status=FinancialMovement.Status.COMPLETED,
    ).filter(
        get_movement_display_date_filter(month_context.end_date)
    ).only("account_id", "movement_type", "amount")
    completed_in_month = FinancialMovement.objects.filter(
        company=company,
        account_id__in=account_ids,
        status=FinancialMovement.Status.COMPLETED,
    ).filter(
        get_movement_display_date_filter(month_context.start_date, month_context.end_date)
    ).only("account_id", "movement_type", "amount")
    open_in_month = FinancialMovement.objects.filter(
        company=company,
        account_id__in=account_ids,
        status__in=[
            FinancialMovement.Status.PENDING,
            FinancialMovement.Status.OVERDUE,
        ],
    ).filter(
        get_movement_display_date_filter(month_context.start_date, month_context.end_date)
    ).only("account_id", "movement_type", "amount")
    open_before_month = FinancialMovement.objects.none()
    if is_future_month:
        open_before_month = FinancialMovement.objects.filter(
            company=company,
            account_id__in=account_ids,
            status__in=[
                FinancialMovement.Status.PENDING,
                FinancialMovement.Status.OVERDUE,
            ],
        ).filter(
            get_movement_display_date_before_filter(month_context.start_date)
        ).only("account_id", "movement_type", "amount")

    completed_after_month_summary = summarize_movement_net(completed_after_month)
    completed_month_summary = summarize_movement_net(completed_in_month)
    open_month_summary = summarize_movement_net(open_in_month)
    open_before_month_summary = summarize_movement_net(open_before_month)

    account_rows = []
    totals = {
        "initial_balance": Decimal("0.00"),
        "current_balance": Decimal("0.00"),
        "predicted_balance": Decimal("0.00"),
        "pending_delta": Decimal("0.00"),
        "completed_income_total": completed_month_summary["income_total"],
        "completed_expense_total": completed_month_summary["expense_total"],
        "pending_income_total": open_month_summary["income_total"],
        "pending_expense_total": open_month_summary["expense_total"],
        "pending_count": open_month_summary["movement_count"],
    }

    for account in accounts:
        completed_after_selected_month = completed_after_month_summary["totals_by_account"][
            account.id
        ]
        completed_month_delta = completed_month_summary["totals_by_account"][account.id]
        pending_month_delta = open_month_summary["totals_by_account"][account.id]
        projected_before_month_delta = open_before_month_summary["totals_by_account"][
            account.id
        ]

        actual_current_balance = money(account.balance - completed_after_selected_month)
        initial_balance = money(
            actual_current_balance
            - completed_month_delta
            + projected_before_month_delta
        )
        current_balance = money(initial_balance + completed_month_delta)
        predicted_balance = money(current_balance + pending_month_delta)

        account_rows.append(
            {
                "account": account,
                "initial_balance": initial_balance,
                "current_balance": current_balance,
                "predicted_balance": predicted_balance,
                "pending_delta": money(pending_month_delta),
            }
        )

        totals["initial_balance"] += initial_balance
        totals["current_balance"] += current_balance
        totals["predicted_balance"] += predicted_balance
        totals["pending_delta"] += pending_month_delta

    totals = {
        key: money(value) if isinstance(value, Decimal) else value
        for key, value in totals.items()
    }

    return {
        "accounts": account_rows,
        "totals": totals,
    }


def get_account_month_projection(account, month_context):
    projection = get_company_month_projection(account.company, month_context)
    return next(
        (
            account_row
            for account_row in projection["accounts"]
            if account_row["account"].id == account.id
        ),
        None,
    )


@transaction.atomic
def mark_movement_as_completed(movement):
    movement = FinancialMovement.objects.select_related("transfer").get(pk=movement.pk)
    if movement.transfer_id:
        mark_transfer_as_completed(movement.transfer)
        movement.refresh_from_db()
        return movement

    movement = (
        FinancialMovement.objects.select_for_update()
        .select_related("account")
        .get(pk=movement.pk)
    )
    if movement.status == FinancialMovement.Status.COMPLETED:
        return movement

    apply_movement_balance(movement)
    movement.status = FinancialMovement.Status.COMPLETED
    movement.effective_date = timezone.localdate()
    movement.save(update_fields=["status", "effective_date"])
    sync_credit_card_invoice_after_movement_completion(movement)
    return movement


@transaction.atomic
def mark_transfer_as_completed(transfer):
    movements = (
        FinancialMovement.objects.select_for_update()
        .select_related("account")
        .filter(transfer=transfer)
        .order_by("id")
    )
    completed_movements = []

    for movement in movements:
        if movement.status == FinancialMovement.Status.COMPLETED:
            completed_movements.append(movement)
            continue

        apply_movement_balance(movement)
        movement.status = FinancialMovement.Status.COMPLETED
        movement.effective_date = timezone.localdate()
        movement.save(update_fields=["status", "effective_date"])
        completed_movements.append(movement)

    return completed_movements


def update_overdue_financial_movements(reference_date=None):
    if reference_date is None:
        reference_date = timezone.localdate()

    return FinancialMovement.objects.filter(
        status=FinancialMovement.Status.PENDING,
        movement_date__lt=reference_date,
    ).update(status=FinancialMovement.Status.OVERDUE)


def is_series_movement(movement):
    return (
        movement.series_id is not None
        and movement.series.kind
        in {MovementSeries.Kind.INSTALLMENT, MovementSeries.Kind.FIXED}
    )


def editable_series_movements(series):
    return (
        FinancialMovement.objects.select_for_update()
        .filter(series=series, transfer__isnull=True)
        .exclude(status=FinancialMovement.Status.COMPLETED)
    )


def update_movement_from_data(movement, data, movement_date, series=None):
    category, subcategory = validate_movement_classification(
        movement.company,
        data["movement_type"],
        data.get("category"),
        data.get("subcategory"),
    )
    movement.account = data["account"]
    movement.category = category
    movement.subcategory = subcategory
    movement.movement_type = data["movement_type"]
    movement.description = data.get("description", "")
    movement.amount = money(data["amount"])
    movement.movement_date = movement_date
    movement.effective_date = None
    movement.status = movement_status_for_due_date(movement_date)

    update_fields = [
        "account",
        "category",
        "subcategory",
        "movement_type",
        "description",
        "amount",
        "movement_date",
        "effective_date",
        "status",
    ]
    if series is not None:
        movement.series = series
        update_fields.append("series")

    movement.save(update_fields=update_fields)
    return movement


def update_series_from_data(series, data, start_date=None):
    category, subcategory = validate_movement_classification(
        series.company,
        data["movement_type"],
        data.get("category"),
        data.get("subcategory"),
    )
    series.account = data["account"]
    series.category = category
    series.subcategory = subcategory
    series.movement_type = data["movement_type"]
    series.description = data.get("description", "")
    series.amount = money(data["amount"])
    series.frequency = data.get("frequency") or series.frequency
    if start_date is not None:
        series.start_date = start_date
    series.save(
        update_fields=[
            "account",
            "category",
            "subcategory",
            "movement_type",
            "description",
            "amount",
            "frequency",
            "start_date",
        ]
    )
    return series


def create_fixed_series_from_data(company, data, start_date):
    category, subcategory = validate_movement_classification(
        company,
        data["movement_type"],
        data.get("category"),
        data.get("subcategory"),
    )
    return MovementSeries.objects.create(
        company=company,
        account=data["account"],
        category=category,
        subcategory=subcategory,
        kind=MovementSeries.Kind.FIXED,
        movement_type=data["movement_type"],
        description=data.get("description", ""),
        amount=money(data["amount"]),
        occurrences=1,
        frequency=data.get("frequency") or MovementSeries.Frequency.MONTHLY,
        start_date=start_date,
    )


def skip_fixed_series_date(series, movement_date):
    return MovementSeriesSkip.objects.get_or_create(
        series=series,
        skipped_month=movement_date,
    )


def update_installment_movements(movement, data, scope):
    series = movement.series
    frequency = data.get("frequency") or series.frequency
    targets = editable_series_movements(series)
    if scope == SCOPE_FOLLOWING:
        targets = targets.filter(installment_number__gte=movement.installment_number)

    targets = list(targets.order_by("installment_number", "movement_date", "id"))
    for target in targets:
        occurrence_offset = target.installment_number - movement.installment_number
        update_movement_from_data(
            target,
            data,
            add_frequency(data["movement_date"], frequency, occurrence_offset),
        )

    if scope == SCOPE_ALL:
        series_start_date = add_frequency(
            data["movement_date"],
            frequency,
            1 - movement.installment_number,
        )
        update_series_from_data(series, data, start_date=series_start_date)

    movement.refresh_from_db()
    return movement


def update_fixed_movements(movement, data, scope):
    series = movement.series
    original_due_date = movement.movement_date
    frequency = data.get("frequency") or series.frequency

    if scope == SCOPE_ALL:
        update_series_from_data(series, data, start_date=data["movement_date"])
        targets = list(editable_series_movements(series).order_by("movement_date", "id"))
        for occurrence_offset, target in enumerate(targets):
            update_movement_from_data(
                target,
                data,
                add_frequency(data["movement_date"], frequency, occurrence_offset),
            )
        movement.refresh_from_db()
        return movement

    series.end_date = original_due_date - timedelta(days=1)
    series.save(update_fields=["end_date"])
    new_series = create_fixed_series_from_data(
        movement.company,
        data,
        data["movement_date"],
    )

    completed_future_movements = FinancialMovement.objects.filter(
        series=series,
        movement_date__gte=original_due_date,
        status=FinancialMovement.Status.COMPLETED,
    )
    for completed_movement in completed_future_movements:
        skip_fixed_series_date(new_series, completed_movement.movement_date)

    targets = list(
        editable_series_movements(series)
        .filter(movement_date__gte=original_due_date)
        .order_by("movement_date", "id")
    )
    for occurrence_offset, target in enumerate(targets):
        update_movement_from_data(
            target,
            data,
            add_frequency(data["movement_date"], frequency, occurrence_offset),
            series=new_series,
        )

    movement.refresh_from_db()
    return movement


@transaction.atomic
def update_financial_movement(*, company, movement, data):
    movement = (
        FinancialMovement.objects.select_for_update()
        .select_related("series")
        .get(pk=movement.pk)
    )
    if movement.company_id != company.id:
        raise ValidationError("A transacao selecionada nao pertence a esta empresa.")
    if movement.transfer_id:
        raise ValidationError("Transferencias pendentes devem ser recriadas para alterar valores.")
    if movement.status == FinancialMovement.Status.COMPLETED:
        category, subcategory = validate_movement_classification(
            company,
            movement.movement_type,
            data.get("category"),
            data.get("subcategory"),
        )
        movement.category = category
        movement.subcategory = subcategory
        movement.save(update_fields=["category", "subcategory"])
        return movement

    account = data["account"]
    ensure_account_belongs_to_company(account, company)

    scope = data.get("scope", SCOPE_THIS)
    if not is_series_movement(movement):
        scope = SCOPE_THIS

    if scope == SCOPE_THIS:
        if movement.series_id and movement.series.kind == MovementSeries.Kind.FIXED:
            skip_fixed_series_date(movement.series, movement.movement_date)
        return update_movement_from_data(movement, data, data["movement_date"])

    if movement.series.kind == MovementSeries.Kind.INSTALLMENT:
        return update_installment_movements(movement, data, scope)
    if movement.series.kind == MovementSeries.Kind.FIXED:
        return update_fixed_movements(movement, data, scope)

    return movement


@transaction.atomic
def delete_financial_movement(*, company, movement, scope=SCOPE_THIS):
    movement = (
        FinancialMovement.objects.select_for_update()
        .select_related("series")
        .get(pk=movement.pk)
    )
    if movement.company_id != company.id:
        raise ValidationError("A transacao selecionada nao pertence a esta empresa.")
    if movement.status == FinancialMovement.Status.COMPLETED:
        raise ValidationError("Transacoes efetivadas nao podem ser apagadas.")
    if movement.transfer_id:
        raise ValidationError("Transferencias pendentes devem ser recriadas para alterar valores.")

    account_id = movement.account_id
    if not is_series_movement(movement):
        scope = SCOPE_THIS

    if scope == SCOPE_THIS:
        if movement.series_id and movement.series.kind == MovementSeries.Kind.FIXED:
            skip_fixed_series_date(movement.series, movement.movement_date)
        movement.delete()
        return account_id

    series = movement.series
    if series.kind == MovementSeries.Kind.INSTALLMENT:
        targets = editable_series_movements(series)
        if scope == SCOPE_FOLLOWING:
            targets = targets.filter(installment_number__gte=movement.installment_number)
        targets.delete()
        return account_id

    if series.kind == MovementSeries.Kind.FIXED:
        if scope == SCOPE_ALL:
            series.end_date = series.start_date - timedelta(days=1)
            targets = editable_series_movements(series)
        else:
            series.end_date = movement.movement_date - timedelta(days=1)
            targets = editable_series_movements(series).filter(
                movement_date__gte=movement.movement_date
            )
        series.save(update_fields=["end_date"])
        targets.delete()

    return account_id


def normalize_search_text(value):
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(character for character in value if not unicodedata.combining(character))
    value = value.lower()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def normalized_text_contains(search_text, phrase):
    phrase = normalize_search_text(phrase)
    if not phrase:
        return False
    return bool(re.search(rf"(^| ){re.escape(phrase)}($| )", search_text))


CLASSIFICATION_RULES = (
    (
        {
            "supermercado",
            "supermercados",
            "continente",
            "pingo doce",
            "lidl",
            "auchan",
            "mercado",
            "mercearia",
        },
        {"supermercado", "alimentacao", "alimentar", "mercearia"},
        {"supermercado", "mercado", "mercearia"},
    ),
    (
        {
            "rest",
            "restaurante",
            "restaurantes",
            "rest e similares",
            "burger",
            "cafe",
            "bar",
            "pastelaria",
            "pizza",
            "refeicao",
        },
        {"restaurante", "restauracao", "alimentacao", "refeicao"},
        {"restaurante", "restauracao", "cafe", "refeicao"},
    ),
    (
        {
            "farmacia",
            "saude",
            "hospital",
            "clinica",
            "med dent",
            "wells",
            "bem estar",
        },
        {"saude", "farmacia", "medicina", "bem estar"},
        {"farmacia", "clinica", "medico", "dentista", "saude"},
    ),
    (
        {
            "combustivel",
            "combustiveis",
            "galp",
            "bp",
            "repsol",
            "cepsa",
            "moeve",
            "gasolina",
            "gasoleo",
        },
        {"combustivel", "combustiveis", "transporte"},
        {"combustivel", "gasolina", "gasoleo"},
    ),
    (
        {
            "transportes",
            "transporte",
            "brisa",
            "portagem",
            "metro",
            "comboio",
            "cp",
            "uber",
            "bolt",
            "tap",
            "airline",
        },
        {"transporte", "viagem", "deslocacao"},
        {"portagem", "combustivel", "comboio", "aviao", "transporte"},
    ),
    (
        {
            "alojamento",
            "booking",
            "hotel",
            "airbnb",
            "pousada",
        },
        {"alojamento", "viagem", "hotel"},
        {"hotel", "alojamento", "estadia"},
    ),
    (
        {
            "software",
            "google",
            "microsoft",
            "aws",
            "cloud",
            "openai",
            "github",
            "hosting",
            "grammarly",
        },
        {"software", "tecnologia", "assinatura", "servico"},
        {"software", "cloud", "assinatura", "hosting"},
    ),
)


def text_matches_any_keyword(search_text, keywords):
    return any(normalized_text_contains(search_text, keyword) for keyword in keywords)


def find_category_by_name_terms(categories, terms):
    for category in categories:
        normalized_name = normalize_search_text(category.name)
        if any(term in normalized_name for term in terms):
            return category
    return None


def find_subcategory_by_name_terms(subcategories, terms, category=None):
    for subcategory in subcategories:
        if category is not None and subcategory.category_id != category.id:
            continue
        normalized_name = normalize_search_text(subcategory.name)
        if any(term in normalized_name for term in terms):
            return subcategory
    return None


def match_financial_classification(company, movement_type, text):
    search_text = normalize_search_text(text)
    categories = list(get_company_financial_categories(company, movement_type))
    if not categories or not search_text:
        return None, None

    subcategories = list(
        get_company_financial_subcategories(company, movement_type=movement_type)
    )

    for subcategory in subcategories:
        if normalized_text_contains(search_text, subcategory.name):
            return subcategory.category, subcategory

    for category in categories:
        if normalized_text_contains(search_text, category.name):
            return category, None

    for keywords, category_terms, subcategory_terms in CLASSIFICATION_RULES:
        if not text_matches_any_keyword(search_text, keywords):
            continue

        category = find_category_by_name_terms(categories, category_terms)
        subcategory = find_subcategory_by_name_terms(
            subcategories,
            subcategory_terms,
            category=category,
        )
        if subcategory is not None:
            return subcategory.category, subcategory
        if category is not None:
            return category, None

    return None, None


def extract_business_lookup_term(description):
    text = re.sub(
        r"\b(compra|tpa|estrang|cpr|debito|credito|cartao|nif|pagamento)\b",
        " ",
        str(description or ""),
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\*\d+|\b\d{4,}\b", " ", text)
    text = re.sub(r"[^0-9A-Za-zÀ-ÿ&. -]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def lookup_business_description(description, timeout=2):
    query = extract_business_lookup_term(description)
    if len(query) < 3:
        return ""

    search_url = "https://duckduckgo.com/html/?" + urllib.parse.urlencode(
        {"q": f"{query} Portugal atividade empresa"}
    )
    request = urllib.request.Request(
        search_url,
        headers={"User-Agent": "Mozilla/5.0"},
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read(30000).decode("utf-8", "ignore")
    except (OSError, TimeoutError, urllib.error.URLError, ValueError):
        return ""

    payload = re.sub(r"<(script|style).*?</\1>", " ", payload, flags=re.I | re.S)
    payload = re.sub(r"<[^>]+>", " ", payload)
    return re.sub(r"\s+", " ", html.unescape(payload)).strip()[:5000]


def classify_financial_description(
    company,
    description,
    movement_type,
    *,
    use_internet=True,
):
    if not FinancialCategory.objects.filter(
        company=company,
        movement_type=movement_type,
        is_active=True,
    ).exists():
        return None, None

    category, subcategory = match_financial_classification(
        company,
        movement_type,
        description,
    )
    if category is not None:
        return category, subcategory

    if not use_internet:
        return None, None

    lookup_text = lookup_business_description(description)
    if not lookup_text:
        return None, None

    return match_financial_classification(
        company,
        movement_type,
        f"{description} {lookup_text}",
    )


def normalize_statement_header(value):
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(character for character in value if not unicodedata.combining(character))
    value = re.sub(r"[^a-zA-Z0-9]+", "", value).lower()
    return value


SANTANDER_COLUMN_ALIASES = {
    "movement_date": {
        "data",
        "datamovimento",
        "datadomovimento",
        "dataoperacao",
        "datadaoperacao",
        "dtmovimento",
    },
    "value_date": {
        "datavalor",
        "datadevalor",
        "dtvalor",
    },
    "description": {
        "descricao",
        "descritivo",
        "movimento",
        "descricaooperacao",
        "descricaodomovimento",
        "detalhe",
        "detalhes",
    },
    "amount": {
        "montante",
        "valor",
        "importe",
        "valoreur",
        "montanteeur",
    },
    "debit": {
        "debito",
        "debitos",
        "valoradebito",
        "saida",
        "saidas",
    },
    "credit": {
        "credito",
        "creditos",
        "valoracredito",
        "entrada",
        "entradas",
    },
    "balance": {
        "saldo",
        "saldocontabilistico",
        "saldodisponivel",
        "saldoeur",
    },
}


def parse_statement_date(value):
    value = str(value or "").strip()
    for date_format in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d.%m.%Y", "%Y%m%d"):
        try:
            return datetime.strptime(value, date_format).date()
        except ValueError:
            pass
    raise ValidationError(f"Data invalida no extrato: {value}")


def try_parse_statement_date(value):
    try:
        return parse_statement_date(value)
    except ValidationError:
        return None


def parse_statement_decimal(value):
    if value is None:
        return None

    raw_value = str(value).strip()
    if not raw_value:
        return None

    normalized = raw_value.replace("\xa0", " ").strip()
    negative = normalized.startswith("-") or normalized.endswith("D")

    if normalized.startswith("(") and normalized.endswith(")"):
        negative = True

    normalized = normalized.replace("EUR", "").replace("€", "")
    normalized = re.sub(r"[^0-9,.\-]", "", normalized)
    normalized = normalized.replace("-", "")

    if not normalized:
        return None

    if "," in normalized and "." in normalized:
        normalized = normalized.replace(".", "").replace(",", ".")
    elif "," in normalized:
        normalized = normalized.replace(",", ".")

    value = money(normalized)
    return -value if negative else value


def parse_fixed_width_decimal(value):
    value = str(value or "").strip()
    if not re.fullmatch(r"[+-]\d+", value):
        return None

    sign = -1 if value.startswith("-") else 1
    amount = Decimal(value[1:]) / Decimal("100")
    return money(amount * sign)


def decode_statement_content(content, encoding="utf-8-sig"):
    if hasattr(content, "read"):
        content = content.read()
    if isinstance(content, bytes):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            return content.decode("latin-1")
    return str(content)


def detect_statement_dialect(text):
    sample = text[:4096]
    if ";" in sample:
        class SemicolonDialect(csv.excel):
            delimiter = ";"

        return SemicolonDialect

    try:
        return csv.Sniffer().sniff(sample, delimiters=";,\t|")
    except csv.Error:
        class FallbackDialect(csv.excel):
            delimiter = ";"

        return FallbackDialect


def statement_lines(text):
    return [line.rstrip("\r\n") for line in text.splitlines() if line.strip()]


def is_santander_fixed_width_statement(lines):
    return any(
        line.startswith("03")
        and len(line) >= 140
        and SANTANDER_FIXED_AMOUNT_RE.search(line)
        for line in lines
    )


def parse_santander_fixed_width_statement(text):
    rows = []
    final_statement_balance = None

    for line in statement_lines(text):
        record_type = line[:2]

        if record_type == "03":
            date_raw = line[48:56].strip()
            if not re.fullmatch(r"\d{8}", date_raw):
                date_matches = re.findall(r"\d{8}", line[:60])
                date_raw = date_matches[-1] if date_matches else ""

            movement_date = parse_statement_date(date_raw)
            description = line[56:97].strip()
            amounts = [
                parse_fixed_width_decimal(match)
                for match in SANTANDER_FIXED_AMOUNT_RE.findall(line)
            ]
            amounts = [amount for amount in amounts if amount is not None]
            signed_amount = money(sum(amounts, Decimal("0.00")))

            if not description or signed_amount == 0:
                continue

            rows.append(
                SantanderStatementRow(
                    movement_date=movement_date,
                    description=description,
                    signed_amount=signed_amount,
                    balance=None,
                    raw={"line": line},
                )
            )
        elif record_type == "07":
            amount_matches = SANTANDER_FIXED_AMOUNT_RE.findall(line)
            if amount_matches:
                final_statement_balance = parse_fixed_width_decimal(amount_matches[-1])

    if not rows:
        raise ValidationError("Nao foram encontradas transacoes validas no extrato.")

    if final_statement_balance is not None:
        rows[-1] = replace(rows[-1], balance=final_statement_balance)

    return rows


def is_santander_tabulated_statement_without_header(text, dialect):
    reader = csv.reader(io.StringIO(text), dialect=dialect)
    for row in reader:
        if not any(str(value or "").strip() for value in row):
            continue
        return (
            len(row) >= 8
            and try_parse_statement_date(row[1]) is not None
            and bool(str(row[3]).strip())
            and parse_statement_decimal(row[5]) is not None
        )
    return False


def parse_santander_tabulated_statement_without_header(text, dialect):
    reader = csv.reader(io.StringIO(text), dialect=dialect)
    rows = []

    for raw_row in reader:
        if not any(str(value or "").strip() for value in raw_row):
            continue
        if len(raw_row) < 8:
            continue

        movement_date = parse_statement_date(raw_row[1])
        description = str(raw_row[3] or "").strip()
        signed_amount = parse_statement_decimal(raw_row[5])
        balance = parse_statement_decimal(raw_row[7])

        if not description or signed_amount is None or signed_amount == 0:
            continue

        rows.append(
            SantanderStatementRow(
                movement_date=movement_date,
                description=description,
                signed_amount=signed_amount,
                balance=balance,
                raw={"columns": raw_row},
            )
        )

    if not rows:
        raise ValidationError("Nao foram encontradas transacoes validas no extrato.")

    return rows


def map_statement_columns(fieldnames):
    normalized_headers = {
        normalize_statement_header(fieldname): fieldname
        for fieldname in fieldnames
        if fieldname
    }
    column_map = {}

    for target, aliases in SANTANDER_COLUMN_ALIASES.items():
        for alias in aliases:
            normalized_alias = normalize_statement_header(alias)
            if normalized_alias in normalized_headers:
                column_map[target] = normalized_headers[normalized_alias]
                break

    required = ["movement_date", "description"]
    missing = [field for field in required if field not in column_map]
    has_amount = "amount" in column_map or ("debit" in column_map or "credit" in column_map)
    if not has_amount:
        missing.append("amount")
    if missing:
        raise ValidationError(
            "Nao foi possivel identificar as colunas obrigatorias do extrato: "
            + ", ".join(missing)
        )

    return column_map


def parse_santander_portugal_statement(content):
    text = decode_statement_content(content)
    lines = statement_lines(text)

    if is_santander_fixed_width_statement(lines):
        return parse_santander_fixed_width_statement(text)

    dialect = detect_statement_dialect(text)

    if is_santander_tabulated_statement_without_header(text, dialect):
        return parse_santander_tabulated_statement_without_header(text, dialect)

    reader = csv.DictReader(io.StringIO(text), dialect=dialect)

    if not reader.fieldnames:
        raise ValidationError("O extrato nao tem cabecalho.")

    column_map = map_statement_columns(reader.fieldnames)
    rows = []

    for raw_row in reader:
        if not any(str(value or "").strip() for value in raw_row.values()):
            continue

        movement_date = parse_statement_date(raw_row.get(column_map["movement_date"]))
        description = str(raw_row.get(column_map["description"]) or "").strip()
        if not description:
            continue

        if "amount" in column_map:
            signed_amount = parse_statement_decimal(raw_row.get(column_map["amount"]))
        else:
            debit = parse_statement_decimal(raw_row.get(column_map.get("debit")))
            credit = parse_statement_decimal(raw_row.get(column_map.get("credit")))
            if credit:
                signed_amount = abs(credit)
            elif debit:
                signed_amount = -abs(debit)
            else:
                signed_amount = None

        if signed_amount is None or signed_amount == 0:
            continue

        balance = None
        if "balance" in column_map:
            balance = parse_statement_decimal(raw_row.get(column_map["balance"]))

        rows.append(
            SantanderStatementRow(
                movement_date=movement_date,
                description=description,
                signed_amount=signed_amount,
                balance=balance,
                raw=raw_row,
            )
        )

    if not rows:
        raise ValidationError("Nao foram encontradas transacoes validas no extrato.")

    return rows


def decode_binary_content(content):
    if hasattr(content, "read"):
        content = content.read()
    if isinstance(content, bytes):
        return content
    if isinstance(content, bytearray):
        return bytes(content)
    return str(content).encode("latin-1", "ignore")


def decode_pdf_literal_string(value):
    output = bytearray()
    index = 0
    escapes = {
        ord("n"): b"\n",
        ord("r"): b"\r",
        ord("t"): b"\t",
        ord("b"): b"\b",
        ord("f"): b"\f",
    }

    while index < len(value):
        character = value[index]
        if character != 92:
            output.append(character)
            index += 1
            continue

        index += 1
        if index >= len(value):
            break

        escaped = value[index]
        if escaped in escapes:
            output.extend(escapes[escaped])
        elif escaped in b"()\\":
            output.append(escaped)
        elif 48 <= escaped <= 55:
            digits = bytes([escaped])
            reads = 0
            while (
                index + 1 < len(value)
                and reads < 2
                and 48 <= value[index + 1] <= 55
            ):
                index += 1
                reads += 1
                digits += bytes([value[index]])
            output.append(int(digits, 8))
        else:
            output.append(escaped)
        index += 1

    return output.decode("latin-1", "replace")


def extract_pdf_text_tokens_from_payload(payload):
    tokens = []
    index = 0

    while index < len(payload):
        if payload[index] != 40:
            index += 1
            continue

        depth = 1
        cursor = index + 1
        escaped = False
        literal = bytearray()

        while cursor < len(payload) and depth:
            character = payload[cursor]
            if escaped:
                literal.append(92)
                literal.append(character)
                escaped = False
            elif character == 92:
                escaped = True
            elif character == 40:
                depth += 1
                literal.append(character)
            elif character == 41:
                depth -= 1
                if depth:
                    literal.append(character)
            else:
                literal.append(character)
            cursor += 1

        operator = payload[cursor : cursor + 20].lstrip()
        if operator.startswith((b"Tj", b"'", b'"')) or b"TJ" in operator[:20]:
            token = decode_pdf_literal_string(bytes(literal)).strip()
            if token:
                tokens.append(token)
        index = cursor

    return tokens


def extract_pdf_text_tokens(content):
    data = decode_binary_content(content)
    tokens = []

    for stream in PDF_STREAM_RE.findall(data):
        payloads = [stream]
        try:
            payloads.insert(0, zlib.decompress(stream))
        except zlib.error:
            pass

        for payload in payloads[:1]:
            tokens.extend(extract_pdf_text_tokens_from_payload(payload))

    return tokens


def is_santander_card_statement_month(value):
    normalized_value = normalize_search_text(value)
    return normalized_value in {
        normalize_search_text(month_name)
        for month_name in MONTH_NAMES_PT
    }


def parse_santander_credit_card_pdf_statement(content):
    tokens = extract_pdf_text_tokens(content)
    rows = []
    index = 0

    while index < len(tokens):
        token = tokens[index].strip()
        if not SANTANDER_CARD_DATE_RE.fullmatch(token):
            index += 1
            continue

        purchase_date = parse_statement_date(token)
        transaction_type = tokens[index + 1].strip() if index + 1 < len(tokens) else ""
        description_parts = []
        cursor = index + 2

        while cursor < len(tokens):
            current = tokens[cursor].strip()
            if is_santander_card_statement_month(current):
                break
            if SANTANDER_CARD_DATE_RE.fullmatch(current):
                break
            if current.startswith("Data de exporta"):
                break
            description_parts.append(current)
            cursor += 1

        if (
            not description_parts
            or cursor + 2 >= len(tokens)
            or not is_santander_card_statement_month(tokens[cursor])
        ):
            index += 1
            continue

        statement_month = tokens[cursor].strip()
        operation_type = tokens[cursor + 1].strip()
        amount_token = tokens[cursor + 2].strip()
        if not SANTANDER_CARD_AMOUNT_RE.search(amount_token):
            index += 1
            continue

        amount = parse_statement_decimal(amount_token)
        if amount is None:
            index += 1
            continue

        signed_amount = money(abs(amount))
        if "credito" in normalize_search_text(transaction_type) or amount < 0:
            signed_amount = -signed_amount

        description = re.sub(r"\s+", " ", " ".join(description_parts)).strip()
        rows.append(
            SantanderCreditCardPDFRow(
                purchase_date=purchase_date,
                transaction_type=transaction_type,
                description=description,
                statement_month=statement_month,
                operation_type=operation_type,
                signed_amount=signed_amount,
                raw={
                    "date": token,
                    "transaction_type": transaction_type,
                    "statement_month": statement_month,
                    "operation_type": operation_type,
                    "amount": amount_token,
                },
            )
        )
        index = cursor + 3

    if not rows:
        raise ValidationError("Nao foram encontrados movimentos validos no PDF do cartao.")

    return rows


def build_santander_import_reference(row, occurrence=1):
    payload = "|".join(
        [
            row.movement_date.isoformat(),
            row.description.strip().lower(),
            str(money(abs(row.signed_amount))),
            str(row.balance or ""),
        ]
    )
    if occurrence > 1:
        payload = f"{payload}|occurrence:{occurrence}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:64]


def build_santander_credit_card_import_reference(row, occurrence=1):
    payload = "|".join(
        [
            row.purchase_date.isoformat(),
            row.transaction_type.strip().lower(),
            row.description.strip().lower(),
            row.statement_month.strip().lower(),
            row.operation_type.strip().lower(),
            str(money(abs(row.signed_amount))),
        ]
    )
    if occurrence > 1:
        payload = f"{payload}|occurrence:{occurrence}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:64]


@transaction.atomic
def create_financial_institution(*, company, data):
    return FinancialInstitution.objects.create(
        company=company,
        name=data["name"],
    )


@transaction.atomic
def create_financial_category(*, company, data):
    return FinancialCategory.objects.create(
        company=company,
        movement_type=data["movement_type"],
        name=data["name"],
    )


@transaction.atomic
def create_financial_subcategory(*, company, data):
    category = data["category"]
    if category.company_id != company.id:
        raise ValidationError("A categoria selecionada nao pertence a esta empresa.")
    return FinancialSubcategory.objects.create(
        company=company,
        category=category,
        name=data["name"],
    )


@transaction.atomic
def create_financial_account(*, company, data):
    owner = data["owner"]
    bank = data["bank"]

    if owner.id != company.id and not CompanyMembership.objects.filter(
        company=company,
        person=owner,
        is_active=True,
    ).exists():
        raise ValidationError("O titular precisa ser a empresa ou uma pessoa vinculada.")
    if bank.company_id != company.id:
        raise ValidationError("O banco selecionado nao pertence a esta empresa.")
    if FinancialAccount.objects.filter(company=company, owner=owner, bank=bank).exists():
        raise ValidationError("Este titular ja tem uma conta para este banco.")

    return FinancialAccount.objects.create(
        company=company,
        owner=owner,
        bank=bank,
        name=bank.name,
        account_type=data["account_type"],
        iban=data.get("iban", ""),
        balance=money(data.get("initial_balance") or 0),
    )


def ensure_credit_card_belongs_to_company(card, company):
    if card.company_id != company.id:
        raise ValidationError("O cartao selecionado nao pertence a esta empresa.")


def credit_card_invoice_reference_month(card, purchase_date):
    if purchase_date.day > card.closing_day:
        return month_start(add_months(purchase_date, 1))
    return month_start(purchase_date)


def credit_card_invoice_due_date(card, reference_month):
    due_month = reference_month
    if card.due_day <= card.closing_day:
        due_month = add_months(reference_month, 1)
    day = min(card.due_day, monthrange(due_month.year, due_month.month)[1])
    return due_month.replace(day=day)


def credit_card_invoice_status_for_due_date(due_date):
    if due_date < timezone.localdate():
        return CreditCardInvoice.Status.OVERDUE
    return CreditCardInvoice.Status.PENDING


def get_or_create_credit_card_invoice(card, reference_month):
    due_date = credit_card_invoice_due_date(card, reference_month)
    invoice, created = CreditCardInvoice.objects.get_or_create(
        company=card.company,
        card=card,
        reference_month=reference_month,
        defaults={
            "due_date": due_date,
            "status": credit_card_invoice_status_for_due_date(due_date),
        },
    )
    if not created and invoice.status != CreditCardInvoice.Status.COMPLETED:
        invoice.due_date = due_date
        invoice.status = credit_card_invoice_status_for_due_date(due_date)
        invoice.save(update_fields=["due_date", "status"])
    return invoice


def credit_card_invoice_description(invoice):
    return f"Fatura {invoice.card.name} - {financial_month_label(invoice.reference_month)}"


def sync_credit_card_invoice_movement(invoice):
    invoice = CreditCardInvoice.objects.select_related("card", "card__account").get(
        pk=invoice.pk
    )
    if invoice.status == CreditCardInvoice.Status.COMPLETED:
        return invoice.movement

    if invoice.total_amount <= 0:
        return None

    movement_status = movement_status_for_due_date(invoice.due_date)
    if invoice.movement_id:
        movement = invoice.movement
        if movement.status != FinancialMovement.Status.COMPLETED:
            movement.account = invoice.card.account
            movement.description = credit_card_invoice_description(invoice)
            movement.amount = invoice.total_amount
            movement.movement_date = invoice.due_date
            movement.status = movement_status
            movement.source = CREDIT_CARD_SOURCE
            movement.save(
                update_fields=[
                    "account",
                    "description",
                    "amount",
                    "movement_date",
                    "status",
                    "source",
                ]
            )
        return movement

    movement = FinancialMovement.objects.create(
        company=invoice.company,
        account=invoice.card.account,
        movement_type=FinancialMovement.MovementType.EXPENSE,
        description=credit_card_invoice_description(invoice),
        amount=invoice.total_amount,
        movement_date=invoice.due_date,
        status=movement_status,
        source=CREDIT_CARD_SOURCE,
    )
    invoice.movement = movement
    invoice.save(update_fields=["movement"])
    return movement


def recalculate_credit_card_invoice(invoice):
    total = invoice.purchases.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    invoice.total_amount = money(total)

    if invoice.total_amount <= 0:
        movement = invoice.movement
        invoice.delete()
        if movement and movement.status != FinancialMovement.Status.COMPLETED:
            movement.delete()
        return None

    if invoice.status != CreditCardInvoice.Status.COMPLETED:
        invoice.status = credit_card_invoice_status_for_due_date(invoice.due_date)
    invoice.save(update_fields=["total_amount", "status"])
    sync_credit_card_invoice_movement(invoice)
    return invoice


@transaction.atomic
def create_credit_card(*, company, data):
    account = data["account"]
    ensure_account_belongs_to_company(account, company)

    if FinancialCreditCard.objects.filter(
        company=company,
        account=account,
        name__iexact=data["name"].strip(),
    ).exists():
        raise ValidationError("Ja existe um cartao com este nome nesta conta.")

    return FinancialCreditCard.objects.create(
        company=company,
        account=account,
        name=data["name"].strip(),
        brand=data["brand"],
        last_four_digits=data.get("last_four_digits", ""),
        credit_limit=money(data.get("credit_limit") or 0),
        closing_day=data["closing_day"],
        due_day=data["due_day"],
    )


@transaction.atomic
def create_credit_card_purchase(*, company, data):
    card = data["card"]
    ensure_credit_card_belongs_to_company(card, company)
    category, subcategory = validate_movement_classification(
        company,
        MovementSeries.MovementType.EXPENSE,
        data.get("category"),
        data.get("subcategory"),
    )

    installments = data.get("installments") or 1
    amounts = installment_amounts(data["amount"], installments)
    purchases = []
    invoices = {}

    for index, amount in enumerate(amounts, start=1):
        purchase_date = add_months(data["purchase_date"], index - 1)
        reference_month = credit_card_invoice_reference_month(card, purchase_date)
        invoice = get_or_create_credit_card_invoice(card, reference_month)
        invoices[invoice.id] = invoice
        purchases.append(
            CreditCardPurchase.objects.create(
                company=company,
                card=card,
                invoice=invoice,
                category=category,
                subcategory=subcategory,
                description=data.get("description", ""),
                amount=amount,
                purchase_date=purchase_date,
                installment_number=index,
                installment_total=installments,
            )
        )

    for invoice in invoices.values():
        recalculate_credit_card_invoice(invoice)

    return purchases


@transaction.atomic
def import_santander_credit_card_pdf_movements(
    *,
    company,
    card,
    content,
    auto_classify=True,
):
    ensure_credit_card_belongs_to_company(card, company)
    rows = parse_santander_credit_card_pdf_statement(content)
    imported = []
    skipped = []
    reference_occurrences = defaultdict(int)
    invoices = {}

    for row in rows:
        base_import_reference = build_santander_credit_card_import_reference(row)
        reference_occurrences[base_import_reference] += 1
        occurrence = reference_occurrences[base_import_reference]
        import_reference = (
            base_import_reference
            if occurrence == 1
            else build_santander_credit_card_import_reference(row, occurrence=occurrence)
        )

        if row.signed_amount <= 0:
            skipped.append(import_reference)
            continue

        if CreditCardPurchase.objects.filter(
            company=company,
            card=card,
            import_reference=import_reference,
        ).exists():
            skipped.append(import_reference)
            continue

        category = None
        subcategory = None
        if auto_classify:
            category, subcategory = classify_financial_description(
                company,
                f"{row.description} {row.operation_type}",
                MovementSeries.MovementType.EXPENSE,
            )

        reference_month = credit_card_invoice_reference_month(card, row.purchase_date)
        invoice = get_or_create_credit_card_invoice(card, reference_month)
        invoices[invoice.id] = invoice
        purchase = CreditCardPurchase.objects.create(
            company=company,
            card=card,
            invoice=invoice,
            category=category,
            subcategory=subcategory,
            description=row.description,
            amount=money(abs(row.signed_amount)),
            purchase_date=row.purchase_date,
            installment_number=1,
            installment_total=1,
            import_reference=import_reference,
        )
        imported.append(purchase)

    for invoice in invoices.values():
        recalculate_credit_card_invoice(invoice)

    return {
        "imported": imported,
        "skipped": skipped,
        "total_rows": len(rows),
    }


@transaction.atomic
def delete_credit_card_purchase(*, company, purchase):
    purchase = (
        CreditCardPurchase.objects.select_for_update()
        .select_related("invoice", "invoice__movement", "card")
        .get(pk=purchase.pk)
    )
    if purchase.company_id != company.id:
        raise ValidationError("O gasto selecionado nao pertence a esta empresa.")
    if purchase.invoice.status == CreditCardInvoice.Status.COMPLETED:
        raise ValidationError("Gastos de faturas efetivadas nao podem ser apagados.")
    if (
        purchase.invoice.movement_id
        and purchase.invoice.movement.status == FinancialMovement.Status.COMPLETED
    ):
        raise ValidationError("Gastos de faturas efetivadas nao podem ser apagados.")

    invoice = purchase.invoice
    card_id = purchase.card_id
    purchase.delete()
    recalculate_credit_card_invoice(invoice)
    return card_id


@transaction.atomic
def complete_credit_card_invoice(*, company, invoice):
    invoice = (
        CreditCardInvoice.objects.select_for_update()
        .select_related("card", "card__account", "movement")
        .get(pk=invoice.pk)
    )
    if invoice.company_id != company.id:
        raise ValidationError("A fatura selecionada nao pertence a esta empresa.")
    if invoice.status == CreditCardInvoice.Status.COMPLETED:
        return invoice

    if invoice.total_amount <= 0:
        raise ValidationError("Nao e possivel efetivar uma fatura sem valor.")

    movement = sync_credit_card_invoice_movement(invoice)
    mark_movement_as_completed(movement)
    invoice.refresh_from_db()
    invoice.status = CreditCardInvoice.Status.COMPLETED
    invoice.save(update_fields=["status"])
    return invoice


def sync_credit_card_invoice_after_movement_completion(movement):
    invoice = getattr(movement, "credit_card_invoice", None)
    if invoice is None:
        return
    if movement.status == FinancialMovement.Status.COMPLETED:
        invoice.status = CreditCardInvoice.Status.COMPLETED
    else:
        invoice.status = credit_card_invoice_status_for_due_date(invoice.due_date)
    invoice.save(update_fields=["status"])


def get_credit_card_usage(card):
    open_total = card.invoices.exclude(
        status=CreditCardInvoice.Status.COMPLETED,
    ).aggregate(total=Sum("total_amount"))["total"] or Decimal("0.00")
    open_total = money(open_total)
    return {
        "open_total": open_total,
        "available_limit": money(card.credit_limit - open_total),
    }


def get_credit_card_purchases_for_month(card, month_context):
    return (
        card.purchases.select_related("category", "subcategory", "invoice")
        .filter(
            purchase_date__gte=month_context.start_date,
            purchase_date__lt=month_context.end_date,
        )
        .order_by("-purchase_date", "-id")
    )


def get_credit_card_invoices_for_month(card, month_context):
    return (
        card.invoices.select_related("movement")
        .filter(reference_month=month_context.start_date)
        .order_by("-reference_month", "-id")
    )


def installment_amounts(total, occurrences):
    total = money(total)
    base = money(total / Decimal(occurrences))
    amounts = [base for _ in range(occurrences)]
    amounts[-1] = money(total - sum(amounts[:-1]))
    return amounts


@transaction.atomic
def create_movement_series(*, company, data):
    account = data["account"]
    ensure_account_belongs_to_company(account, company)
    category, subcategory = validate_movement_classification(
        company,
        data["movement_type"],
        data.get("category"),
        data.get("subcategory"),
    )

    kind = data["kind"]
    frequency = data.get("frequency") or MovementSeries.Frequency.MONTHLY
    occurrences = 1
    if kind == MovementSeries.Kind.INSTALLMENT:
        occurrences = data["installments"]

    series = MovementSeries.objects.create(
        company=company,
        account=account,
        category=category,
        subcategory=subcategory,
        kind=kind,
        movement_type=data["movement_type"],
        description=data["description"],
        amount=money(data["amount"]),
        occurrences=occurrences,
        frequency=frequency,
        start_date=data["start_date"],
    )

    if kind == MovementSeries.Kind.FIXED:
        return series, []

    if kind == MovementSeries.Kind.INSTALLMENT:
        amounts = installment_amounts(data["amount"], occurrences)
    else:
        amounts = [money(data["amount"]) for _ in range(occurrences)]

    created_movements = []
    movement_type = (
        FinancialMovement.MovementType.INCOME
        if data["movement_type"] == MovementSeries.MovementType.INCOME
        else FinancialMovement.MovementType.EXPENSE
    )

    for index, amount in enumerate(amounts, start=1):
        movement = FinancialMovement.objects.create(
            company=company,
            account=account,
            category=category,
            subcategory=subcategory,
            series=series,
            movement_type=movement_type,
            description=data["description"],
            amount=amount,
            movement_date=add_frequency(data["start_date"], frequency, index - 1),
            installment_number=index,
            installment_total=occurrences,
        )
        created_movements.append(movement)

    return series, created_movements


@transaction.atomic
def create_transfer(*, company, data):
    from_account = data["from_account"]
    to_account = data["to_account"]
    ensure_account_belongs_to_company(from_account, company)
    ensure_account_belongs_to_company(to_account, company)

    if from_account.id == to_account.id:
        raise ValidationError("Selecione contas diferentes.")

    amount = money(data["amount"])
    transfer = FinancialTransfer.objects.create(
        company=company,
        from_account=from_account,
        to_account=to_account,
        amount=amount,
        description=data.get("description", ""),
        transfer_date=data["transfer_date"],
    )
    description = data.get("description") or "Transferencia entre contas"

    out_movement = FinancialMovement.objects.create(
        company=company,
        account=from_account,
        transfer=transfer,
        movement_type=FinancialMovement.MovementType.TRANSFER_OUT,
        description=description,
        amount=amount,
        movement_date=data["transfer_date"],
    )
    in_movement = FinancialMovement.objects.create(
        company=company,
        account=to_account,
        transfer=transfer,
        movement_type=FinancialMovement.MovementType.TRANSFER_IN,
        description=description,
        amount=amount,
        movement_date=data["transfer_date"],
    )

    return transfer, out_movement, in_movement


@transaction.atomic
def import_santander_portugal_consolidated_statement(
    *,
    company,
    account,
    content,
    update_account_balance_from_statement=False,
    auto_classify=True,
):
    ensure_account_belongs_to_company(account, company)
    rows = parse_santander_portugal_statement(content)
    imported = []
    skipped = []
    reference_occurrences = defaultdict(int)

    for row in rows:
        amount = money(abs(row.signed_amount))
        movement_type = (
            FinancialMovement.MovementType.INCOME
            if row.signed_amount > 0
            else FinancialMovement.MovementType.EXPENSE
        )
        base_import_reference = build_santander_import_reference(row)
        reference_occurrences[base_import_reference] += 1
        occurrence = reference_occurrences[base_import_reference]
        import_reference = (
            base_import_reference
            if occurrence == 1
            else build_santander_import_reference(row, occurrence=occurrence)
        )

        if FinancialMovement.objects.filter(
            company=company,
            account=account,
            import_reference=import_reference,
        ).exists():
            skipped.append(import_reference)
            continue

        category = None
        subcategory = None
        if auto_classify:
            category, subcategory = classify_financial_description(
                company,
                row.description,
                movement_type,
            )

        movement = FinancialMovement.objects.create(
            company=company,
            account=account,
            category=category,
            subcategory=subcategory,
            movement_type=movement_type,
            description=row.description,
            amount=amount,
            movement_date=row.movement_date,
            effective_date=row.movement_date,
            status=FinancialMovement.Status.COMPLETED,
            source=SANTANDER_PT_SOURCE,
            import_reference=import_reference,
        )
        apply_movement_balance(movement)
        imported.append(movement)

    final_statement_balance = next(
        (row.balance for row in reversed(rows) if row.balance is not None),
        None,
    )
    if update_account_balance_from_statement and final_statement_balance is not None:
        account.balance = money(final_statement_balance)
        account.save(update_fields=["balance"])

    return {
        "imported": imported,
        "skipped": skipped,
        "total_rows": len(rows),
        "final_statement_balance": final_statement_balance,
    }
