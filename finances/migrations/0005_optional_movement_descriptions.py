from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("finances", "0004_financialinstitution_account_bank"),
    ]

    operations = [
        migrations.AlterField(
            model_name="financialmovement",
            name="description",
            field=models.CharField(blank=True, max_length=180, verbose_name="descricao"),
        ),
        migrations.AlterField(
            model_name="movementseries",
            name="description",
            field=models.CharField(blank=True, max_length=180, verbose_name="descricao"),
        ),
    ]
