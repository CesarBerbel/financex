from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


class CompanyEmailBackend(ModelBackend):
    """Autentica staff no admin e pessoas vinculadas no sistema."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        UserModel = get_user_model()
        email = username or kwargs.get(UserModel.USERNAME_FIELD)

        if email is None or password is None:
            return None

        users = UserModel._default_manager.filter(email__iexact=email)

        if request and request.path.startswith("/admin/"):
            users = users.filter(is_staff=True)
        else:
            users = users.filter(
                account_type=UserModel.AccountType.INDIVIDUAL,
                person_memberships__is_active=True,
            ).distinct()

        for user in users:
            if user.check_password(password) and self.user_can_authenticate(user):
                return user

        if not users.exists():
            UserModel().set_password(password)

        return None
