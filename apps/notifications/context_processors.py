def bell(request):
    """The bell in the top bar: how many are unread, and how often a page asks again (the admin's choice)."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    from apps.accounts.models import ServerSettings

    from .models import Notification

    s = ServerSettings.current()
    if not s.notify_on:
        return {"bell": None}
    return {"bell": {"unread": Notification.objects.filter(user=user, read_at__isnull=True).count(), "poll": s.notify_poll,
                     "push_key": s.push_public if s.push_on else ""}}
