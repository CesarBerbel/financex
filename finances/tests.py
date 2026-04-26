from datetime import date
from decimal import Decimal
from io import StringIO
from unittest.mock import patch
import zlib

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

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
from .services import (
    complete_credit_card_invoice,
    create_credit_card_purchase,
    extract_business_lookup_term,
    get_company_month_projection,
    get_financial_month_context,
    import_santander_credit_card_pdf_movements,
    import_santander_portugal_consolidated_statement,
    mark_movement_as_completed,
    update_overdue_financial_movements,
)


class FinanceTests(TestCase):
    def setUp(self):
        self.company = User.objects.create_user(
            email="empresa@financeiro.pt",
            password=None,
            nif="500300001",
            company_name="Financeiro Lda",
        )
        self.owner = User.objects.create_person(
            email="dono@financeiro.pt",
            nif="200300001",
            full_name="Dono Financeiro",
        )
        self.owner.set_password("senha-forte-123")
        self.owner.save(update_fields=["password"])
        CompanyMembership.objects.create(
            company=self.company,
            person=self.owner,
            role=CompanyMembership.Role.OWNER,
        )
        self.employee = User.objects.create_person(
            email="funcionario@financeiro.pt",
            nif="200300002",
            full_name="Funcionario Financeiro",
        )
        self.employee.set_password("senha-forte-123")
        self.employee.save(update_fields=["password"])
        CompanyMembership.objects.create(
            company=self.company,
            person=self.employee,
            role=CompanyMembership.Role.EMPLOYEE,
        )

    def create_bank(self, name="Santander"):
        bank, _ = FinancialInstitution.objects.get_or_create(
            company=self.company,
            name=name,
        )
        return bank

    def create_account(self, *, owner=None, bank_name="Santander", **kwargs):
        bank = kwargs.pop("bank", self.create_bank(bank_name))
        return FinancialAccount.objects.create(
            company=self.company,
            owner=owner or self.company,
            bank=bank,
            name=bank.name,
            **kwargs,
        )

    def create_credit_card(self, *, account=None, name="Cartao Empresa", **kwargs):
        return FinancialCreditCard.objects.create(
            company=self.company,
            account=account or self.create_account(bank_name="Conta Cartao"),
            name=name,
            brand=kwargs.pop("brand", FinancialCreditCard.Brand.VISA),
            credit_limit=kwargs.pop("credit_limit", Decimal("1000.00")),
            closing_day=kwargs.pop("closing_day", 20),
            due_day=kwargs.pop("due_day", 25),
            **kwargs,
        )

    def santander_card_pdf(self, tokens):
        payload = b" ".join(
            f"({token}) Tj".encode("latin-1")
            for token in tokens
        )
        return b"%PDF-1.5\nstream\n" + zlib.compress(payload) + b"\nendstream\n%%EOF"

    def test_business_lookup_term_accepts_card_descriptions_with_hyphen(self):
        self.assertEqual(
            extract_business_lookup_term("COMPRA TPA*5812 BCM - BRICOLAGE, S.A COIMBRA"),
            "BCM - BRICOLAGE S.A COIMBRA",
        )

    def test_owner_can_create_accounts_for_company_and_person(self):
        banco_empresa = self.create_bank("Banco Empresa")
        carteira_funcionario = self.create_bank("Carteira Funcionario")
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:create_account"),
            {
                "owner": self.company.id,
                "bank": banco_empresa.id,
                "account_type": FinancialAccount.AccountType.BANK,
                "iban": "PT50000000000000000000000",
                "initial_balance": "100.00",
            },
        )
        self.assertRedirects(response, reverse("finances:dashboard"))

        response = self.client.post(
            reverse("finances:create_account"),
            {
                "owner": self.employee.id,
                "bank": carteira_funcionario.id,
                "account_type": FinancialAccount.AccountType.WALLET,
                "initial_balance": "25.50",
            },
        )
        self.assertRedirects(response, reverse("finances:dashboard"))

        self.assertEqual(FinancialAccount.objects.count(), 2)
        self.assertEqual(
            FinancialAccount.objects.get(bank=banco_empresa).balance,
            Decimal("100.00"),
        )

    def test_owner_cannot_create_two_accounts_for_same_bank_and_owner(self):
        bank = self.create_bank("Santander")
        self.create_account(owner=self.company, bank=bank)
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:create_account"),
            {
                "owner": self.company.id,
                "bank": bank.id,
                "account_type": FinancialAccount.AccountType.BANK,
                "initial_balance": "0.00",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Este titular ja tem uma conta para este banco.")
        self.assertEqual(FinancialAccount.objects.count(), 1)

    def test_owner_can_create_credit_card_linked_to_account(self):
        account = self.create_account(bank_name="Conta Principal")
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:create_credit_card"),
            {
                "account": account.id,
                "name": "Visa Empresa",
                "brand": FinancialCreditCard.Brand.VISA,
                "last_four_digits": "1234",
                "credit_limit": "2500.00",
                "closing_day": "20",
                "due_day": "5",
            },
        )

        card = FinancialCreditCard.objects.get()
        self.assertRedirects(response, reverse("finances:credit_card_detail", args=[card.id]))
        self.assertEqual(card.account, account)
        self.assertEqual(card.credit_limit, Decimal("2500.00"))

        response = self.client.get(reverse("finances:dashboard"))
        self.assertContains(response, "Cartoes de credito")
        self.assertContains(response, "Visa Empresa")
        self.assertContains(response, reverse("finances:import_santander_credit_card", args=[card.id]))

    def test_credit_card_purchase_creates_invoice_and_account_movement(self):
        account = self.create_account(bank_name="Conta Principal", balance=Decimal("1000.00"))
        card = self.create_credit_card(account=account, closing_day=20, due_day=5)
        category = FinancialCategory.objects.create(
            company=self.company,
            movement_type=MovementSeries.MovementType.EXPENSE,
            name="Alimentacao",
        )

        purchases = create_credit_card_purchase(
            company=self.company,
            data={
                "card": card,
                "category": category,
                "subcategory": None,
                "description": "Mercado",
                "amount": Decimal("120.00"),
                "purchase_date": date(2026, 4, 21),
                "installments": 2,
            },
        )

        self.assertEqual(len(purchases), 2)
        self.assertEqual(CreditCardPurchase.objects.count(), 2)
        self.assertEqual(CreditCardInvoice.objects.count(), 2)
        self.assertTrue(
            CreditCardInvoice.objects.filter(
                reference_month=date(2026, 5, 1),
                due_date=date(2026, 6, 5),
                total_amount=Decimal("60.00"),
            ).exists()
        )
        self.assertEqual(
            FinancialMovement.objects.filter(source="credit_card").count(),
            2,
        )

        june_projection = get_company_month_projection(
            self.company,
            get_financial_month_context("2026-06"),
        )["accounts"][0]
        self.assertEqual(june_projection["predicted_balance"], Decimal("940.00"))

    def test_credit_card_invoice_payment_updates_account_balance(self):
        account = self.create_account(bank_name="Conta Principal", balance=Decimal("1000.00"))
        card = self.create_credit_card(account=account)
        create_credit_card_purchase(
            company=self.company,
            data={
                "card": card,
                "category": None,
                "subcategory": None,
                "description": "Hotel",
                "amount": Decimal("200.00"),
                "purchase_date": date(2026, 4, 10),
                "installments": 1,
            },
        )
        invoice = CreditCardInvoice.objects.get()

        complete_credit_card_invoice(company=self.company, invoice=invoice)

        account.refresh_from_db()
        invoice.refresh_from_db()
        self.assertEqual(account.balance, Decimal("800.00"))
        self.assertEqual(invoice.status, CreditCardInvoice.Status.COMPLETED)
        self.assertEqual(invoice.movement.status, FinancialMovement.Status.COMPLETED)

    def test_import_santander_credit_card_pdf_creates_purchases_and_skips_duplicates(self):
        account = self.create_account(bank_name="Conta Principal")
        card = self.create_credit_card(account=account, closing_day=20, due_day=5)
        category = FinancialCategory.objects.create(
            company=self.company,
            movement_type=MovementSeries.MovementType.EXPENSE,
            name="Saude",
        )
        subcategory = FinancialSubcategory.objects.create(
            company=self.company,
            category=category,
            name="Farmacia",
        )
        pdf = self.santander_card_pdf(
            [
                "Data da Operacao",
                "Tipo",
                "Descritivo",
                "Extrato",
                "Tipo de operacao",
                "Valor",
                "15/04/2026",
                "Debito",
                "COMPRA TPA*5812 FARMACIA",
                "BAIRRO COIMBRA",
                "Abril",
                "Saude E Bem Estar",
                "29,64  EUR",
            ]
        )

        first_result = import_santander_credit_card_pdf_movements(
            company=self.company,
            card=card,
            content=pdf,
        )
        second_result = import_santander_credit_card_pdf_movements(
            company=self.company,
            card=card,
            content=pdf,
        )

        self.assertEqual(len(first_result["imported"]), 1)
        self.assertEqual(len(second_result["imported"]), 0)
        self.assertEqual(len(second_result["skipped"]), 1)
        purchase = CreditCardPurchase.objects.get()
        self.assertEqual(purchase.description, "COMPRA TPA*5812 FARMACIA BAIRRO COIMBRA")
        self.assertEqual(purchase.amount, Decimal("29.64"))
        self.assertEqual(purchase.category, category)
        self.assertEqual(purchase.subcategory, subcategory)
        self.assertEqual(purchase.invoice.reference_month, date(2026, 4, 1))
        self.assertEqual(purchase.invoice.total_amount, Decimal("29.64"))
        self.assertEqual(
            FinancialMovement.objects.get(source="credit_card").amount,
            Decimal("29.64"),
        )

    def test_owner_can_import_santander_credit_card_pdf_from_card_page(self):
        card = self.create_credit_card()
        statement = SimpleUploadedFile(
            "movimentos-cartao.pdf",
            self.santander_card_pdf(
                [
                    "Data da Operacao",
                    "Tipo",
                    "Descritivo",
                    "Extrato",
                    "Tipo de operacao",
                    "Valor",
                    "26/04/2026",
                    "Debito",
                    "COMPRA TPA*5812 PAPA",
                    "RESTAURANTE COIMBRA",
                    "Abril",
                    "Rest E Similares",
                    "49,00  EUR",
                ]
            ),
            content_type="application/pdf",
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:import_santander_credit_card", args=[card.id]),
            {"statement_file": statement, "auto_classify": "on"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Resultado da importacao")
        self.assertContains(response, "Gastos importados")
        self.assertEqual(CreditCardPurchase.objects.count(), 1)

    def test_owner_can_create_bank_registration(self):
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:create_bank"),
            {"name": "ActivoBank"},
        )

        self.assertRedirects(response, reverse("finances:create_account"))
        self.assertTrue(
            FinancialInstitution.objects.filter(
                company=self.company,
                name="ActivoBank",
            ).exists()
        )

    def test_owner_can_create_financial_category(self):
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        category_response = self.client.post(
            reverse("finances:create_category"),
            {
                "movement_type": MovementSeries.MovementType.INCOME,
                "name": "Vendas",
            },
        )

        self.assertRedirects(category_response, reverse("finances:dashboard"))
        self.assertTrue(
            FinancialCategory.objects.filter(
                company=self.company,
                movement_type=MovementSeries.MovementType.INCOME,
                name="Vendas",
            ).exists()
        )

    def test_owner_can_create_financial_subcategory(self):
        category = FinancialCategory.objects.create(
            company=self.company,
            movement_type=MovementSeries.MovementType.INCOME,
            name="Vendas",
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:create_subcategory"),
            {
                "category": category.id,
                "name": "Online",
            },
        )

        self.assertRedirects(response, reverse("finances:dashboard"))
        self.assertTrue(
            FinancialSubcategory.objects.filter(
                company=self.company,
                category=category,
                name="Online",
            ).exists()
        )

    def test_movement_can_use_category_and_subcategory_in_month_summary(self):
        account = self.create_account(bank_name="Conta Principal")
        category = FinancialCategory.objects.create(
            company=self.company,
            movement_type=MovementSeries.MovementType.INCOME,
            name="Vendas",
        )
        subcategory = FinancialSubcategory.objects.create(
            company=self.company,
            category=category,
            name="Online",
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:create_movement"),
            {
                "account": account.id,
                "kind": MovementSeries.Kind.SINGLE,
                "movement_type": MovementSeries.MovementType.INCOME,
                "category": category.id,
                "subcategory": subcategory.id,
                "description": "Venda classificada",
                "amount": "75.00",
                "start_date": "2026-04-25",
            },
        )

        self.assertRedirects(response, reverse("finances:dashboard"))
        movement = FinancialMovement.objects.get(description="Venda classificada")
        self.assertEqual(movement.category, category)
        self.assertEqual(movement.subcategory, subcategory)
        self.assertEqual(movement.series.category, category)
        self.assertEqual(movement.series.subcategory, subcategory)

        response = self.client.get(f'{reverse("finances:dashboard")}?month=2026-04')

        self.assertContains(response, "Por categoria")
        self.assertContains(response, "Por subcategoria")
        self.assertContains(response, "Vendas")
        self.assertContains(response, "Online")
        self.assertContains(response, "75,00")

        response = self.client.get(
            f'{reverse("finances:account_detail", args=[account.id])}?month=2026-04'
        )

        self.assertContains(response, "Vendas")
        self.assertContains(response, "Online")

    def test_movement_rejects_category_from_another_transaction_type(self):
        account = self.create_account(bank_name="Conta Principal")
        category = FinancialCategory.objects.create(
            company=self.company,
            movement_type=MovementSeries.MovementType.EXPENSE,
            name="Fornecedores",
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:create_movement"),
            {
                "account": account.id,
                "kind": MovementSeries.Kind.SINGLE,
                "movement_type": MovementSeries.MovementType.INCOME,
                "category": category.id,
                "description": "Venda com categoria errada",
                "amount": "75.00",
                "start_date": "2026-04-25",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "A categoria selecionada nao pertence ao tipo desta transacao.",
        )
        self.assertFalse(
            FinancialMovement.objects.filter(description="Venda com categoria errada").exists()
        )

    def test_fixed_movement_inherits_category(self):
        account = self.create_account(bank_name="Conta Principal")
        category = FinancialCategory.objects.create(
            company=self.company,
            movement_type=MovementSeries.MovementType.EXPENSE,
            name="Assinaturas",
        )
        subcategory = FinancialSubcategory.objects.create(
            company=self.company,
            category=category,
            name="Software",
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:create_movement"),
            {
                "account": account.id,
                "kind": MovementSeries.Kind.FIXED,
                "movement_type": MovementSeries.MovementType.EXPENSE,
                "category": category.id,
                "subcategory": subcategory.id,
                "description": "Software mensal",
                "amount": "20.00",
                "start_date": "2026-04-25",
            },
        )
        self.assertRedirects(
            response,
            reverse("finances:dashboard"),
            fetch_redirect_response=False,
        )

        self.client.get(f'{reverse("finances:dashboard")}?month=2026-04')
        movement = FinancialMovement.objects.get(description="Software mensal")

        self.assertEqual(movement.category, category)
        self.assertEqual(movement.subcategory, subcategory)

    def test_single_income_creates_pending_movement_without_updating_balance(self):
        account = self.create_account(bank_name="Conta Principal", balance=Decimal("100.00"))
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:create_movement"),
            {
                "account": account.id,
                "kind": MovementSeries.Kind.SINGLE,
                "movement_type": MovementSeries.MovementType.INCOME,
                "description": "Venda",
                "amount": "50.00",
                "start_date": "2026-04-25",
            },
        )

        self.assertRedirects(response, reverse("finances:dashboard"))
        account.refresh_from_db()
        movement = FinancialMovement.objects.get()
        self.assertEqual(account.balance, Decimal("100.00"))
        self.assertEqual(FinancialMovement.objects.count(), 1)
        self.assertEqual(movement.status, FinancialMovement.Status.PENDING)

    def test_account_prefilled_movement_form_hides_account_and_allows_empty_description(self):
        account = self.create_account(bank_name="Conta Principal", balance=Decimal("100.00"))
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.get(f'{reverse("finances:create_movement")}?account={account.id}')

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "<label for=\"id_account\">Conta:</label>", html=True)
        self.assertContains(response, f'name="account" value="{account.id}"', html=False)

        response = self.client.post(
            reverse("finances:create_movement"),
            {
                "account": account.id,
                "fixed_account": "1",
                "kind": MovementSeries.Kind.SINGLE,
                "movement_type": MovementSeries.MovementType.INCOME,
                "description": "",
                "amount": "50.00",
                "start_date": "2026-04-25",
            },
        )

        self.assertRedirects(response, reverse("finances:account_detail", args=[account.id]))
        self.assertEqual(FinancialMovement.objects.get().description, "")

    def test_movement_form_uses_frequency_field_without_fixed_repetitions(self):
        self.create_account(bank_name="Conta Principal")
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.get(reverse("finances:create_movement"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-frequency-field")
        self.assertContains(response, "Frequencia")
        self.assertNotContains(response, "Repeticoes")
        self.assertNotContains(response, "fixed_occurrences")

    def test_installment_expense_creates_pending_installments_without_updating_balance(self):
        account = self.create_account(bank_name="Conta Principal", balance=Decimal("300.00"))
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:create_movement"),
            {
                "account": account.id,
                "kind": MovementSeries.Kind.INSTALLMENT,
                "movement_type": MovementSeries.MovementType.EXPENSE,
                "description": "Computador",
                "amount": "100.00",
                "start_date": "2026-04-25",
                "installments": "3",
            },
        )

        self.assertRedirects(response, reverse("finances:dashboard"))
        account.refresh_from_db()
        self.assertEqual(account.balance, Decimal("300.00"))
        self.assertEqual(FinancialMovement.objects.count(), 3)
        self.assertEqual(
            FinancialMovement.objects.filter(status=FinancialMovement.Status.PENDING).count(),
            3,
        )
        response = self.client.get(
            f'{reverse("finances:account_detail", args=[account.id])}?month=2026-05'
        )
        self.assertContains(response, "2/3")

    def test_installment_frequency_creates_installments_on_selected_cadence(self):
        account = self.create_account(bank_name="Conta Principal")
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:create_movement"),
            {
                "account": account.id,
                "kind": MovementSeries.Kind.INSTALLMENT,
                "movement_type": MovementSeries.MovementType.EXPENSE,
                "description": "Plano semanal",
                "amount": "90.00",
                "start_date": "2026-04-07",
                "installments": "3",
                "frequency": MovementSeries.Frequency.WEEKLY,
            },
        )

        self.assertRedirects(response, reverse("finances:dashboard"))
        self.assertEqual(
            list(
                FinancialMovement.objects.order_by("installment_number").values_list(
                    "movement_date",
                    flat=True,
                )
            ),
            [date(2026, 4, 7), date(2026, 4, 14), date(2026, 4, 21)],
        )

    def test_fixed_movement_is_generated_for_accessed_month_without_duplicates(self):
        account = self.create_account(bank_name="Conta Principal")
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:create_movement"),
            {
                "account": account.id,
                "kind": MovementSeries.Kind.FIXED,
                "movement_type": MovementSeries.MovementType.INCOME,
                "description": "Mensalidade",
                "amount": "10.00",
                "start_date": "2026-04-25",
            },
        )

        self.assertRedirects(
            response,
            reverse("finances:dashboard"),
            fetch_redirect_response=False,
        )
        account.refresh_from_db()
        self.assertEqual(account.balance, Decimal("0.00"))
        self.assertEqual(FinancialMovement.objects.count(), 0)

        april_response = self.client.get(f'{reverse("finances:dashboard")}?month=2026-04')

        self.assertEqual(april_response.status_code, 200)
        self.assertContains(april_response, "Mensalidade")
        self.assertContains(april_response, "Fixa")
        self.assertEqual(FinancialMovement.objects.count(), 1)
        self.assertEqual(FinancialMovement.objects.get().movement_date, date(2026, 4, 25))

        self.client.get(f'{reverse("finances:dashboard")}?month=2026-05')
        self.client.get(f'{reverse("finances:dashboard")}?month=2026-05')

        self.assertEqual(FinancialMovement.objects.count(), 2)
        may_movement = FinancialMovement.objects.get(movement_date=date(2026, 5, 25))
        self.assertEqual(may_movement.description, "Mensalidade")
        self.assertEqual(may_movement.amount, Decimal("10.00"))

        may_movement.status = FinancialMovement.Status.COMPLETED
        may_movement.effective_date = date(2026, 6, 1)
        may_movement.save(update_fields=["status", "effective_date"])

        self.client.get(f'{reverse("finances:dashboard")}?month=2026-05')

        self.assertEqual(
            FinancialMovement.objects.filter(movement_date__month=5).count(),
            1,
        )
        self.assertEqual(
            FinancialMovement.objects.filter(series__kind=MovementSeries.Kind.FIXED).count(),
            2,
        )

        self.client.get(
            f'{reverse("finances:account_detail", args=[account.id])}?month=2026-06'
        )

        self.assertEqual(
            FinancialMovement.objects.filter(series__kind=MovementSeries.Kind.FIXED).count(),
            3,
        )
        self.assertTrue(
            FinancialMovement.objects.filter(movement_date=date(2026, 6, 25)).exists()
        )

    def test_fixed_daily_frequency_generates_all_due_dates_for_accessed_month(self):
        account = self.create_account(bank_name="Conta Principal")
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:create_movement"),
            {
                "account": account.id,
                "kind": MovementSeries.Kind.FIXED,
                "movement_type": MovementSeries.MovementType.EXPENSE,
                "description": "Taxa diaria",
                "amount": "2.00",
                "start_date": "2026-04-29",
                "frequency": MovementSeries.Frequency.DAILY,
            },
        )

        self.assertRedirects(
            response,
            reverse("finances:dashboard"),
            fetch_redirect_response=False,
        )
        self.client.get(f'{reverse("finances:dashboard")}?month=2026-04')
        self.client.get(f'{reverse("finances:dashboard")}?month=2026-04')

        self.assertEqual(
            list(
                FinancialMovement.objects.order_by("movement_date").values_list(
                    "movement_date",
                    flat=True,
                )
            ),
            [date(2026, 4, 29), date(2026, 4, 30)],
        )

    def test_transfer_between_accounts_creates_pending_movements_without_updating_balances(self):
        source = self.create_account(bank_name="Origem", balance=Decimal("100.00"))
        target = self.create_account(
            owner=self.employee,
            bank_name="Destino",
            balance=Decimal("10.00"),
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:create_transfer"),
            {
                "from_account": source.id,
                "to_account": target.id,
                "amount": "35.25",
                "description": "Adiantamento",
                "transfer_date": "2026-04-25",
            },
        )

        self.assertRedirects(response, reverse("finances:dashboard"))
        source.refresh_from_db()
        target.refresh_from_db()
        self.assertEqual(source.balance, Decimal("100.00"))
        self.assertEqual(target.balance, Decimal("10.00"))
        self.assertEqual(FinancialTransfer.objects.count(), 1)
        self.assertEqual(FinancialMovement.objects.count(), 2)
        self.assertEqual(
            FinancialMovement.objects.filter(status=FinancialMovement.Status.PENDING).count(),
            2,
        )

    def test_transfer_is_shown_once_on_dashboard_and_per_account_on_details(self):
        source = self.create_account(bank_name="Conta A", balance=Decimal("100.00"))
        target = self.create_account(
            owner=self.employee,
            bank_name="Conta B",
            balance=Decimal("10.00"),
        )
        transfer = FinancialTransfer.objects.create(
            company=self.company,
            from_account=source,
            to_account=target,
            amount=Decimal("30.00"),
            transfer_date=date(2026, 4, 25),
        )
        FinancialMovement.objects.create(
            company=self.company,
            account=source,
            transfer=transfer,
            movement_type=FinancialMovement.MovementType.TRANSFER_OUT,
            description="Transferencia",
            amount=Decimal("30.00"),
            movement_date=date(2026, 4, 25),
        )
        FinancialMovement.objects.create(
            company=self.company,
            account=target,
            transfer=transfer,
            movement_type=FinancialMovement.MovementType.TRANSFER_IN,
            description="Transferencia",
            amount=Decimal("30.00"),
            movement_date=date(2026, 4, 25),
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        dashboard_response = self.client.get(f'{reverse("finances:dashboard")}?month=2026-04')
        source_response = self.client.get(
            f'{reverse("finances:account_detail", args=[source.id])}?month=2026-04'
        )
        target_response = self.client.get(
            f'{reverse("finances:account_detail", args=[target.id])}?month=2026-04'
        )

        transfer_description = (
            "Transferencia: saida de Conta A - Financeiro Lda para "
            "Conta B - Funcionario Financeiro"
        )
        self.assertContains(dashboard_response, transfer_description, count=1)
        self.assertContains(dashboard_response, "30,00")
        self.assertNotContains(dashboard_response, "-30,00")
        self.assertContains(source_response, transfer_description, count=1)
        self.assertContains(source_response, "-30,00")
        self.assertContains(target_response, transfer_description, count=1)
        self.assertContains(target_response, "30,00")

    def test_transfer_account_choices_show_bank_and_owner(self):
        bank = self.create_bank("Santander")
        self.create_account(owner=self.company, bank=bank, balance=Decimal("100.00"))
        self.create_account(owner=self.employee, bank=bank, balance=Decimal("10.00"))
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.get(reverse("finances:create_transfer"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Santander - Financeiro Lda (EUR)")
        self.assertContains(response, "Santander - Funcionario Financeiro (EUR)")

    def test_company_month_projection_calculates_initial_current_and_predicted_balances(self):
        account = self.create_account(bank_name="Conta Principal", balance=Decimal("140.00"))
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.INCOME,
            description="Venda abril",
            amount=Decimal("50.00"),
            movement_date=date(2026, 4, 5),
            status=FinancialMovement.Status.COMPLETED,
        )
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Despesa abril",
            amount=Decimal("20.00"),
            movement_date=date(2026, 4, 12),
            status=FinancialMovement.Status.COMPLETED,
        )
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Pendente abril",
            amount=Decimal("30.00"),
            movement_date=date(2026, 4, 20),
            status=FinancialMovement.Status.PENDING,
        )
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.INCOME,
            description="Venda maio",
            amount=Decimal("10.00"),
            movement_date=date(2026, 5, 2),
            status=FinancialMovement.Status.COMPLETED,
        )

        month = get_financial_month_context("2026-04")
        projection = get_company_month_projection(self.company, month)
        account_projection = projection["accounts"][0]

        self.assertEqual(account_projection["initial_balance"], Decimal("100.00"))
        self.assertEqual(account_projection["current_balance"], Decimal("130.00"))
        self.assertEqual(account_projection["predicted_balance"], Decimal("100.00"))
        self.assertEqual(projection["totals"]["initial_balance"], Decimal("100.00"))
        self.assertEqual(projection["totals"]["current_balance"], Decimal("130.00"))
        self.assertEqual(projection["totals"]["predicted_balance"], Decimal("100.00"))
        self.assertEqual(projection["totals"]["pending_count"], 1)

    def test_past_month_projection_uses_previous_month_current_balance(self):
        account = self.create_account(bank_name="Conta Principal", balance=Decimal("170.00"))
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.INCOME,
            description="Venda marco",
            amount=Decimal("20.00"),
            movement_date=date(2026, 3, 10),
            status=FinancialMovement.Status.COMPLETED,
        )
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.INCOME,
            description="Venda abril",
            amount=Decimal("70.00"),
            movement_date=date(2026, 4, 5),
            status=FinancialMovement.Status.COMPLETED,
        )
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Despesa abril",
            amount=Decimal("20.00"),
            movement_date=date(2026, 4, 12),
            status=FinancialMovement.Status.COMPLETED,
        )
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Pendente abril",
            amount=Decimal("15.00"),
            movement_date=date(2026, 4, 20),
            status=FinancialMovement.Status.PENDING,
        )

        march_projection = get_company_month_projection(
            self.company,
            get_financial_month_context("2026-03"),
        )["accounts"][0]
        april_projection = get_company_month_projection(
            self.company,
            get_financial_month_context("2026-04"),
        )["accounts"][0]

        self.assertEqual(march_projection["current_balance"], Decimal("120.00"))
        self.assertEqual(april_projection["initial_balance"], Decimal("120.00"))
        self.assertEqual(april_projection["current_balance"], Decimal("170.00"))
        self.assertEqual(april_projection["predicted_balance"], Decimal("155.00"))

    def test_future_month_projection_initial_balance_uses_previous_predicted_balance(self):
        account = self.create_account(bank_name="Conta Principal", balance=Decimal("1100.00"))
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Despesa julho",
            amount=Decimal("64.00"),
            movement_date=date(2026, 7, 10),
            status=FinancialMovement.Status.PENDING,
        )

        with patch("finances.services.timezone.localdate", return_value=date(2026, 4, 26)):
            july_projection = get_company_month_projection(
                self.company,
                get_financial_month_context("2026-07"),
            )["accounts"][0]
            august_projection = get_company_month_projection(
                self.company,
                get_financial_month_context("2026-08"),
            )["accounts"][0]

        self.assertEqual(july_projection["initial_balance"], Decimal("1100.00"))
        self.assertEqual(july_projection["predicted_balance"], Decimal("1036.00"))
        self.assertEqual(august_projection["initial_balance"], Decimal("1036.00"))
        self.assertEqual(august_projection["current_balance"], Decimal("1036.00"))
        self.assertEqual(august_projection["predicted_balance"], Decimal("1036.00"))

    def test_finance_dashboard_filters_by_selected_month_and_shows_projection(self):
        account = self.create_account(bank_name="Conta Principal", balance=Decimal("140.00"))
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.INCOME,
            description="Venda abril",
            amount=Decimal("50.00"),
            movement_date=date(2026, 4, 5),
            status=FinancialMovement.Status.COMPLETED,
        )
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.INCOME,
            description="Venda maio",
            amount=Decimal("10.00"),
            movement_date=date(2026, 5, 2),
            status=FinancialMovement.Status.COMPLETED,
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.get(f'{reverse("finances:dashboard")}?month=2026-04')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Abril / 2026")
        self.assertContains(response, "Saldo inicial")
        self.assertContains(response, "130,00")
        self.assertNotContains(response, "130,00 EUR")
        self.assertContains(response, "Venda abril")
        self.assertNotContains(response, "Venda maio")
        self.assertContains(response, "month=2026-03")
        self.assertContains(response, "month=2026-05")

    def test_finance_dashboard_uses_effective_date_for_month_filter(self):
        account = self.create_account(bank_name="Conta Principal", balance=Decimal("100.00"))
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.INCOME,
            description="Vencida abril efetivada maio",
            amount=Decimal("50.00"),
            movement_date=date(2026, 4, 25),
            effective_date=date(2026, 5, 2),
            status=FinancialMovement.Status.COMPLETED,
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        april_response = self.client.get(f'{reverse("finances:dashboard")}?month=2026-04')
        may_response = self.client.get(f'{reverse("finances:dashboard")}?month=2026-05')

        self.assertNotContains(april_response, "Vencida abril efetivada maio")
        self.assertContains(may_response, "Vencida abril efetivada maio")
        self.assertContains(may_response, "02/05/2026")

    def test_mark_movement_as_completed_updates_status_and_balance(self):
        account = self.create_account(bank_name="Conta Principal", balance=Decimal("100.00"))
        movement = FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Conta de luz",
            amount=Decimal("25.50"),
            movement_date=date(2026, 4, 25),
        )

        mark_movement_as_completed(movement)

        account.refresh_from_db()
        movement.refresh_from_db()
        self.assertEqual(movement.status, FinancialMovement.Status.COMPLETED)
        self.assertIsNotNone(movement.effective_date)
        self.assertEqual(account.balance, Decimal("74.50"))

        mark_movement_as_completed(movement)

        account.refresh_from_db()
        self.assertEqual(account.balance, Decimal("74.50"))

    def test_mark_transfer_movement_as_completed_updates_both_accounts(self):
        source = self.create_account(bank_name="Origem", balance=Decimal("100.00"))
        target = self.create_account(
            owner=self.employee,
            bank_name="Destino",
            balance=Decimal("10.00"),
        )
        transfer = FinancialTransfer.objects.create(
            company=self.company,
            from_account=source,
            to_account=target,
            amount=Decimal("30.00"),
            transfer_date=date(2026, 4, 25),
        )
        out_movement = FinancialMovement.objects.create(
            company=self.company,
            account=source,
            transfer=transfer,
            movement_type=FinancialMovement.MovementType.TRANSFER_OUT,
            description="Transferencia",
            amount=Decimal("30.00"),
            movement_date=date(2026, 4, 25),
        )
        in_movement = FinancialMovement.objects.create(
            company=self.company,
            account=target,
            transfer=transfer,
            movement_type=FinancialMovement.MovementType.TRANSFER_IN,
            description="Transferencia",
            amount=Decimal("30.00"),
            movement_date=date(2026, 4, 25),
        )

        mark_movement_as_completed(out_movement)

        source.refresh_from_db()
        target.refresh_from_db()
        out_movement.refresh_from_db()
        in_movement.refresh_from_db()
        self.assertEqual(source.balance, Decimal("70.00"))
        self.assertEqual(target.balance, Decimal("40.00"))
        self.assertEqual(out_movement.status, FinancialMovement.Status.COMPLETED)
        self.assertEqual(in_movement.status, FinancialMovement.Status.COMPLETED)
        self.assertIsNotNone(out_movement.effective_date)
        self.assertIsNotNone(in_movement.effective_date)

    def test_owner_can_edit_pending_movement(self):
        account = self.create_account(bank_name="Conta Principal")
        other_account = self.create_account(owner=self.employee, bank_name="Conta Secundaria")
        movement = FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Antiga",
            amount=Decimal("10.00"),
            movement_date=date(2026, 4, 25),
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:edit_movement", args=[movement.id]),
            {
                "account": other_account.id,
                "movement_type": FinancialMovement.MovementType.INCOME,
                "description": "Nova",
                "amount": "25.50",
                "movement_date": "2026-05-05",
                "effective_date": "",
            },
        )

        self.assertRedirects(response, reverse("finances:account_detail", args=[other_account.id]))
        movement.refresh_from_db()
        self.assertEqual(movement.account, other_account)
        self.assertEqual(movement.movement_type, FinancialMovement.MovementType.INCOME)
        self.assertEqual(movement.description, "Nova")
        self.assertEqual(movement.amount, Decimal("25.50"))
        self.assertEqual(movement.movement_date, date(2026, 5, 5))
        self.assertIsNone(movement.effective_date)

    def test_owner_can_edit_following_installments(self):
        account = self.create_account(bank_name="Conta Principal")
        series = MovementSeries.objects.create(
            company=self.company,
            account=account,
            kind=MovementSeries.Kind.INSTALLMENT,
            movement_type=MovementSeries.MovementType.EXPENSE,
            description="Plano antigo",
            amount=Decimal("30.00"),
            occurrences=3,
            start_date=date(2026, 4, 10),
        )
        first = FinancialMovement.objects.create(
            company=self.company,
            account=account,
            series=series,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Plano antigo",
            amount=Decimal("10.00"),
            movement_date=date(2026, 4, 10),
            installment_number=1,
            installment_total=3,
        )
        second = FinancialMovement.objects.create(
            company=self.company,
            account=account,
            series=series,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Plano antigo",
            amount=Decimal("10.00"),
            movement_date=date(2026, 5, 10),
            installment_number=2,
            installment_total=3,
        )
        third = FinancialMovement.objects.create(
            company=self.company,
            account=account,
            series=series,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Plano antigo",
            amount=Decimal("10.00"),
            movement_date=date(2026, 6, 10),
            installment_number=3,
            installment_total=3,
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:edit_movement", args=[second.id]),
            {
                "account": account.id,
                "movement_type": FinancialMovement.MovementType.EXPENSE,
                "description": "Plano novo",
                "amount": "15.00",
                "movement_date": "2026-05-15",
                "effective_date": "",
                "scope": "following",
            },
        )

        self.assertRedirects(response, reverse("finances:account_detail", args=[account.id]))
        first.refresh_from_db()
        second.refresh_from_db()
        third.refresh_from_db()
        self.assertEqual(first.description, "Plano antigo")
        self.assertEqual(first.amount, Decimal("10.00"))
        self.assertEqual(first.movement_date, date(2026, 4, 10))
        self.assertEqual(second.description, "Plano novo")
        self.assertEqual(second.amount, Decimal("15.00"))
        self.assertEqual(second.movement_date, date(2026, 5, 15))
        self.assertEqual(third.description, "Plano novo")
        self.assertEqual(third.amount, Decimal("15.00"))
        self.assertEqual(third.movement_date, date(2026, 6, 15))

    def test_owner_can_change_completed_transaction_category_only(self):
        account = self.create_account(bank_name="Conta Principal")
        old_category = FinancialCategory.objects.create(company=self.company, name="Antiga")
        new_category = FinancialCategory.objects.create(company=self.company, name="Nova")
        movement = FinancialMovement.objects.create(
            company=self.company,
            account=account,
            category=old_category,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Efetivada",
            amount=Decimal("10.00"),
            movement_date=date(2026, 4, 25),
            effective_date=date(2026, 4, 26),
            status=FinancialMovement.Status.COMPLETED,
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.get(reverse("finances:edit_movement", args=[movement.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Editar categoria")
        self.assertNotContains(response, "Data de vencimento")

        response = self.client.post(
            reverse("finances:edit_movement", args=[movement.id]),
            {"category": new_category.id},
        )

        self.assertRedirects(response, reverse("finances:account_detail", args=[account.id]))
        movement.refresh_from_db()
        self.assertEqual(movement.category, new_category)
        self.assertEqual(movement.status, FinancialMovement.Status.COMPLETED)
        self.assertEqual(movement.amount, Decimal("10.00"))
        self.assertEqual(movement.effective_date, date(2026, 4, 26))

    def test_owner_can_delete_only_fixed_month_without_regenerating_it(self):
        account = self.create_account(bank_name="Conta Principal")
        MovementSeries.objects.create(
            company=self.company,
            account=account,
            kind=MovementSeries.Kind.FIXED,
            movement_type=MovementSeries.MovementType.EXPENSE,
            description="Aluguel",
            amount=Decimal("100.00"),
            start_date=date(2026, 4, 25),
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")
        self.client.get(f'{reverse("finances:dashboard")}?month=2026-04')
        movement = FinancialMovement.objects.get(description="Aluguel")

        response = self.client.post(
            reverse("finances:delete_movement", args=[movement.id]),
            {"scope": "this"},
        )

        self.assertRedirects(response, reverse("finances:account_detail", args=[account.id]))
        self.assertEqual(FinancialMovement.objects.count(), 0)
        self.assertTrue(
            MovementSeriesSkip.objects.filter(
                series=movement.series,
                skipped_month=date(2026, 4, 25),
            ).exists()
        )

        self.client.get(f'{reverse("finances:dashboard")}?month=2026-04')
        self.assertEqual(FinancialMovement.objects.count(), 0)

        self.client.get(f'{reverse("finances:dashboard")}?month=2026-05')
        self.assertTrue(
            FinancialMovement.objects.filter(movement_date=date(2026, 5, 25)).exists()
        )

    def test_owner_can_delete_following_fixed_movements_and_stop_future_generation(self):
        account = self.create_account(bank_name="Conta Principal")
        series = MovementSeries.objects.create(
            company=self.company,
            account=account,
            kind=MovementSeries.Kind.FIXED,
            movement_type=MovementSeries.MovementType.EXPENSE,
            description="Assinatura",
            amount=Decimal("20.00"),
            start_date=date(2026, 4, 25),
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")
        for month in ("2026-04", "2026-05", "2026-06"):
            self.client.get(f'{reverse("finances:dashboard")}?month={month}')
        may_movement = FinancialMovement.objects.get(movement_date=date(2026, 5, 25))

        response = self.client.post(
            reverse("finances:delete_movement", args=[may_movement.id]),
            {"scope": "following"},
        )

        self.assertRedirects(response, reverse("finances:account_detail", args=[account.id]))
        series.refresh_from_db()
        self.assertEqual(series.end_date, date(2026, 5, 24))
        self.assertTrue(
            FinancialMovement.objects.filter(movement_date=date(2026, 4, 25)).exists()
        )
        self.assertFalse(
            FinancialMovement.objects.filter(movement_date=date(2026, 5, 25)).exists()
        )
        self.assertFalse(
            FinancialMovement.objects.filter(movement_date=date(2026, 6, 25)).exists()
        )

        self.client.get(f'{reverse("finances:dashboard")}?month=2026-07')
        self.assertFalse(
            FinancialMovement.objects.filter(movement_date=date(2026, 7, 25)).exists()
        )

    def test_update_overdue_financial_movements_marks_only_late_pending_movements(self):
        account = self.create_account(bank_name="Conta Principal")
        late = FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Vencida",
            amount=Decimal("10.00"),
            movement_date=date(2026, 4, 24),
        )
        today = FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Hoje",
            amount=Decimal("10.00"),
            movement_date=date(2026, 4, 25),
        )
        completed = FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Efetivada",
            amount=Decimal("10.00"),
            movement_date=date(2026, 4, 24),
            status=FinancialMovement.Status.COMPLETED,
        )

        updated_count = update_overdue_financial_movements(reference_date=date(2026, 4, 25))

        late.refresh_from_db()
        today.refresh_from_db()
        completed.refresh_from_db()
        self.assertEqual(updated_count, 1)
        self.assertEqual(late.status, FinancialMovement.Status.OVERDUE)
        self.assertEqual(today.status, FinancialMovement.Status.PENDING)
        self.assertEqual(completed.status, FinancialMovement.Status.COMPLETED)

    def test_update_financial_movement_statuses_command(self):
        account = self.create_account(bank_name="Conta Principal")
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Vencida",
            amount=Decimal("10.00"),
            movement_date=date(2026, 4, 24),
        )
        output = StringIO()

        call_command(
            "update_financial_movement_statuses",
            date="2026-04-25",
            stdout=output,
        )

        self.assertIn("1 transacao", output.getvalue())
        self.assertEqual(
            FinancialMovement.objects.get(description="Vencida").status,
            FinancialMovement.Status.OVERDUE,
        )

    def test_employee_can_view_finance_but_cannot_create(self):
        self.create_account(bank_name="Conta Principal")
        self.client.login(username="funcionario@financeiro.pt", password="senha-forte-123")

        response = self.client.get(reverse("finances:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Conta Principal")
        self.assertNotContains(response, "Nova conta")

        response = self.client.get(reverse("finances:create_account"))
        self.assertEqual(response.status_code, 403)

    def test_finance_dashboard_links_accounts_to_detail(self):
        account = self.create_account(bank_name="Conta Principal")
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.get(reverse("finances:dashboard"))

        self.assertContains(response, reverse("finances:account_detail", args=[account.id]))
        self.assertContains(response, "Conta Principal")

    def test_account_detail_shows_account_buttons_for_owner(self):
        account = self.create_account(bank_name="Conta Principal", balance=Decimal("45.00"))
        card = self.create_credit_card(account=account, name="Cartao Santander")
        self.create_account(owner=self.employee, bank_name="Conta Secundaria")
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.INCOME,
            description="Venda teste",
            amount=Decimal("45.00"),
            movement_date=date(2026, 4, 25),
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.get(reverse("finances:account_detail", args=[account.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            '<details class="panel" aria-labelledby="account-title">',
            html=False,
        )
        self.assertNotContains(response, "<details open")
        self.assertContains(response, "Conta Principal")
        self.assertContains(response, "Venda teste")
        self.assertContains(response, "Nova transacao")
        self.assertContains(
            response,
            f'{reverse("finances:create_movement")}?account={account.id}',
        )
        self.assertContains(response, "Transferir")
        self.assertContains(
            response,
            f'{reverse("finances:create_transfer")}?from_account={account.id}',
        )
        self.assertContains(response, "Importar extrato")
        self.assertContains(response, reverse("finances:import_santander", args=[account.id]))
        self.assertContains(response, "Cartao Santander")
        self.assertContains(response, reverse("finances:import_santander_credit_card", args=[card.id]))
        self.assertContains(response, "Pendente")
        self.assertContains(response, "Efetivar")
        self.assertContains(response, "Editar")
        self.assertContains(response, "Unica")
        self.assertContains(response, "Saldo inicial")
        self.assertContains(response, "Saldo atual")
        self.assertContains(response, "Saldo previsto")
        self.assertContains(response, "Abril / 2026")
        self.assertContains(response, "month=2026-03")
        self.assertContains(response, "month=2026-05")

    def test_account_detail_shows_single_display_date_and_friendly_source(self):
        account = self.create_account(bank_name="Conta Principal")
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.INCOME,
            description="Manual pendente",
            amount=Decimal("10.00"),
            movement_date=date(2026, 4, 25),
        )
        FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.EXPENSE,
            description="Importada efetivada",
            amount=Decimal("5.00"),
            movement_date=date(2026, 4, 20),
            effective_date=date(2026, 4, 26),
            status=FinancialMovement.Status.COMPLETED,
            source="santander_pt_consolidated",
            import_reference="importada-2026-04-20",
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.get(
            f'{reverse("finances:account_detail", args=[account.id])}?month=2026-04'
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Data")
        self.assertNotContains(response, "Vencimento")
        self.assertNotContains(response, "Efetivacao")
        self.assertContains(response, "25/04/2026")
        self.assertContains(response, "26/04/2026")
        self.assertNotContains(response, "20/04/2026")
        self.assertContains(response, "Manual")
        self.assertContains(response, "Importacao")
        self.assertNotContains(response, "santander_pt_consolidated")

    def test_transfer_button_is_disabled_with_only_one_account(self):
        account = self.create_account(bank_name="Conta Principal")
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.get(reverse("finances:dashboard"))

        self.assertContains(response, "Transferir")
        self.assertContains(response, "disabled")

        response = self.client.get(reverse("finances:account_detail", args=[account.id]))
        self.assertContains(response, "Transferir")
        self.assertContains(response, "disabled")

    def test_employee_can_view_account_detail_without_owner_actions(self):
        account = self.create_account(bank_name="Conta Principal")
        self.client.login(username="funcionario@financeiro.pt", password="senha-forte-123")

        response = self.client.get(reverse("finances:account_detail", args=[account.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Conta Principal")
        self.assertNotContains(response, "Nova transacao")
        self.assertNotContains(response, "Transferir")
        self.assertNotContains(response, "Importar extrato")
        self.assertNotContains(response, "Importar Santander")
        self.assertNotContains(response, "Efetivar")

        response = self.client.get(reverse("finances:import_santander", args=[account.id]))
        self.assertEqual(response.status_code, 403)

    def test_owner_can_complete_movement_from_account_page(self):
        account = self.create_account(bank_name="Conta Principal", balance=Decimal("100.00"))
        movement = FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.INCOME,
            description="Venda",
            amount=Decimal("35.00"),
            movement_date=date(2026, 4, 25),
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(reverse("finances:complete_movement", args=[movement.id]))

        self.assertRedirects(response, reverse("finances:account_detail", args=[account.id]))
        account.refresh_from_db()
        movement.refresh_from_db()
        self.assertEqual(movement.status, FinancialMovement.Status.COMPLETED)
        self.assertEqual(account.balance, Decimal("135.00"))

    def test_employee_cannot_complete_movement(self):
        account = self.create_account(bank_name="Conta Principal")
        movement = FinancialMovement.objects.create(
            company=self.company,
            account=account,
            movement_type=FinancialMovement.MovementType.INCOME,
            description="Venda",
            amount=Decimal("35.00"),
            movement_date=date(2026, 4, 25),
        )
        self.client.login(username="funcionario@financeiro.pt", password="senha-forte-123")

        response = self.client.post(reverse("finances:complete_movement", args=[movement.id]))

        self.assertEqual(response.status_code, 403)
        movement.refresh_from_db()
        self.assertEqual(movement.status, FinancialMovement.Status.PENDING)

    def test_owner_can_import_santander_statement_from_account_page(self):
        account = self.create_account(bank_name="Conta Santander")
        statement = SimpleUploadedFile(
            "extrato-santander.csv",
            (
                "Data Movimento;Data Valor;Descricao;Montante;Saldo\n"
                "25/04/2026;25/04/2026;Pagamento servico;-12,34;87,66\n"
            ).encode("utf-8"),
            content_type="text/csv",
        )
        self.client.login(username="dono@financeiro.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("finances:import_santander", args=[account.id]),
            {"statement_file": statement},
        )

        account.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Resultado da importacao")
        self.assertContains(response, "Transacoes importadas")
        self.assertEqual(FinancialMovement.objects.count(), 1)
        self.assertEqual(
            FinancialMovement.objects.get().status,
            FinancialMovement.Status.COMPLETED,
        )
        self.assertEqual(
            FinancialMovement.objects.get().effective_date,
            date(2026, 4, 25),
        )
        self.assertEqual(account.balance, Decimal("-12.34"))

    def test_import_santander_portugal_consolidated_statement(self):
        account = self.create_account(bank_name="Conta Santander")
        content = (
            "Data Movimento;Data Valor;Descricao;Montante;Saldo\n"
            "25/04/2026;25/04/2026;Pagamento servico;-12,34;87,66\n"
            "26/04/2026;26/04/2026;Recebimento cliente;1.000,00;1.087,66\n"
        )

        result = import_santander_portugal_consolidated_statement(
            company=self.company,
            account=account,
            content=content,
        )

        account.refresh_from_db()
        self.assertEqual(len(result["imported"]), 2)
        self.assertEqual(len(result["skipped"]), 0)
        self.assertEqual(account.balance, Decimal("987.66"))
        self.assertEqual(
            FinancialMovement.objects.filter(status=FinancialMovement.Status.COMPLETED).count(),
            2,
        )
        self.assertEqual(
            FinancialMovement.objects.filter(source="santander_pt_consolidated").count(),
            2,
        )

    def test_import_santander_statement_classifies_from_description(self):
        account = self.create_account(bank_name="Conta Santander")
        category = FinancialCategory.objects.create(
            company=self.company,
            movement_type=MovementSeries.MovementType.EXPENSE,
            name="Saude",
        )
        subcategory = FinancialSubcategory.objects.create(
            company=self.company,
            category=category,
            name="Farmacia",
        )
        content = (
            "Data Movimento;Descricao;Montante\n"
            "25/04/2026;Pagamento FARMACIA BAIRRO;-12,34\n"
        )

        import_santander_portugal_consolidated_statement(
            company=self.company,
            account=account,
            content=content,
        )

        movement = FinancialMovement.objects.get()
        self.assertEqual(movement.category, category)
        self.assertEqual(movement.subcategory, subcategory)

    def test_importers_can_classify_from_internet_lookup_result(self):
        account = self.create_account(bank_name="Conta Santander")
        card = self.create_credit_card(account=account)
        category = FinancialCategory.objects.create(
            company=self.company,
            movement_type=MovementSeries.MovementType.EXPENSE,
            name="Software",
        )
        pdf = self.santander_card_pdf(
            [
                "Data da Operacao",
                "Tipo",
                "Descritivo",
                "Extrato",
                "Tipo de operacao",
                "Valor",
                "25/04/2026",
                "Debito",
                "COMPRA TPA*5812 EMPRESA XPTO",
                "Abril",
                "Outros",
                "10,00  EUR",
            ]
        )

        with patch(
            "finances.services.lookup_business_description",
            return_value="empresa de software e tecnologia",
        ) as lookup:
            import_santander_portugal_consolidated_statement(
                company=self.company,
                account=account,
                content=(
                    "Data Movimento;Descricao;Montante\n"
                    "25/04/2026;Pagamento EMPRESA XPTO;-12,34\n"
                ),
            )
            import_santander_credit_card_pdf_movements(
                company=self.company,
                card=card,
                content=pdf,
            )

        self.assertGreaterEqual(lookup.call_count, 2)
        self.assertEqual(
            FinancialMovement.objects.get(source="santander_pt_consolidated").category,
            category,
        )
        self.assertEqual(CreditCardPurchase.objects.get().category, category)

    def test_import_santander_fixed_width_consolidated_statement(self):
        account = self.create_account(bank_name="Conta Santander")

        def detail_line(date_value, description, credit, debit):
            return (
                "0300018 YBO000003EUR  000662487820200820260420  "
                f"{date_value}{description:<41}00000000    {credit} {debit} "
                "000000000000000\n"
            )

        content = (
            "0100018    000003EUR  00066248782020  20260420  20260420"
            "                                                                         "
            "+000000000000340000 000000000000000\n"
            + detail_line(
                "20260420",
                "1678836-26-CPR-VETPOVOA LDA",
                "+000000000000000000",
                "-000000000000003624",
            )
            + detail_line(
                "20260420",
                "1678836-00-CPR-DTAP AIRLINE 04",
                "+000000000000000000",
                "-000000000000151296",
            )
            + "0700018    000003EUR  00066248782020  20260427  20260427"
            "                                                                         "
            "+000000000000110000 000000000000000\n"
        )

        result = import_santander_portugal_consolidated_statement(
            company=self.company,
            account=account,
            content=content,
            update_account_balance_from_statement=True,
        )

        account.refresh_from_db()
        self.assertEqual(len(result["imported"]), 2)
        self.assertEqual(result["final_statement_balance"], Decimal("1100.00"))
        self.assertEqual(account.balance, Decimal("1100.00"))
        self.assertEqual(
            FinancialMovement.objects.order_by("movement_date", "id").first().description,
            "1678836-26-CPR-VETPOVOA LDA",
        )

    def test_import_santander_tabulated_statement_without_header(self):
        account = self.create_account(bank_name="Conta Santander")
        content = (
            "000366248782020;20-04-2026;20-04-2026;"
            "COMPRA *8365 VETPOVOA LDA COIMBRA;"
            "00000000;-00000000000000036,24;                     ;"
            "+00000000000003363,76;08;YBO;000000000000000\n"
            "000366248782020;20-04-2026;20-04-2026;"
            "COMPRA *8365 TAP AIRLINE 0470018774732;"
            "00000000;-00000000000001512,96;                     ;"
            "+00000000000001850,80;08;YBO;000000000000000\n"
        )

        result = import_santander_portugal_consolidated_statement(
            company=self.company,
            account=account,
            content=content,
        )

        account.refresh_from_db()
        self.assertEqual(len(result["imported"]), 2)
        self.assertEqual(result["final_statement_balance"], Decimal("1850.80"))
        self.assertEqual(account.balance, Decimal("-1549.20"))
        self.assertEqual(FinancialMovement.objects.count(), 2)

    def test_import_santander_statement_skips_duplicates(self):
        account = self.create_account(bank_name="Conta Santander")
        content = (
            "Data Movimento;Descricao;Montante;Saldo\n"
            "25/04/2026;Pagamento servico;-12,34;87,66\n"
        )

        first_result = import_santander_portugal_consolidated_statement(
            company=self.company,
            account=account,
            content=content,
        )
        second_result = import_santander_portugal_consolidated_statement(
            company=self.company,
            account=account,
            content=content,
        )

        account.refresh_from_db()
        self.assertEqual(len(first_result["imported"]), 1)
        self.assertEqual(len(second_result["imported"]), 0)
        self.assertEqual(len(second_result["skipped"]), 1)
        self.assertEqual(FinancialMovement.objects.count(), 1)
        self.assertEqual(account.balance, Decimal("-12.34"))

    def test_import_santander_statement_keeps_real_repeated_rows(self):
        account = self.create_account(bank_name="Conta Santander")
        content = (
            "Data Movimento;Descricao;Montante\n"
            "25/04/2026;Levantamento;-60,00\n"
            "25/04/2026;Levantamento;-60,00\n"
        )

        first_result = import_santander_portugal_consolidated_statement(
            company=self.company,
            account=account,
            content=content,
        )
        second_result = import_santander_portugal_consolidated_statement(
            company=self.company,
            account=account,
            content=content,
        )

        account.refresh_from_db()
        self.assertEqual(len(first_result["imported"]), 2)
        self.assertEqual(len(second_result["imported"]), 0)
        self.assertEqual(len(second_result["skipped"]), 2)
        self.assertEqual(FinancialMovement.objects.count(), 2)
        self.assertEqual(account.balance, Decimal("-120.00"))

    def test_import_santander_statement_can_use_statement_balance(self):
        account = self.create_account(bank_name="Conta Santander")
        content = (
            "Data Movimento;Descricao;Montante;Saldo\n"
            "25/04/2026;Pagamento servico;-12,34;87,66\n"
        )

        result = import_santander_portugal_consolidated_statement(
            company=self.company,
            account=account,
            content=content,
            update_account_balance_from_statement=True,
        )

        account.refresh_from_db()
        self.assertEqual(result["final_statement_balance"], Decimal("87.66"))
        self.assertEqual(account.balance, Decimal("87.66"))
