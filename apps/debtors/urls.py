from django.urls import path
from . import split, views

urlpatterns = [
    path("dashboard/", views.dashboard_view, name="debtor_dashboard"),
    path("debtors/", views.debtor_list_view, name="debtor_list"),
    path("debtors/add/", views.debtor_create_view, name="debtor_create"),
    path("debtors/import/", views.debtor_import_view, name="debtor_import"),
    path("debtors/import/template/", views.debtor_import_template_view, name="debtor_import_template"),
    path("debtors/categories/", views.debtor_categories_view, name="debtor_categories"),
    path("debtors/<int:pk>/", views.debtor_detail_view, name="debtor_detail"),
    path("debtors/<int:pk>/toggle-active/", views.debtor_toggle_active_view, name="debtor_toggle_active"),
    path("debtors/<int:pk>/delete/", views.debtor_delete_view, name="debtor_delete"),
    path("debtors/<int:pk>/edit/", views.debtor_edit_view, name="debtor_edit"),
    path("debtors/<int:pk>/statement/", views.debtor_statement_view, name="debtor_statement"),
    path("split/", split.list_view, name="split_list"),
    path("split/new/", split.create_view, name="split_new"),
    path("split/<int:pk>/", split.detail_view, name="split_detail"),
    path("split/<int:pk>/edit/", split.edit_view, name="split_edit"),
    path("split/<int:pk>/delete/", split.delete_view, name="split_delete"),
    path("transactions/<int:pk>/edit/", views.transaction_edit_view, name="debtor_transaction_edit"),
    path("transactions/<int:pk>/delete/", views.transaction_delete_view, name="debtor_transaction_delete"),
]
