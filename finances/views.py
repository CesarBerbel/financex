from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.services import can_manage_company, get_current_company

from .forms import (
    CreditCardPurchaseForm,
    FinancialAccountForm,
    FinancialCreditCardForm,
    FinancialCategoryForm,
    FinancialInstitutionForm,
    FinancialSubcategoryForm,
    MovementDeleteForm,
    MovementEditForm,
    MovementForm,
    SantanderCreditCardPDFImportForm,
    SantanderStatementImportForm,
    TransferForm,
)
from .models import CreditCardInvoice, CreditCardPurchase, FinancialAccount, FinancialCreditCard, FinancialMovement
from .services import (
    complete_credit_card_invoice,
    create_credit_card,
    create_credit_card_purchase,
    create_financial_account,
    create_financial_category as create_financial_category_service,
    create_financial_institution,
    create_financial_subcategory as create_financial_subcategory_service,
    create_movement_series,
    create_transfer,
    delete_credit_card_purchase,
    delete_financial_movement,
    ensure_fixed_movements_for_month,
    get_account_month_projection,
    get_account_movements_for_month,
    get_company_credit_cards,
    get_company_movements_for_month,
    get_company_month_classification_summary,
    get_company_month_projection,
    get_financial_month_context,
    get_credit_card_invoices_for_month,
    get_credit_card_purchases_for_month,
    get_credit_card_usage,
    import_santander_credit_card_pdf_movements,
    import_santander_portugal_consolidated_statement,
    mark_movement_as_completed,
    update_financial_movement,
)


def get_company_or_logout(request):
    company = get_current_company(request.user)
    if company is None:
        logout(request)
        return None
    return company


def get_company_account_or_404(company, account_id):
    return get_object_or_404(
        FinancialAccount.objects.select_related("owner", "bank"),
        id=account_id,
        company=company,
        is_active=True,
    )


def get_company_movement_or_404(company, movement_id):
    return get_object_or_404(
        FinancialMovement.objects.select_related("account", "series", "transfer"),
        id=movement_id,
        company=company,
    )


def get_company_credit_card_or_404(company, card_id):
    return get_object_or_404(
        FinancialCreditCard.objects.select_related("account", "account__bank", "account__owner"),
        id=card_id,
        company=company,
        is_active=True,
    )


def get_company_credit_card_purchase_or_404(company, purchase_id):
    return get_object_or_404(
        CreditCardPurchase.objects.select_related("card", "invoice", "invoice__movement"),
        id=purchase_id,
        company=company,
    )


def get_company_credit_card_invoice_or_404(company, invoice_id):
    return get_object_or_404(
        CreditCardInvoice.objects.select_related("card", "card__account", "movement"),
        id=invoice_id,
        company=company,
    )


def get_account_initial(company, account_id):
    if not account_id:
        return None
    try:
        account_id = int(account_id)
    except (TypeError, ValueError):
        return None

    return FinancialAccount.objects.filter(
        id=account_id,
        company=company,
        is_active=True,
    ).first()


def get_credit_card_initial(company, card_id):
    if not card_id:
        return None
    try:
        card_id = int(card_id)
    except (TypeError, ValueError):
        return None

    return FinancialCreditCard.objects.filter(
        id=card_id,
        company=company,
        is_active=True,
    ).first()


@login_required
@require_POST
def complete_movement(request, movement_id):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied

    movement = get_company_movement_or_404(company, movement_id)
    mark_movement_as_completed(movement)
    redirect_url = reverse("finances:account_detail", args=[movement.account_id])
    if request.POST.get("month"):
        redirect_url = f'{redirect_url}?month={request.POST["month"]}'
    return redirect(redirect_url)


@login_required
def dashboard(request):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")

    month_context = get_financial_month_context(request.GET.get("month"))
    ensure_fixed_movements_for_month(company, month_context)
    projection = get_company_month_projection(company, month_context)
    classification_summary = get_company_month_classification_summary(company, month_context)
    accounts = projection["accounts"]
    credit_cards = get_company_credit_cards(company)
    movements = get_company_movements_for_month(company, month_context)[:12]
    can_transfer = len(accounts) > 1

    return render(
        request,
        "finances/dashboard.html",
        {
            "company": company,
            "accounts": accounts,
            "credit_cards": credit_cards,
            "movements": movements,
            "month": month_context,
            "projection": projection,
            "classification_summary": classification_summary,
            "can_manage_company": can_manage_company(request.user, company),
            "can_transfer": can_transfer,
        },
    )


@login_required
def account_detail(request, account_id):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")

    account = get_company_account_or_404(company, account_id)
    month_context = get_financial_month_context(request.GET.get("month"))
    ensure_fixed_movements_for_month(company, month_context, account=account)
    account_projection = get_account_month_projection(account, month_context)
    movements = get_account_movements_for_month(account, month_context)[:50]
    credit_cards = account.credit_cards.filter(is_active=True).order_by("name")
    can_transfer = FinancialAccount.objects.filter(
        company=company,
        is_active=True,
    ).exclude(id=account.id).exists()

    return render(
        request,
        "finances/account_detail.html",
        {
            "company": company,
            "account": account,
            "account_projection": account_projection,
            "movements": movements,
            "credit_cards": credit_cards,
            "month": month_context,
            "can_manage_company": can_manage_company(request.user, company),
            "can_transfer": can_transfer,
        },
    )


