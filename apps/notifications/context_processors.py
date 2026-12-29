def bell(request):
    """The bell in the top bar: how many are unread, and how often a page asks again (the admin's choice)."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    from apps.accounts.models import ServerSettings

    from django.db.models import Count, Q

    from .models import Level, Notification

    s = ServerSettings.current()
    if not s.notify_on:
        return {"bell": None}
    n = Notification.objects.filter(user=user, read_at__isnull=True).aggregate(all=Count("pk"), urgent=Count("pk", filter=Q(level=Level.CRITICAL)))
    return {"bell": {"unread": n["all"], "urgent": n["urgent"], "poll": s.notify_poll,
                     "push_key": s.push_public if s.push_on else ""}}
