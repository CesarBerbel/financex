from django.db import migrations


def infer_existing_category_transaction_types(apps, schema_editor):
    FinancialCategory = apps.get_model("finances", "FinancialCategory")
    FinancialMovement = apps.get_model("finances", "FinancialMovement")
    MovementSeries = apps.get_model("finances", "MovementSeries")

    transaction_types = {"income", "expense"}

    for category in FinancialCategory.objects.order_by("id"):
        used_types = set(
            FinancialMovement.objects.filter(
                category=category,
                movement_type__in=transaction_types,
            ).values_list("movement_type", flat=True)
        )
        used_types.update(
            MovementSeries.objects.filter(category=category).values_list(
                "movement_type",
                flat=True,
            )
        )
        used_types = {movement_type for movement_type in used_types if movement_type in transaction_types}

        if not used_types:
            continue

        primary_type = "expense" if "expense" in used_types else "income"
        if category.movement_type != primary_type:
            category.movement_type = primary_type
            category.save(update_fields=["movement_type"])

        for movement_type in sorted(used_types - {primary_type}):
            split_category, _ = FinancialCategory.objects.get_or_create(
                company_id=category.company_id,
                movement_type=movement_type,
                name=category.name,
                defaults={"is_active": category.is_active},
            )
            FinancialMovement.objects.filter(
                category=category,
                movement_type=movement_type,
            ).update(category=split_category)
            MovementSeries.objects.filter(
                category=category,
                movement_type=movement_type,
            ).update(category=split_category)


class Migration(migrations.Migration):

    dependencies = [
        ("finances", "0010_financialsubcategory_and_more"),
    ]

    operations = [
        migrations.RunPython(
            infer_existing_category_transaction_types,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
