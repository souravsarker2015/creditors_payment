"""••• instead of money in what leaves the app: emails and notifications on the phone (UserProfile.hide_amounts_out).

  * Emails: mailer.Backend hands every message here before it goes out or to the worker, so an email added later is covered
    by itself. A message to someone with the switch on gets ৳••• in its subject and text, and a line saying why.
  * A merchant's email keeps its amounts (they need them); the owner's own copy of it (bcc) goes apart, masked.
  * Notifications: push.send, and the pop-ups of an open page (notifications.views.count_view).
  * Files attached to an email stay as they are, and so does the bell inside the app: the eye hides those (static/js/amounts.js).

The pattern is the same as in amounts.js: a ৳ or $ and the number after it.
"""
import copy
import logging
import re

from django.db.models.functions import Lower
from django.utils import translation
from django.utils.translation import gettext as _

log = logging.getLogger(__name__)
MONEY = re.compile(r"((?:[৳$]|&#2547;)(?:\s|&nbsp;)?)[\d০-৯](?:[\d০-৯,]*[\d০-৯])?(?:\.[\d০-৯]+)?(?:\s?(?:K|M|B|L|Cr)(?![A-Za-z]))?")


def mask(text):
    """"Pay ৳1,25,000 by 5 Jan" → "Pay ৳••• by 5 Jan"."""
    return MONEY.sub(r"\1•••", str(text)) if text else text


def hides(user):
    """Does this person want ••• in what is sent to them?"""
    from apps.accounts.models import UserProfile

    return UserProfile.objects.filter(user=user, hide_amounts_out=True).exists()


# ── Emails ──────────────────────────────────────────────────────────────────

def _language_of(addresses):
    """{address in small letters: language} of those who hide amounts."""
    from apps.accounts.models import UserProfile

    if not addresses:
        return {}
    rows = UserProfile.objects.filter(hide_amounts_out=True, user__is_active=True).annotate(to=Lower("user__email")).filter(to__in=addresses)
    return dict(rows.values_list("to", "language"))


def _address(text):
    """"Karim <karim@example.com>" → karim@example.com."""
    from email.utils import parseaddr

    return parseaddr(str(text))[1].lower()


def _masked(msg, language):
    """The message with ••• for its amounts. The same one when it says none."""
    subject, body = mask(msg.subject), mask(msg.body)
    pages = [(mask(content), kind) if kind == "text/html" else (content, kind) for content, kind in getattr(msg, "alternatives", None) or []]
    if subject == str(msg.subject) and body == str(msg.body) and all(a[0] == b[0] for a, b in zip(pages, getattr(msg, "alternatives", None) or [])):
        return msg
    out = copy.copy(msg)
    with translation.override(language or "en"):
        why = _("Amounts are hidden because you asked for it. Open FinTrack to see them.")
    out.subject, out.body = subject, f"{body.rstrip()}\n\n{why}\n" if msg.content_subtype == "plain" else body
    line = f'<p style="max-width:600px;margin:12px auto 0;font:12px/1.5 Arial,sans-serif;color:#6b7280;text-align:center;">{why}</p>'
    if pages:
        out.alternatives = []
        for content, kind in pages:
            if kind == "text/html":
                content = content.replace("</body>", line + "</body>", 1) if "</body>" in content else content + line
            out.attach_alternative(content, kind)
    return out


def emails(messages):
    """The messages as they should go: masked for those who asked, and their copy of someone else's email apart."""
    try:
        languages = _language_of({_address(a) for m in messages for a in [*m.to, *m.cc, *m.bcc]})
        if not languages:
            return messages
        out = []
        for m in messages:
            people = [_address(a) for a in m.to]
            if people and all(p in languages for p in people):
                out.append(_masked(m, languages[people[0]]))
                continue
            copies = [a for a in m.bcc if _address(a) in languages]
            if copies:
                rest = copy.copy(m)
                rest.bcc = [a for a in m.bcc if a not in copies]
                out.append(rest)
                for a in copies:
                    own = copy.copy(m)
                    own.to, own.cc, own.bcc = [a], [], []
                    out.append(_masked(own, languages[_address(a)]))
            else:
                out.append(m)
        return out
    except Exception:  # noqa: BLE001 — an email with amounts is better than none
        log.exception("hiding the amounts in an email")
        return messages
