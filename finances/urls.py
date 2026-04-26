from django.urls import path

from . import views

app_name = "finances"

urlpatterns = [
    path("financeiro/", views.dashboard, name="dashboard"),
    path("financeiro/contas/<int:account_id>/", views.account_detail, name="account_detail"),
    path(
        "financeiro/contas/<int:account_id>/importar-santander/",
        views.import_santander_statement,
        name="import_santander",
    ),
    path("financeiro/bancos/novo/", views.create_bank, name="create_bank"),
    path("financeiro/categorias/nova/", views.create_category, name="create_category"),
    path(
        "financeiro/subcategorias/nova/",
        views.create_subcategory,
        name="create_subcategory",
    ),
    path("financeiro/contas/nova/", views.create_account, name="create_account"),
    path("financeiro/cartoes/novo/", views.create_credit_card_view, name="create_credit_card"),
    path(
        "financeiro/cartoes/<int:card_id>/",
        views.credit_card_detail,
        name="credit_card_detail",
    ),
    path(
        "financeiro/cartoes/<int:card_id>/importar-santander/",
        views.import_santander_credit_card_statement,
        name="import_santander_credit_card",
    ),
    path(
        "financeiro/cartoes/gastos/novo/",
        views.create_credit_card_purchase_view,
        name="create_credit_card_purchase",
    ),
    path(
        "financeiro/cartoes/gastos/<int:purchase_id>/apagar/",
        views.delete_credit_card_purchase_view,
        name="delete_credit_card_purchase",
    ),
    path(
        "financeiro/cartoes/faturas/<int:invoice_id>/efetivar/",
        views.complete_credit_card_invoice_view,
        name="complete_credit_card_invoice",
    ),
    path(
        "financeiro/transacoes/<int:movement_id>/efetivar/",
        views.complete_movement,
        name="complete_movement",
    ),
    path(
        "financeiro/transacoes/<int:movement_id>/editar/",
        views.edit_movement,
        name="edit_movement",
    ),
    path(
        "financeiro/transacoes/<int:movement_id>/apagar/",
        views.delete_movement,
        name="delete_movement",
    ),
    path("financeiro/transacoes/nova/", views.create_movement, name="create_movement"),
    path("financeiro/transferencias/nova/", views.create_transfer_view, name="create_transfer"),
]
