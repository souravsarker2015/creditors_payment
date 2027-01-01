from django.urls import path
from . import gifts, views

urlpatterns = [
    path('', views.contributor_dashboard, name='contributor_dashboard'),
    path('list/', views.contributor_list, name='contributor_list'),
    path('add/', views.contributor_create, name='contributor_create'),
    path('import/', views.contributor_import_view, name='contributor_import'),
    path('import/template/', views.contributor_import_template_view, name='contributor_import_template'),
    path('categories/', views.contributor_categories_view, name='contributor_categories'),
    path("<int:pk>/toggle-active/", views.contributor_toggle_active_view, name="contributor_toggle_active"),
    path('<int:pk>/edit/', views.contributor_update, name='contributor_update'),
    path('<int:pk>/delete/', views.contributor_delete, name='contributor_delete'),
    path('<int:pk>/', views.contributor_detail, name='contributor_detail'),
    path("gifts/", gifts.book_view, name="gift_book"),
    path("gifts/new/", gifts.create_view, name="gift_new"),
    path("gifts/occasion/", gifts.event_view, name="gift_event"),
    path("gifts/<int:pk>/edit/", gifts.edit_view, name="gift_edit"),
    path("gifts/<int:pk>/delete/", gifts.delete_view, name="gift_delete"),
    path("gifts/people/<int:pk>/", gifts.person_view, name="gift_person"),
    path("gifts/people/<int:pk>/edit/", gifts.person_edit_view, name="gift_person_edit"),
    path("gifts/people/<int:pk>/delete/", gifts.person_delete_view, name="gift_person_delete"),
    path('<int:pk>/statement/', views.contributor_statement_view, name='contributor_statement'),
    path('contribution/<int:pk>/edit/', views.contribution_update, name='contribution_edit'),
    path('contribution/<int:pk>/delete/', views.contribution_delete, name='contribution_delete'),
]
