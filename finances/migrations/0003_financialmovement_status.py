from django.db import migrations, models


def mark_existing_movements_completed(apps, schema_editor):
    financial_movement = apps.get_model("finances", "FinancialMovement")
    financial_movement.objects.update(status="completed")


def mark_existing_movements_pending(apps, schema_editor):
    financial_movement = apps.get_model("finances", "FinancialMovement")
    financial_movement.objects.update(status="pending")


class Migration(migrations.Migration):
    dependencies = [
        ("finances", "0002_financialmovement_import_reference_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="financialmovement",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Pendente"),
                    ("completed", "Efetuada"),
                    ("overdue", "Atrasada"),
                ],
                db_index=True,
                default="pending",
                max_length=20,
                verbose_name="status",
            ),
        ),
        migrations.RunPython(
            mark_existing_movements_completed,
            mark_existing_movements_pending,
        ),
    ]
