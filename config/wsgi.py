"""
WSGI config for creditors_payment project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.1/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

application = get_wsgi_application()

from django.conf import settings  # noqa: E402

if not settings.DEBUG:                  # (runserver starts again at every saved file)
    from apps.core import warmup

    warmup.start()
