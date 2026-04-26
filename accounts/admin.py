from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .forms import UserChangeForm, UserCreationForm
from .models import CompanyMembership, User


class CompanyMembershipInline(admin.TabularInline):
    model = CompanyMembership
    fk_name = "company"
    extra = 0
    fields = ("person", "role", "job_position", "started_at", "ended_at", "is_active")
    autocomplete_fields = ("person",)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "person":
            kwargs["queryset"] = User.objects.filter(account_type=User.AccountType.INDIVIDUAL)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    form = UserChangeForm
    add_form = UserCreationForm
    inlines = (CompanyMembershipInline,)

    list_display = (
        "display_name",
        "nif",
        "email",
        "account_type",
        "is_staff",
        "is_active",
    )
    list_filter = ("account_type", "is_staff", "is_active")
    search_fields = ("company_name", "full_name", "nif", "email")
    ordering = ("company_name", "full_name", "nif")

    fieldsets = (
        (None, {"fields": ("account_type", "email", "password")}),
        ("Identificacao", {"fields": ("nif", "company_name", "full_name")}),
        ("Contactos", {"fields": ("phone", "address", "postal_code", "city", "country")}),
        ("Permissoes", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Datas", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "account_type",
                    "company_name",
                    "full_name",
                    "nif",
                    "email",
                    "password1",
                    "password2",
                    "phone",
                    "address",
                    "postal_code",
                    "city",
                    "country",
                    "is_active",
                    "is_staff",
                ),
            },
        ),
    )
    readonly_fields = ("last_login", "date_joined")

    def get_inline_instances(self, request, obj=None):
        if obj and obj.is_company:
            return super().get_inline_instances(request, obj)
        return []


@admin.register(CompanyMembership)
class CompanyMembershipAdmin(admin.ModelAdmin):
    list_display = ("company", "person", "role", "job_position", "is_active", "started_at", "ended_at")
    list_filter = ("role", "is_active")
    search_fields = (
        "company__company_name",
        "company__nif",
        "person__full_name",
        "person__nif",
    )
    autocomplete_fields = ("company", "person")

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "company":
            kwargs["queryset"] = User.objects.filter(account_type=User.AccountType.COMPANY)
        if db_field.name == "person":
            kwargs["queryset"] = User.objects.filter(account_type=User.AccountType.INDIVIDUAL)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)