@login_required
def create_bank(request):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied

    if request.method == "POST":
        form = FinancialInstitutionForm(request.POST, company=company)
        if form.is_valid():
            create_financial_institution(company=company, data=form.cleaned_data)
            return redirect("finances:create_account")
    else:
        form = FinancialInstitutionForm(company=company)

    return render(
        request,
        "finances/bank_form.html",
        {"company": company, "form": form},
    )


@login_required
def create_category(request):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied

    if request.method == "POST":
        form = FinancialCategoryForm(request.POST, company=company)
        if form.is_valid():
            create_financial_category_service(company=company, data=form.cleaned_data)
            return redirect("finances:dashboard")
    else:
        form = FinancialCategoryForm(company=company)

    return render(
        request,
        "finances/category_form.html",
        {"company": company, "form": form},
    )


@login_required
def create_subcategory(request):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied

    if request.method == "POST":
        form = FinancialSubcategoryForm(request.POST, company=company)
        if form.is_valid():
            create_financial_subcategory_service(company=company, data=form.cleaned_data)
            return redirect("finances:dashboard")
    else:
        form = FinancialSubcategoryForm(company=company)

    return render(
        request,
        "finances/subcategory_form.html",
        {"company": company, "form": form},
    )


@login_required
def create_account(request):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied

    if request.method == "POST":
        form = FinancialAccountForm(request.POST, company=company)
        if form.is_valid():
            create_financial_account(company=company, data=form.cleaned_data)
            return redirect("finances:dashboard")
    else:
        form = FinancialAccountForm(company=company)

    return render(
        request,
        "finances/account_form.html",
        {"company": company, "form": form},
    )


@login_required
def create_credit_card_view(request):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied

    fixed_account_id = request.GET.get("account")
    if request.method == "POST" and request.POST.get("fixed_account"):
        fixed_account_id = request.POST.get("account")
    fixed_account = get_account_initial(company, fixed_account_id)

    if request.method == "POST":
        form = FinancialCreditCardForm(
            request.POST,
            company=company,
            fixed_account=fixed_account,
        )
        if form.is_valid():
            card = create_credit_card(company=company, data=form.cleaned_data)
            return redirect("finances:credit_card_detail", card_id=card.id)
    else:
        initial = {}
        if fixed_account:
            initial["account"] = fixed_account
        form = FinancialCreditCardForm(
            company=company,
            fixed_account=fixed_account,
            initial=initial,
        )

    return render(
        request,
        "finances/credit_card_form.html",
        {"company": company, "form": form, "account": fixed_account},
    )


@login_required
def credit_card_detail(request, card_id):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")

    card = get_company_credit_card_or_404(company, card_id)
    month_context = get_financial_month_context(request.GET.get("month"))
    usage = get_credit_card_usage(card)
    purchases = get_credit_card_purchases_for_month(card, month_context)[:50]
    invoices = get_credit_card_invoices_for_month(card, month_context)

    return render(
        request,
        "finances/credit_card_detail.html",
        {
            "company": company,
            "card": card,
            "usage": usage,
            "purchases": purchases,
            "invoices": invoices,
            "month": month_context,
            "can_manage_company": can_manage_company(request.user, company),
        },
    )


@login_required
def create_credit_card_purchase_view(request):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied

    fixed_card_id = request.GET.get("card")
    if request.method == "POST" and request.POST.get("fixed_card"):
        fixed_card_id = request.POST.get("card")
    fixed_card = get_credit_card_initial(company, fixed_card_id)

    if request.method == "POST":
        form = CreditCardPurchaseForm(request.POST, company=company, fixed_card=fixed_card)
        if form.is_valid():
            purchases = create_credit_card_purchase(company=company, data=form.cleaned_data)
            card = fixed_card or purchases[0].card
            return redirect("finances:credit_card_detail", card_id=card.id)
    else:
        initial = {}
        if fixed_card:
            initial["card"] = fixed_card
        form = CreditCardPurchaseForm(company=company, fixed_card=fixed_card, initial=initial)

    return render(
        request,
        "finances/credit_card_purchase_form.html",
        {"company": company, "form": form, "card": fixed_card},
    )


@login_required
@require_POST
def delete_credit_card_purchase_view(request, purchase_id):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied

    purchase = get_company_credit_card_purchase_or_404(company, purchase_id)
    card_id = delete_credit_card_purchase(company=company, purchase=purchase)
    redirect_url = reverse("finances:credit_card_detail", args=[card_id])
    if request.POST.get("month"):
        redirect_url = f'{redirect_url}?month={request.POST["month"]}'
    return redirect(redirect_url)


