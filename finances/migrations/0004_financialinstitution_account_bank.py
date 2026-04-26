from django.db import migrations, models
import django.db.models.deletion


def create_banks_from_account_names(apps, schema_editor):
    financial_account = apps.get_model("finances", "FinancialAccount")
    financial_institution = apps.get_model("finances", "FinancialInstitution")

    for account in financial_account.objects.all().order_by("company_id", "name"):
        bank, _ = financial_institution.objects.get_or_create(
            company_id=account.company_id,
            name=account.name,
        )
        account.bank_id = bank.id
        account.save(update_fields=["bank"])


def copy_bank_names_to_accounts(apps, schema_editor):
    financial_account = apps.get_model("finances", "FinancialAccount")

    for account in financial_account.objects.select_related("bank"):
        if account.bank_id:
            account.name = account.bank.name
            account.save(update_fields=["name"])


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0001_initial"),
        ("finances", "0003_financialmovement_status"),
    ]

    operations = [
        migrations.CreateModel(
            name="FinancialInstitution",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("name", models.CharField(max_length=140, verbose_name="nome do banco")),
                ("is_active", models.BooleanField(default=True, verbose_name="ativo")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="criado em")),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="financial_institutions",
                        to="accounts.user",
                        verbose_name="empresa",
                    ),
                ),
            ],
            options={
                "verbose_name": "banco",
                "verbose_name_plural": "bancos",
                "ordering": ["name"],
            },
        ),
        migrations.AddConstraint(
            model_name="financialinstitution",
            constraint=models.UniqueConstraint(
                fields=("company", "name"),
                name="unique_financial_institution_name_per_company",
            ),
        ),
        migrations.AddField(
            model_name="financialaccount",
            name="bank",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="accounts",
                to="finances.financialinstitution",
                verbose_name="banco",
            ),
        ),
        migrations.RunPython(
            create_banks_from_account_names,
            copy_bank_names_to_accounts,
        ),
        migrations.RemoveConstraint(
            model_name="financialaccount",
            name="unique_financial_account_name_per_company",
        ),
        migrations.AlterField(
            model_name="financialaccount",
            name="bank",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="accounts",
                to="finances.financialinstitution",
                verbose_name="banco",
            ),
        ),
        migrations.AlterModelOptions(
            name="financialaccount",
            options={
                "ordering": ["owner__company_name", "owner__full_name", "bank__name"],
                "verbose_name": "conta financeira",
                "verbose_name_plural": "contas financeiras",
            },
        ),
        migrations.AddConstraint(
            model_name="financialaccount",
            constraint=models.UniqueConstraint(
                fields=("company", "owner", "bank"),
                name="unique_financial_account_bank_per_owner",
            ),
        ),
    ]
