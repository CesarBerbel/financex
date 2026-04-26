from django.urls import path

from .views import CompanyLoginView, CompanyLogoutView, CompanyRegisterView

app_name = "accounts"

urlpatterns = [
    path("login/", CompanyLoginView.as_view(), name="login"),
    path("cadastro/", CompanyRegisterView.as_view(), name="register"),
    path("logout/", CompanyLogoutView.as_view(), name="logout"),
]
