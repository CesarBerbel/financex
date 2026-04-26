from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone


nif_validator = RegexValidator(
    regex=r"^\d{9}$",
    message="O NIF deve conter exatamente 9 digitos.",
)


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("O email e obrigatorio.")
        if not extra_fields.get("nif"):
            raise ValueError("O NIF e obrigatorio.")

        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)

        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()

        user.full_clean()
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("account_type", self.model.AccountType.COMPANY)
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password, **extra_fields):
        extra_fields.setdefault("account_type", self.model.AccountType.ADMIN)
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)

        if extra_fields.get("account_type") != self.model.AccountType.ADMIN:
            raise ValueError("Superusuarios devem ser administradores do sistema.")
        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superusuarios devem ter is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superusuarios devem ter is_superuser=True.")

        return self._create_user(email, password, **extra_fields)

    def create_person(self, email, nif, full_name, **extra_fields):
        extra_fields.setdefault("account_type", self.model.AccountType.INDIVIDUAL)
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        extra_fields["nif"] = nif
        extra_fields["full_name"] = full_name
        return self._create_user(email, None, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    class AccountType(models.TextChoices):
        ADMIN = "admin", "Administrador do sistema"
        COMPANY = "company", "Empresa"
        INDIVIDUAL = "individual", "Pessoa fisica"

    email = models.EmailField("email", db_index=True)
    nif = models.CharField(
        "NIF",
        max_length=9,
        unique=True,
        validators=[nif_validator],
        help_text="NIF portugues com 9 digitos. Deve ser unico no sistema.",
    )
    account_type = models.CharField(
        "tipo de conta",
        max_length=20,
        choices=AccountType.choices,
        default=AccountType.COMPANY,
    )
    company_name = models.CharField("nome da empresa", max_length=180, blank=True)
    full_name = models.CharField("nome completo", max_length=180, blank=True)
    phone = models.CharField("telefone", max_length=30, blank=True)
    address = models.CharField("morada", max_length=255, blank=True)
    postal_code = models.CharField("codigo postal", max_length=20, blank=True)
    city = models.CharField("cidade", max_length=80, blank=True)
    country = models.CharField("pais", max_length=80, default="Portugal")
    is_active = models.BooleanField("ativo", default=True)
    is_staff = models.BooleanField("equipa interna", default=False)
    date_joined = models.DateTimeField("data de criacao", default=timezone.now)

    objects = UserManager()

    EMAIL_FIELD = "email"
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["nif", "full_name"]

    class Meta:
        verbose_name = "usuario"
        verbose_name_plural = "usuarios"
        ordering = ["company_name", "full_name", "nif"]

    def clean(self):
        super().clean()
        self.email = type(self).objects.normalize_email(self.email)

        if self.account_type == self.AccountType.COMPANY and not self.company_name:
            raise ValidationError({"company_name": "Informe o nome da empresa."})
        if self.account_type in {self.AccountType.ADMIN, self.AccountType.INDIVIDUAL} and not self.full_name:
            raise ValidationError({"full_name": "Informe o nome completo."})

    @property
    def is_company(self):
        return self.account_type == self.AccountType.COMPANY

    @property
    def is_system_admin(self):
        return self.account_type == self.AccountType.ADMIN

    @property
    def is_individual(self):
        return self.account_type == self.AccountType.INDIVIDUAL

    @property
    def display_name(self):
        return self.company_name if self.is_company else self.full_name

    def get_full_name(self):
        return self.display_name

    def get_short_name(self):
        return self.display_name

    def __str__(self):
        return f"{self.display_name} ({self.nif})"


class CompanyMembership(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", "Dono responsavel"
        EMPLOYEE = "employee", "Funcionario"
        PARTNER = "partner", "Socio"

    company = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="company_memberships",
        verbose_name="empresa",
    )
    person = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="person_memberships",
        verbose_name="pessoa fisica",
    )
    role = models.CharField("vinculo", max_length=20, choices=Role.choices)
    job_position = models.ForeignKey(
        "core.JobPosition",
        on_delete=models.PROTECT,
        related_name="memberships",
        verbose_name="cargo",
        null=True,
        blank=True,
    )
    started_at = models.DateField("data de inicio", null=True, blank=True)
    ended_at = models.DateField("data de fim", null=True, blank=True)
    is_active = models.BooleanField("ativo", default=True)
    notes = models.TextField("observacoes", blank=True)

    class Meta:
        verbose_name = "vinculo com empresa"
        verbose_name_plural = "vinculos com empresas"
        constraints = [
            models.UniqueConstraint(
                fields=["company", "person", "role"],
                name="unique_company_person_role",
            )
        ]

    def clean(self):
        super().clean()

        if self.company_id and not self.company.is_company:
            raise ValidationError({"company": "Selecione uma conta do tipo empresa."})
        if self.person_id and not self.person.is_individual:
            raise ValidationError({"person": "Selecione uma conta do tipo pessoa fisica."})
        if self.company_id and self.person_id and self.company_id == self.person_id:
            raise ValidationError("Empresa e pessoa fisica devem ser contas diferentes.")

    def __str__(self):
        return f"{self.person} - {self.get_role_display()} em {self.company}"
