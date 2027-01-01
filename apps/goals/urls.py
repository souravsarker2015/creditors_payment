from django.urls import path

from . import big_costs, samity, views

urlpatterns = [
    path("", views.goal_list_view, name="goal_list"),
    path("new/", views.goal_create_view, name="goal_create"),
    path("<int:pk>/", views.goal_detail_view, name="goal_detail"),
    path("<int:pk>/edit/", views.goal_edit_view, name="goal_edit"),
    path("<int:pk>/add/", views.entry_create_view, name="goal_entry_create"),
    path("<int:pk>/toggle-active/", views.goal_toggle_active_view, name="goal_toggle_active"),
    path("<int:pk>/delete/", views.goal_delete_view, name="goal_delete"),
    path("<int:pk>/autosave/", views.autosave_save_view, name="goal_autosave"),
    path("<int:pk>/autosave/toggle/", views.autosave_toggle_view, name="goal_autosave_toggle"),
    path("<int:pk>/autosave/delete/", views.autosave_delete_view, name="goal_autosave_delete"),
    path("entries/<int:pk>/edit/", views.entry_edit_view, name="goal_entry_edit"),
    path("entries/<int:pk>/delete/", views.entry_delete_view, name="goal_entry_delete"),
    path("samity/", samity.list_view, name="samity_list"),
    path("samity/new/", samity.create_view, name="samity_create"),
    path("samity/<int:pk>/", samity.detail_view, name="samity_detail"),
    path("samity/<int:pk>/edit/", samity.edit_view, name="samity_edit"),
    path("samity/<int:pk>/turns/", samity.turns_view, name="samity_turns"),
    path("samity/<int:pk>/toggle-active/", samity.toggle_view, name="samity_toggle"),
    path("samity/<int:pk>/delete/", samity.delete_view, name="samity_delete"),
    path("samity/entries/<int:pk>/edit/", samity.entry_edit_view, name="samity_entry_edit"),
    path("samity/entries/<int:pk>/delete/", samity.entry_delete_view, name="samity_entry_delete"),
    path("big-costs/", big_costs.big_costs_view, name="big_costs"),
    path("big-costs/new/", big_costs.create_view, name="big_cost_create"),
    path("big-costs/put/", big_costs.put_view, name="big_cost_put"),
    path("big-costs/<int:pk>/edit/", big_costs.edit_view, name="big_cost_edit"),
    path("big-costs/<int:pk>/paid/", big_costs.paid_view, name="big_cost_paid"),
    path("big-costs/<int:pk>/delete/", big_costs.delete_view, name="big_cost_delete"),
]
