from accounts.models import CompanyMembership

from .models import HierarchyLevel, JobPosition


def get_current_company(user):
    if not user.is_authenticated:
        return None

    if user.is_company:
        return user

    membership = (
        CompanyMembership.objects.select_related("company")
        .filter(person=user, is_active=True)
        .order_by("company__company_name", "company_id")
        .first()
    )

    if membership:
        return membership.company

    return None


def can_manage_company(user, company):
    if not user.is_authenticated or not company:
        return False

    return CompanyMembership.objects.filter(
        company=company,
        person=user,
        role=CompanyMembership.Role.OWNER,
        is_active=True,
    ).exists()


def create_hierarchy_level(*, company, data):
    return HierarchyLevel.objects.create(
        company=company,
        name=data["name"],
        order=data["order"],
    )


def create_job_position(*, company, data):
    return JobPosition.objects.create(
        company=company,
        name=data["name"],
        hierarchy_level=data["hierarchy_level"],
    )
