"""What a public site writes down. With DEBUG off Django says nothing unless told to: errors and pages not found
go to stderr, which PythonAnywhere keeps in the site's error log."""

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "django": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        # Robots knocking with a made-up address (the server's bare IP, "example.com"): refused with a 400, and each used
        # to leave a whole traceback here, hiding the errors that matter.
        "django.security.DisallowedHost": {"handlers": [], "level": "CRITICAL", "propagate": False},
    },
}
