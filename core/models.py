from django.db import models


class HierarchyLevel(models.Model):
    company = models.ForeignKey(
        "accounts.User",
        on_delete=models.CASCADE,
        related_name="hierarchy_levels",
        verbose_name="empresa",
    )
    name = models.CharField("nivel de hierarquia", max_length=120)
    order = models.PositiveIntegerField("ordem", default=0)
    is_active = models.BooleanField("ativo", default=True)
    created_at = models.DateTimeField("criado em", auto_now_add=True)

    class Meta:
        verbose_name = "nivel de hierarquia"
        verbose_name_plural = "niveis de hierarquia"
        ordering = ["order", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "name"],
                name="unique_hierarchy_level_name_per_company",
            )
        ]

    def __str__(self):
        return self.name


class JobPosition(models.Model):
    company = models.ForeignKey(
        "accounts.User",
        on_delete=models.CASCADE,
        related_name="job_positions",
        verbose_name="empresa",
    )
    hierarchy_level = models.ForeignKey(
        HierarchyLevel,
        on_delete=models.PROTECT,
        related_name="job_positions",
        verbose_name="nivel de hierarquia",
    )
    name = models.CharField("cargo", max_length=140)
    is_active = models.BooleanField("ativo", default=True)
    created_at = models.DateTimeField("criado em", auto_now_add=True)

    class Meta:
        verbose_name = "cargo"
        verbose_name_plural = "cargos"
        ordering = ["hierarchy_level__order", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "name"],
                name="unique_job_position_name_per_company",
            )
        ]

    def __str__(self):
        return self.name
