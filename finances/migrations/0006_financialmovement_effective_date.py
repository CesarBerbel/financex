from django.db import migrations, models


def set_existing_completed_effective_dates(apps, schema_editor):
    financial_movement = apps.get_model("finances", "FinancialMovement")
    financial_movement.objects.filter(status="completed", effective_date__isnull=True).update(
        effective_date=models.F("movement_date")
    )


def clear_effective_dates(apps, schema_editor):
    financial_movement = apps.get_model("finances", "FinancialMovement")
    financial_movement.objects.update(effective_date=None)


class Migration(migrations.Migration):
    dependencies = [
        ("finances", "0005_optional_movement_descriptions"),
    ]

    operations = [
        migrations.AddField(
            model_name="financialmovement",
            name="effective_date",
            field=models.DateField(
                blank=True,
                db_index=True,
                null=True,
                verbose_name="data de efetivacao",
            ),
        ),
        migrations.AlterField(
            model_name="financialmovement",
            name="movement_date",
            field=models.DateField(verbose_name="data de vencimento"),
        ),
        migrations.RunPython(
            set_existing_completed_effective_dates,
            clear_effective_dates,
        ),
    ]
