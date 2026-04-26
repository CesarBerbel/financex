from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render

from accounts.forms import CompanyPersonForm
from accounts.models import CompanyMembership

from .forms import HierarchyLevelForm, JobPositionForm
from .services import (
    can_manage_company,
    create_hierarchy_level,
    create_job_position,
    get_current_company,
)


def home(request):
    if request.user.is_authenticated:
        return redirect("core:dashboard")
    return redirect("accounts:login")


@login_required
def dashboard(request):
    company = get_current_company(request.user)
    if company is None:
        logout(request)
        return redirect("accounts:login")

    memberships = (
        CompanyMembership.objects.select_related("person")
        .filter(company=company, is_active=True)
        .order_by("role", "person__full_name")
    )
    owners_count = memberships.filter(role=CompanyMembership.Role.OWNER).count()
    employees_count = memberships.filter(role=CompanyMembership.Role.EMPLOYEE).count()
    partners_count = memberships.filter(role=CompanyMembership.Role.PARTNER).count()
    active_people_count = memberships.values("person_id").distinct().count()

    context = {
        "company": company,
        "memberships": memberships,
        "can_manage_company": can_manage_company(request.user, company),
        "owners_count": owners_count,
        "employees_count": employees_count,
        "partners_count": partners_count,
        "active_people_count": active_people_count,
    }
    return render(request, "core/dashboard.html", context)


@login_required
def add_person(request):
    company = get_current_company(request.user)
    if company is None:
        logout(request)
        return redirect("accounts:login")

    if not can_manage_company(request.user, company):
        raise PermissionDenied

    hierarchy_level_form = HierarchyLevelForm(company=company)
    job_position_form = JobPositionForm(company=company)
    open_modal = None

    if request.method == "POST" and request.POST.get("action") == "create_hierarchy_level":
        form = CompanyPersonForm(company=company)
        hierarchy_level_form = HierarchyLevelForm(request.POST, company=company)
        if hierarchy_level_form.is_valid():
            create_hierarchy_level(company=company, data=hierarchy_level_form.cleaned_data)
            return redirect("core:add_person")
        open_modal = "hierarchy-level"
    elif request.method == "POST" and request.POST.get("action") == "create_job_position":
        form = CompanyPersonForm(company=company)
        job_position_form = JobPositionForm(request.POST, company=company)
        if job_position_form.is_valid():
            create_job_position(company=company, data=job_position_form.cleaned_data)
            return redirect("core:add_person")
        open_modal = "job-position"
    elif request.method == "POST":
        form = CompanyPersonForm(request.POST, company=company)
        if form.is_valid():
            form.save()
            return redirect("core:dashboard")
    else:
        form = CompanyPersonForm(company=company)

    return render(
        request,
        "core/person_form.html",
        {
            "company": company,
            "form": form,
            "hierarchy_level_form": hierarchy_level_form,
            "job_position_form": job_position_form,
            "open_modal": open_modal,
        },
    )
