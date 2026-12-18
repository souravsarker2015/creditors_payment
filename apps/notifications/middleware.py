"""Without the background worker: the check for what needs you runs after the first page each hour, once the
page is on its way (as the card warnings do) — so no page waits for it. With the worker on, it does nothing."""
import logging

from django.utils import timezone

log = logging.getLogger(__name__)


def wanted(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or request.method != "GET":
        return False
    from apps.core import jobs
    from apps.core.flow import once_an_hour

    if not jobs.pages_do_it():          # the worker checks every hour for everyone
        return False
    return once_an_hour(f"notify-scan:{user.pk}:{timezone.localdate()}:{timezone.localtime().hour}")


class NotificationMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if response.status_code == 200 and "text/html" in response.get("Content-Type", "") \
                and not request.headers.get("X-FT-More") and not request.headers.get("HX-Request") \
                and not request.headers.get("X-FT-Warm") and request.headers.get("Sec-Purpose", "") != "prefetch":
            try:
                if wanted(request):
                    user = request.user
                    response._resource_closers.append(lambda: _after(user))
            except Exception:  # noqa: BLE001
                log.exception("notifications check")
        return response


def _after(user):
    from .services import prune, scan

    try:
        prune(user=user)                # the worker's daily upkeep does this for everyone when it runs
        scan(user)
    except Exception:  # noqa: BLE001 — never break the page
        log.exception("notifications for user %s", user.pk)
