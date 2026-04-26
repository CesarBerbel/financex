from django.contrib import admin

from .models import HierarchyLevel, JobPosition


@admin.register(HierarchyLevel)
class HierarchyLevelAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "order", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "company__company_name", "company__nif")


@admin.register(JobPosition)
class JobPositionAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "hierarchy_level", "is_active")
    list_filter = ("hierarchy_level", "is_active")
    search_fields = ("name", "company__company_name", "company__nif")
