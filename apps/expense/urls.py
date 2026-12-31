from django.urls import path
from . import views, warranties

urlpatterns = [
    path("dashboard/", views.dashboard_view, name="expense_dashboard"),
    path("expenses/", views.expense_list_view, name="expense_list"),
    path("expenses/add/", views.expense_create_view, name="expense_create"),
    path("expenses/import/", views.expense_import_view, name="expense_import"),
    path("expenses/import/template/", views.expense_import_template_view, name="expense_import_template"),
    path("expenses/<int:pk>/copy/", views.expense_copy_view, name="expense_copy"),
    path("expenses/<int:pk>/edit/", views.expense_edit_view, name="expense_edit"),
    path("expenses/<int:pk>/delete/", views.expense_delete_view, name="expense_delete"),
    path("categories/", views.category_list_view, name="category_list"),
    path("categories/add/", views.category_create_view, name="category_create"),
    path("categories/<int:pk>/edit/", views.category_edit_view, name="category_edit"),
    path("categories/<int:pk>/merge/", views.category_merge_view, name="category_merge"),
    path("categories/<int:pk>/toggle-active/", views.category_toggle_active_view, name="category_toggle_active"),
    path("categories/import/", views.category_import_view, name="category_import"),
    path("categories/import/template/", views.category_import_template_view, name="category_import_template"),
    path("warranties/", warranties.list_view, name="warranty_list"),
    path("warranties/add/", warranties.create_view, name="warranty_create"),
    path("warranties/<int:pk>/edit/", warranties.edit_view, name="warranty_edit"),
    path("warranties/<int:pk>/delete/", warranties.delete_view, name="warranty_delete"),
    path("recurring/", views.recurring_expense_list_view, name="recurring_expense_list"),
    path("recurring/add/", views.recurring_expense_create_view, name="recurring_expense_create"),
    path("recurring/<int:pk>/edit/", views.recurring_expense_edit_view, name="recurring_expense_edit"),
    path("recurring/<int:pk>/toggle/", views.recurring_expense_toggle_view, name="recurring_expense_toggle"),
    path("recurring/<int:pk>/delete/", views.recurring_expense_delete_view, name="recurring_expense_delete"),
]
