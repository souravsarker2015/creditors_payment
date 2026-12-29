from django.urls import path

from . import check, match, sms_balance, views

urlpatterns = [
    path("", views.wallet_list_view, name="wallet_list"),
    path("add/", views.wallet_form_view, name="wallet_create"),
    path("check/", check.check_view, name="wallet_check"),
    path("check/read/", sms_balance.read_view, name="wallet_check_read"),
    path("corrections/<int:pk>/delete/", views.adjustment_delete_view, name="wallet_adjustment_delete"),
    path("<int:pk>/", views.wallet_detail_view, name="wallet_detail"),
    path("<int:pk>/edit/", views.wallet_form_view, name="wallet_edit"),
    path("match/", match.start_view, name="wallet_match_start"),
    path("<int:pk>/match/", match.match_view, name="wallet_match"),
    path("<int:pk>/correct/", views.correct_balance_view, name="wallet_correct"),
    path("<int:pk>/toggle/", views.wallet_toggle_view, name="wallet_toggle"),
    path("<int:pk>/delete/", views.wallet_delete_view, name="wallet_delete"),
    path("transfer/", views.transfer_form_view, name="wallet_transfer"),
    path("transfer/<int:pk>/edit/", views.transfer_form_view, name="wallet_transfer_edit"),
    path("transfer/<int:pk>/delete/", views.transfer_delete_view, name="wallet_transfer_delete"),
]
