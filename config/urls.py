"""
Root URL configuration for creditors_payment project.

Add app-level URL includes below.
"""

from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static

from apps.core import loan_paper
from apps.core.let_go import let_go_view
from apps.core.pwa import favicon_view, manifest_view, offline_view, robots_view, service_worker_view
from apps.core.receipts import receipt_view
from apps.core.search import search_view
from apps.core.server_status import health_api_view, status_api_view
from apps.accounts import views as account_views
from apps.overview import extra_money as overview_extra
from apps.overview import no_income as overview_no_income
from apps.overview import pay_me_back as overview_pay_me_back
from apps.overview import people as overview_people
from apps.overview import on_time as overview_on_time
from apps.overview import pay_back as overview_pay_back
from apps.overview import room as overview_room
from apps.overview import remind as overview_remind
from apps.overview import week as overview_week
from apps.overview import year as overview_year
from apps.overview import report as overview_report
from apps.overview import views as overview_views

urlpatterns = [
    path("admin/login/", account_views.admin_login_redirect),  # sign in through the app (two-step sign-in)
    path("admin/", admin.site.urls),
    # Installable app: must live at the root so the service worker covers every page.
    path("manifest.webmanifest", manifest_view, name="manifest"),
    path("sw.js", service_worker_view, name="service_worker"),
    path("favicon.ico", favicon_view, name="favicon"),
    path("robots.txt", robots_view, name="robots"),
    path("offline/", offline_view, name="offline"),
    path("", overview_views.networth_view, name="home"),  # Home: the personal side starts here
    path("record/<slug:kind>/", overview_views.pick_view, name="pick"),
    path("help/", overview_views.help_view, name="help"),
    path("upcoming/", overview_views.upcoming_view, name="upcoming"),
    path("upcoming/reminders/", overview_views.reminders_view, name="money_reminders"),
    path("week/", overview_week.week_view, name="week"),
    path("year/", overview_year.year_view, name="year"),
    path("year/budgets/", overview_year.year_budgets_view, name="year_budgets"),
    path("report/", overview_report.report_view, name="money_report"),
    path("people/", overview_people.people_view, name="people"),
    path("people/set-off/", overview_people.set_off_view, name="people_set_off"),
    path("people/on-time/", overview_on_time.on_time_view, name="people_on_time"),
    path("people/on-time/me/", overview_on_time.on_time_view, {"me": True}, name="people_on_time_me"),
    path("people/pay-back/", overview_pay_back.pay_back_view, name="pay_back"),
    path("people/pay-back/save/", overview_pay_back.pay_back_save_view, name="pay_back_save"),
    path("people/pay-back/told/<slug:kind>/<int:pk>/", overview_pay_back.told_view, name="pay_back_told"),
    path("people/pay-back/agree/<slug:kind>/<int:pk>/", overview_pay_back.agree_view, name="pay_back_agree"),
    path("people/pay-me-back/", overview_pay_me_back.pay_me_back_view, name="pay_me_back"),
    path("people/extra/", overview_extra.extra_view, name="extra_money"),
    path("people/extra/save/", overview_extra.extra_save_view, name="extra_money_save"),
    path("upcoming/no-income/", overview_no_income.no_income_view, name="no_income"),
    path("upcoming/no-income/save/", overview_no_income.no_income_save_view, name="no_income_save"),
    path("people/let-go/<slug:kind>/<int:pk>/", let_go_view, name="people_let_go"),
    path("people/paper/<slug:kind>/new/<int:pk>/", loan_paper.new_view, name="loan_paper_new"),
    path("people/paper/<slug:kind>/<int:pk>/", loan_paper.paper_view, name="loan_paper"),
    path("people/paper/<slug:kind>/<int:pk>/edit/", loan_paper.edit_view, name="loan_paper_edit"),
    path("people/paper/<slug:kind>/<int:pk>/pdf/", loan_paper.pdf_view, name="loan_paper_pdf"),
    path("people/paper/<slug:kind>/<int:pk>/photo/", loan_paper.photo_view, name="loan_paper_photo"),
    path("people/paper/<slug:kind>/<int:pk>/delete/", loan_paper.delete_view, name="loan_paper_delete"),
    path("people/room/", overview_room.room_view, name="people_room"),
    path("people/remind/", overview_remind.remind_view, name="people_remind"),
    path("people/remind/<slug:kind>/<int:pk>/", overview_remind.reminded_view, name="people_reminded"),
    path("people/promise/<slug:kind>/<int:pk>/", overview_remind.promise_view, name="people_promise"),
    path("people/contact/<slug:kind>/<int:pk>/delete/", overview_remind.contact_delete_view, name="people_contact_delete"),
    path("", include("apps.creditors.urls")),
    path("networth/", include("apps.overview.urls")),
    path("debtors/", include("apps.debtors.urls")),
    path("accounts/", include("apps.accounts.urls")),
    path("income/", include("apps.income.urls")),
    path("expense/", include("apps.expense.urls")),
    path("contributors/", include("apps.contributors.urls")),
    path("household/", include("apps.household.urls")),
    path("shops/", include("apps.shops.urls")),
    path("core/", include("apps.core.urls")),
    path("backup/", include("apps.core.backup_urls")),  # whole-system backup & restore (site admins)
    path("budgets/", include("apps.budgets.urls")),
    path("goals/", include("apps.goals.urls")),
    path("trash/", include("apps.trash.urls")),
    path("wallets/", include("apps.wallets.urls")),
    path("plans/", include("apps.plans.urls")),
    path("zakat/", include("apps.zakat.urls")),
    path("notifications/", include("apps.notifications.urls")),  # the bell in the top bar
    path("api/status/", status_api_view, name="api_status"),  # server status for admins (off until turned on)
    path("api/health/", health_api_view, name="api_health"),  # up or not, for an uptime monitor
    path("cards/", include("apps.cards.urls")),  # credit cards, and the bKash/Nagad/Rocket money that goes through them
    path("search/", search_view, name="search"),
    path("receipts/<slug:kind>/<int:pk>/", receipt_view, name="receipt_view"),
    path("business/", include("apps.business.urls")),  # business module
    path("work/", include("apps.productivity.urls")),  # productivity: time tracker, tasks, notes…
]

# Serve media files in development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# django-debug-toolbar URLs (dev only)
if settings.DEBUG:
    try:
        import debug_toolbar

        urlpatterns += [path("__debug__/", include(debug_toolbar.urls))]
    except ImportError:
        pass
