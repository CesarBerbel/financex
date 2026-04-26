from django.contrib.auth import authenticate
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase
from django.test import RequestFactory
from django.urls import reverse

from .models import CompanyMembership, User


class AccountsTests(TestCase):
    def test_superuser_is_system_admin_not_company(self):
        admin = User.objects.create_superuser(
            email="admin@sistema.pt",
            password="senha-forte-123",
            nif="100100001",
            full_name="Administrador Principal",
        )

        self.assertTrue(admin.is_system_admin)
        self.assertFalse(admin.is_company)
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)

    def test_system_admin_does_not_authenticate_on_system_login(self):
        User.objects.create_superuser(
            email="admin@sistema.pt",
            password="senha-forte-123",
            nif="100100002",
            full_name="Administrador Principal",
        )

        self.assertIsNone(
            authenticate(username="admin@sistema.pt", password="senha-forte-123")
        )

    def test_system_admin_authenticates_on_django_admin(self):
        admin = User.objects.create_superuser(
            email="admin@sistema.pt",
            password="senha-forte-123",
            nif="100100003",
            full_name="Administrador Principal",
        )
        request = RequestFactory().post("/admin/login/")

        self.assertEqual(
            authenticate(
                request=request,
                username="admin@sistema.pt",
                password="senha-forte-123",
            ),
            admin,
        )

    def test_companies_can_share_email_but_not_nif(self):
        User.objects.create_user(
            email="geral@empresa.pt",
            password="senha-forte-123",
            nif="500100001",
            company_name="Empresa Um Lda",
        )
        User.objects.create_user(
            email="geral@empresa.pt",
            password="outra-senha-123",
            nif="500100002",
            company_name="Empresa Dois Lda",
        )

        with self.assertRaises((ValidationError, IntegrityError)):
            User.objects.create_user(
                email="outro@empresa.pt",
                password="senha-forte-123",
                nif="500100001",
                company_name="Empresa Tres Lda",
            )

    def test_company_account_does_not_authenticate_on_system_login(self):
        User.objects.create_user(
            email="acesso@empresa.pt",
            password="senha-forte-123",
            nif="500100003",
            company_name="Empresa Tres Lda",
        )

        self.assertIsNone(
            authenticate(username="acesso@empresa.pt", password="senha-forte-123")
        )

    def test_linked_person_can_authenticate_on_system_login(self):
        company = User.objects.create_user(
            email="empresa@example.pt",
            password=None,
            nif="500100003",
            company_name="Empresa Tres Lda",
        )
        person = User.objects.create_person(
            email="pessoa@example.pt",
            nif="200100003",
            full_name="Maria Silva",
        )
        person.set_password("senha-forte-123")
        person.save(update_fields=["password"])
        CompanyMembership.objects.create(
            company=company,
            person=person,
            role=CompanyMembership.Role.EMPLOYEE,
        )

        self.assertEqual(
            authenticate(username="pessoa@example.pt", password="senha-forte-123"),
            person,
        )

    def test_membership_links_company_to_person(self):
        company = User.objects.create_user(
            email="socios@empresa.pt",
            password="senha-forte-123",
            nif="500100004",
            company_name="Empresa Quatro Lda",
        )
        person = User.objects.create_person(
            email="maria@example.pt",
            nif="200100004",
            full_name="Maria Silva",
        )

        membership = CompanyMembership(
            company=company,
            person=person,
            role=CompanyMembership.Role.PARTNER,
        )
        membership.full_clean()
        membership.save()

        invalid_membership = CompanyMembership(
            company=person,
            person=company,
            role=CompanyMembership.Role.EMPLOYEE,
        )

        with self.assertRaises(ValidationError):
            invalid_membership.full_clean()

    def test_register_company_creates_owner_and_logs_company_in(self):
        response = self.client.post(
            reverse("accounts:register"),
            {
                "company_name": "Nova Empresa Lda",
                "company_nif": "500200001",
                "company_email": "geral@nova.pt",
                "company_phone": "210000000",
                "company_city": "Lisboa",
                "owner_full_name": "Ana Responsavel",
                "owner_nif": "200200001",
                "owner_email": "ana@nova.pt",
                "owner_phone": "910000000",
                "password1": "senha-forte-123",
                "password2": "senha-forte-123",
            },
        )

        self.assertRedirects(response, reverse("core:dashboard"))

        company = User.objects.get(nif="500200001")
        owner = User.objects.get(nif="200200001")
        membership = CompanyMembership.objects.get(company=company, person=owner)

        self.assertTrue(company.is_company)
        self.assertTrue(owner.is_individual)
        self.assertEqual(membership.role, CompanyMembership.Role.OWNER)
        self.assertEqual(str(self.client.session["_auth_user_id"]), str(owner.pk))

    def test_register_rejects_repeated_nif(self):
        User.objects.create_user(
            email="geral@existente.pt",
            password="senha-forte-123",
            nif="500200002",
            company_name="Empresa Existente Lda",
        )

        response = self.client.post(
            reverse("accounts:register"),
            {
                "company_name": "Outra Empresa Lda",
                "company_nif": "500200002",
                "company_email": "geral@outra.pt",
                "owner_full_name": "Bruno Responsavel",
                "owner_nif": "200200002",
                "owner_email": "bruno@outra.pt",
                "password1": "senha-forte-123",
                "password2": "senha-forte-123",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ja existe uma conta com este NIF.")
        self.assertFalse(User.objects.filter(nif="200200002").exists())
