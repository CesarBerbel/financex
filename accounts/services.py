from django.db import transaction

from .models import CompanyMembership, User


@transaction.atomic
def add_or_update_company_person(*, company, data, existing_person=None):
    person = existing_person

    if person is None:
        person = User.objects.create_person(
            email=data["email"],
            nif=data["nif"],
            full_name=data["full_name"],
            phone=data.get("phone", ""),
        )
    else:
        person.email = data["email"]
        person.full_name = data["full_name"]
        person.phone = data.get("phone", "")
        person.save(update_fields=["email", "full_name", "phone"])

    password = data.get("password1")
    if password:
        person.set_password(password)
        person.save(update_fields=["password"])

    job_position = data.get("job_position")

    for role in data["roles"]:
        membership_defaults = {"is_active": True}
        if role == CompanyMembership.Role.EMPLOYEE:
            membership_defaults["job_position"] = job_position

        membership, _ = CompanyMembership.objects.get_or_create(
            company=company,
            person=person,
            role=role,
            defaults=membership_defaults,
        )

        fields_to_update = []
        if not membership.is_active:
            membership.is_active = True
            membership.ended_at = None
            fields_to_update.extend(["is_active", "ended_at"])

        if role == CompanyMembership.Role.EMPLOYEE and membership.job_position_id != job_position.id:
            membership.job_position = job_position
            fields_to_update.append("job_position")

        if fields_to_update:
            membership.save(update_fields=fields_to_update)

    return person