@login_required
@require_POST
def complete_credit_card_invoice_view(request, invoice_id):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied

    invoice = get_company_credit_card_invoice_or_404(company, invoice_id)
    invoice = complete_credit_card_invoice(company=company, invoice=invoice)
    redirect_url = reverse("finances:credit_card_detail", args=[invoice.card_id])
    if request.POST.get("month"):
        redirect_url = f'{redirect_url}?month={request.POST["month"]}'
    return redirect(redirect_url)


@login_required
def import_santander_credit_card_statement(request, card_id):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied

    card = get_company_credit_card_or_404(company, card_id)
    result = None

    if request.method == "POST":
        form = SantanderCreditCardPDFImportForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                result = import_santander_credit_card_pdf_movements(
                    company=company,
                    card=card,
                    content=form.cleaned_data["statement_file"],
                    auto_classify=form.cleaned_data["auto_classify"],
                )
            except ValidationError as error:
                form.add_error(None, error)
    else:
        form = SantanderCreditCardPDFImportForm()

    return render(
        request,
        "finances/import_santander_credit_card_form.html",
        {
            "company": company,
            "card": card,
            "form": form,
            "result": result,
        },
    )


@login_required
def edit_movement(request, movement_id):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied

    movement = get_company_movement_or_404(company, movement_id)
    if movement.transfer_id:
        raise PermissionDenied
    if movement.source == "credit_card":
        raise PermissionDenied

    if request.method == "POST":
        form = MovementEditForm(request.POST, company=company, movement=movement)
        if form.is_valid():
            movement = update_financial_movement(
                company=company,
                movement=movement,
                data=form.cleaned_data,
            )
            return redirect("finances:account_detail", account_id=movement.account_id)
    else:
        form = MovementEditForm(company=company, movement=movement)

    return render(
        request,
        "finances/movement_edit_form.html",
        {"company": company, "form": form, "movement": movement},
    )


@login_required
def delete_movement(request, movement_id):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied

    movement = get_company_movement_or_404(company, movement_id)
    if movement.status == FinancialMovement.Status.COMPLETED or movement.transfer_id:
        raise PermissionDenied
    if movement.source == "credit_card":
        raise PermissionDenied

    if request.method == "POST":
        form = MovementDeleteForm(request.POST, company=company, movement=movement)
        if form.is_valid():
            account_id = delete_financial_movement(
                company=company,
                movement=movement,
                scope=form.cleaned_data["scope"],
            )
            return redirect("finances:account_detail", account_id=account_id)
    else:
        form = MovementDeleteForm(company=company, movement=movement)

    return render(
        request,
        "finances/movement_delete_form.html",
        {"company": company, "form": form, "movement": movement},
    )


@login_required
def create_movement(request):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied

    fixed_account_id = request.GET.get("account")
    if request.method == "POST" and request.POST.get("fixed_account"):
        fixed_account_id = request.POST.get("account")
    fixed_account = get_account_initial(company, fixed_account_id)

    if request.method == "POST":
        form = MovementForm(request.POST, company=company, fixed_account=fixed_account)
        if form.is_valid():
            create_movement_series(company=company, data=form.cleaned_data)
            if fixed_account:
                return redirect("finances:account_detail", account_id=fixed_account.id)
            return redirect("finances:dashboard")
    else:
        initial = {}
        if fixed_account:
            initial["account"] = fixed_account
        form = MovementForm(company=company, fixed_account=fixed_account, initial=initial)

    return render(
        request,
        "finances/movement_form.html",
        {"company": company, "form": form, "account": fixed_account},
    )


@login_required
def create_transfer_view(request):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied
    if FinancialAccount.objects.filter(company=company, is_active=True).count() < 2:
        return redirect("finances:dashboard")

    if request.method == "POST":
        form = TransferForm(request.POST, company=company)
        if form.is_valid():
            create_transfer(company=company, data=form.cleaned_data)
            return redirect("finances:dashboard")
    else:
        initial = {}
        from_account = get_account_initial(company, request.GET.get("from_account"))
        if from_account:
            initial["from_account"] = from_account
        form = TransferForm(company=company, initial=initial)

    return render(
        request,
        "finances/transfer_form.html",
        {"company": company, "form": form},
    )


@login_required
def import_santander_statement(request, account_id):
    company = get_company_or_logout(request)
    if company is None:
        return redirect("accounts:login")
    if not can_manage_company(request.user, company):
        raise PermissionDenied

    account = get_company_account_or_404(company, account_id)
    result = None

    if request.method == "POST":
        form = SantanderStatementImportForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                result = import_santander_portugal_consolidated_statement(
                    company=company,
                    account=account,
                    content=form.cleaned_data["statement_file"],
                    auto_classify=form.cleaned_data["auto_classify"],
                    update_account_balance_from_statement=form.cleaned_data[
                        "update_account_balance_from_statement"
                    ],
                )
            except ValidationError as error:
                form.add_error(None, error)
    else:
        form = SantanderStatementImportForm()

    return render(
        request,
        "finances/import_santander_form.html",
        {
            "company": company,
            "account": account,
            "form": form,
            "result": result,
        },
    )
