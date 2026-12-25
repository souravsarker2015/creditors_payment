from django.urls import path

from . import views

urlpatterns = [
    path("", views.notification_list_view, name="notifications"),
    path("panel/", views.panel_view, name="notifications_panel"),
    path("count/", views.count_view, name="notifications_count"),
    path("read-all/", views.read_all_view, name="notifications_read_all"),
    path("clear/", views.clear_view, name="notifications_clear"),
    path("settings/", views.settings_view, name="notifications_settings"),
    path("push/", views.push_view, name="notifications_push"),
    path("push/test/", views.push_test_view, name="notifications_push_test"),
    path("push/<int:pk>/remove/", views.push_remove_view, name="notifications_push_remove"),
    path("<int:pk>/", views.open_view, name="notification_open"),
    path("<int:pk>/read/", views.read_view, name="notification_read"),
]
