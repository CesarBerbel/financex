from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMembership, User
from core.models import HierarchyLevel, JobPosition


class DashboardFlowTests(TestCase):
    def setUp(self):
        self.company = User.objects.create_user(
            email="acesso@empresa.pt",
            password=None,
            nif="500100010",
            company_name="Empresa Dashboard Lda",
        )
        self.owner = User.objects.create_person(
            email="dono@empresa.pt",
            nif="200100020",
            full_name="Dono Responsavel",
        )
        self.owner.set_password("senha-forte-123")
        self.owner.save(update_fields=["password"])
        CompanyMembership.objects.create(
            company=self.company,
            person=self.owner,
            role=CompanyMembership.Role.OWNER,
        )
        self.hierarchy_level = HierarchyLevel.objects.create(
            company=self.company,
            name="Operacional",
            order=1,
        )
        self.job_position = JobPosition.objects.create(
            company=self.company,
            name="Assistente",
            hierarchy_level=self.hierarchy_level,
        )

    def test_home_redirects_anonymous_user_to_login(self):
        response = self.client.get(reverse("core:home"))

        self.assertRedirects(response, reverse("accounts:login"))

    def test_dashboard_requires_login(self):
        response = self.client.get(reverse("core:dashboard"))

        expected_url = f"{reverse('accounts:login')}?next={reverse('core:dashboard')}"
        self.assertRedirects(response, expected_url)

    def test_login_redirects_company_to_dashboard(self):
        response = self.client.post(
            reverse("accounts:login"),
            {"username": "dono@empresa.pt", "password": "senha-forte-123"},
        )

        self.assertRedirects(response, reverse("core:dashboard"))

    def test_home_redirects_authenticated_company_to_dashboard(self):
        self.client.login(username="dono@empresa.pt", password="senha-forte-123")

        response = self.client.get(reverse("core:home"))

        self.assertRedirects(response, reverse("core:dashboard"))

    def test_dashboard_shows_company_memberships(self):
        person = User.objects.create_person(
            email="maria@example.pt",
            nif="200100010",
            full_name="Maria Silva",
        )
        CompanyMembership.objects.create(
            company=self.company,
            person=person,
            role=CompanyMembership.Role.EMPLOYEE,
        )
        self.client.login(username="dono@empresa.pt", password="senha-forte-123")

        response = self.client.get(reverse("core:dashboard"))

        self.assertContains(response, "Dashboard da empresa")
        self.assertContains(response, "Maria Silva")
        self.assertContains(response, "Funcionario")
        self.assertContains(response, "Adicionar pessoa")

    def test_dashboard_shows_owner_membership(self):
        person = User.objects.create_person(
            email="dono@example.pt",
            nif="200100011",
            full_name="Dono Responsavel",
        )
        CompanyMembership.objects.create(
            company=self.company,
            person=person,
            role=CompanyMembership.Role.OWNER,
        )
        self.client.login(username="dono@empresa.pt", password="senha-forte-123")

        response = self.client.get(reverse("core:dashboard"))

        self.assertContains(response, "Dono Responsavel")
        self.assertContains(response, "Dono responsavel")

    def test_owner_can_add_employee_with_job_position(self):
        self.client.login(username="dono@empresa.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("core:add_person"),
            {
                "full_name": "Pessoa Nova",
                "nif": "200100012",
                "email": "pessoa.nova@example.pt",
                "phone": "910000001",
                "roles": [
                    CompanyMembership.Role.EMPLOYEE,
                ],
                "job_position": self.job_position.id,
                "password1": "senha-forte-123",
                "password2": "senha-forte-123",
            },
        )

        self.assertRedirects(response, reverse("core:dashboard"))

        person = User.objects.get(nif="200100012")
        membership = CompanyMembership.objects.get(
            company=self.company,
            person=person,
            role=CompanyMembership.Role.EMPLOYEE,
        )
        self.assertEqual(membership.job_position, self.job_position)

    def test_add_person_does_not_offer_owner_role(self):
        self.client.login(username="dono@empresa.pt", password="senha-forte-123")

        response = self.client.get(reverse("core:add_person"))

        self.assertContains(response, "Funcionario")
        self.assertContains(response, "Socio")
        self.assertNotContains(response, "Dono responsavel")

    def test_employee_role_requires_job_position(self):
        self.client.login(username="dono@empresa.pt", password="senha-forte-123")

        response = self.client.post(
            reverse("core:add_person"),
            {
                "full_name": "Pessoa Sem Cargo",
                "nif": "200100015",
                "email": "sem.cargo@example.pt",
                "roles": [CompanyMembership.Role.EMPLOYEE],
                "password1": "",
                "password2": "",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Selecione o cargo do funcionario.")
        self.assertFalse(User.objects.filter(nif="200100015").exists())

    def test_owner_can_create_hierarchy_level_and_job_position(self):
        self.client.login(username="dono@empresa.pt", password="senha-forte-123")

        level_response = self.client.post(
            reverse("core:add_person"),
            {
                "action": "create_hierarchy_level",
                "name": "Gestao",
                "order": "2",
            },
        )

        self.assertRedirects(level_response, reverse("core:add_person"))
        hierarchy_level = HierarchyLevel.objects.get(company=self.company, name="Gestao")

        job_response = self.client.post(
            reverse("core:add_person"),
            {
                "action": "create_job_position",
                "name": "Gestor",
                "hierarchy_level": hierarchy_level.id,
            },
        )

        self.assertRedirects(job_response, reverse("core:add_person"))
        self.assertTrue(
            JobPosition.objects.filter(
                company=self.company,
                name="Gestor",
                hierarchy_level=hierarchy_level,
            ).exists()
        )

    def test_employee_can_view_dashboard_without_action_buttons(self):
        employee = User.objects.create_person(
            email="funcionario@empresa.pt",
            nif="200100013",
            full_name="Funcionario Leitura",
        )
        employee.set_password("senha-forte-123")
        employee.save(update_fields=["password"])
        CompanyMembership.objects.create(
            company=self.company,
            person=employee,
            role=CompanyMembership.Role.EMPLOYEE,
        )
        self.client.login(username="funcionario@empresa.pt", password="senha-forte-123")

        response = self.client.get(reverse("core:dashboard"))

        self.assertContains(response, "Dashboard da empresa")
        self.assertNotContains(response, "Adicionar pessoa")

    def test_employee_cannot_access_add_person(self):
        employee = User.objects.create_person(
            email="funcionario@empresa.pt",
            nif="200100014",
            full_name="Funcionario Leitura",
        )
        employee.set_password("senha-forte-123")
        employee.save(update_fields=["password"])
        CompanyMembership.objects.create(
            company=self.company,
            person=employee,
            role=CompanyMembership.Role.EMPLOYEE,
        )
        self.client.login(username="funcionario@empresa.pt", password="senha-forte-123")

        response = self.client.get(reverse("core:add_person"))

        self.assertEqual(response.status_code, 403)
