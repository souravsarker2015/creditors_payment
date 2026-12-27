from .models import AccentTheme, BackgroundTheme, ThemeMode, UserProfile, ViewMode


def user_preferences(request):
    """Expose the current user's theme/accent/background preference to every template.

    Falls back to the light/teal defaults for anonymous users (language for
    anonymous users is already handled by Django's own i18n machinery via
    ``LANGUAGE_CODE`` in the request).
    """
    if request.user.is_authenticated:
        profile, _ = UserProfile.objects.get_or_create(user=request.user)
        return {
            "user_theme_mode": profile.theme_mode,
            "user_accent": profile.accent,
            "user_background": profile.background,
            "background_choices": BackgroundTheme.choices,
            "user_view_mode": profile.view_mode,
            "view_mode_choices": ViewMode.choices,
        }
    return {
        "user_theme_mode": ThemeMode.LIGHT,
        "user_accent": AccentTheme.TEAL,
        "user_background": BackgroundTheme.PAPER,
        "background_choices": BackgroundTheme.choices,
        "user_view_mode": ViewMode.WEB,
    }


def quick_lock(request):
    """Is the quick lock on for this device, and may a fingerprint open it? (set by QuickLockMiddleware)"""
    lock = getattr(request, "quick_lock", None)
    if lock is None:
        return {}
    from . import passkeys

    return {"quick_lock": lock, "quick_lock_row": request.locked_row,
            "quick_lock_pass": passkeys.possible(request) and request.user.passkeys.filter(site=passkeys.site(request)).exists()}
