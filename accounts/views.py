from django.contrib.auth import login
from django.contrib.auth.views import LoginView, LogoutView
from django.db import transaction
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views.generic.edit import FormView

from .forms import CompanyAuthenticationForm, CompanyRegistrationForm


class CompanyLoginView(LoginView):
    authentication_form = CompanyAuthenticationForm
    redirect_authenticated_user = True
    template_name = "accounts/login.html"

    def get_success_url(self):
        return reverse_lazy("core:dashboard")


class CompanyLogoutView(LogoutView):
    next_page = reverse_lazy("accounts:login")


class CompanyRegisterView(FormView):
    form_class = CompanyRegistrationForm
    template_name = "accounts/register.html"
    success_url = reverse_lazy("core:dashboard")

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect("core:dashboard")
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        with transaction.atomic():
            owner = form.save()

        login(self.request, owner, backend="accounts.backends.CompanyEmailBackend")
        return redirect(self.get_success_url())
