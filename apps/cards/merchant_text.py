"""The merchant's reminder on their phone: the same days as the email (merchant_mail.step_for: the admin's days before the money is needed,
the day itself, and again while it's late), by SMS or WhatsApp — whichever is picked for them (Merchant.text_via).

It goes through core/texting.py, so nothing is sent until an admin has turned that way on, and it costs money: each step goes once
(Merchant.text_sent), one that didn't go is tried again after an hour, three times at most. The daily card check runs it, beside the emails.
"""
from datetime import timedelta

from django.core.cache import cache
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.core import texting
from apps.core.templatetags.ui import money

from . import merchant_mail as mm
from . import services as sv
from .models import Merchant

TRIES = 3


def can_text(m, ways=None):
    return bool(m.text_via and m.is_active and texting.number(m.phone) and m.text_via in (texting.ways() if ways is None else ways))


def _plain(amount):
    return money(amount).replace("৳", "").strip()


def words(user, row, step):
    """The SMS: short, since each 70 letters of Bangla (160 of English) is paid as one."""
    s = texting._settings()
    with translation.override(s.text_lang):
        v = {"m": row.merchant.name, "who": mm._who(user), "a": _plain(row.owed), "d": date_format(row.needed_by, "j F")}
        if step.kind == "late":
            return _("%(m)s, Tk %(a)s was needed by %(d)s to pay a card bill. Please send it today. - %(who)s") % v
        if step.kind == "today":
            return _("%(m)s, Tk %(a)s is needed today to pay a card bill. Thank you. - %(who)s") % v
        return _("%(m)s, Tk %(a)s is needed by %(d)s to pay a card bill. Thank you. - %(who)s") % v


def values(user, row):
    """What fills the WhatsApp template (texting.TEMPLATE)."""
    with translation.override("bn" if texting._settings().wa_lang.startswith("bn") else "en"):
        return [row.merchant.name, mm._who(user), _plain(row.owed), date_format(row.needed_by, "j F Y")]


def send(user, row, step, today):
    m = row.merchant
    r = texting.send(m.text_via, m.phone, words(user, row, step) if m.text_via == texting.SMS else "",
                     values(user, row) if m.text_via == texting.WHATSAPP else ())
    if r.ok:
        _remember(m, step.key, today)
    return r


def send_promise(user, late):
    """The time they said has passed (promise.py): the same way, with that time in it. A Result."""
    from .promise import when_text

    m, s = late.merchant, texting._settings()
    if m.text_via == texting.SMS:
        with translation.override(s.text_lang):
            text = _("%(m)s, you said Tk %(a)s would be back by %(t)s. Please send it today. - %(who)s") % {
                "m": m.name, "a": _plain(late.amount), "t": when_text(late.at), "who": mm._who(user)}
        return texting.send(m.text_via, m.phone, text, ())
    with translation.override("bn" if s.wa_lang.startswith("bn") else "en"):
        return texting.send(m.text_via, m.phone, "", [m.name, mm._who(user), _plain(late.amount), when_text(late.at)])


def send_soon(user, near):
    """A few hours before the time they said (promise.run_soon)."""
    from .promise import when_text

    m, s = near.merchant, texting._settings()
    if m.text_via == texting.SMS:
        with translation.override(s.text_lang):
            text = _("%(m)s, a reminder: Tk %(a)s by %(t)s, as you said. Thank you. - %(who)s") % {
                "m": m.name, "a": _plain(near.amount), "t": when_text(near.at), "who": mm._who(user)}
        return texting.send(m.text_via, m.phone, text, ())
    with translation.override("bn" if s.wa_lang.startswith("bn") else "en"):
        return texting.send(m.text_via, m.phone, "", [m.name, mm._who(user), _plain(near.amount), when_text(near.at)])


def run(user, today=None):
    """Today's reminders to this person's merchants on their phones. Returns how many went."""
    today, ways = today or timezone.localdate(), texting.ways()
    if not ways or not Merchant.objects.filter(user=user, is_active=True, text_via__in=ways).exclude(phone="").exists():
        return 0
    from . import claims

    conf, n = mm.settings(), 0
    rows = sv.merchant_rows(user, today)
    said = {w.merchant.pk for w in claims.waiting(rows)}         # they say it's given: your answer first
    for row in rows:
        m = row.merchant
        st = mm.step_for(row, today, conf) if can_text(m, ways) and m.pk not in said else None
        if st is None or st.key in (m.text_sent or {}):
            continue
        tries = f"mtext:{m.pk}:{st.key}"
        if cache.get(tries, 0) >= TRIES or not cache.add(f"{tries}:wait", 1, 60 * 60):
            continue
        cache.set(tries, cache.get(tries, 0) + 1, 60 * 60 * 24)
        n += send(user, row, st, today).ok
    return n


def send_now(user, row, today=None):
    """The merchant page's button. A Result, or None when there's nothing to remind of."""
    today = today or timezone.localdate()
    if row.owed <= 0 or not row.needed_by:
        return None
    left = (row.needed_by - today).days
    return send(user, row, mm.Step(f"{row.needed_by.isoformat()}:now{today.isoformat()}", "late" if left < 0 else "today" if left == 0 else "before", left), today)


def last_sent(m):
    return max((m.text_sent or {}).values(), default=None)


def _remember(m, key, today):
    cutoff = (today - timedelta(days=mm.KEEP_DAYS)).isoformat()
    sent = {k: v for k, v in (Merchant.objects.get(pk=m.pk).text_sent or {}).items() if v >= cutoff}
    sent[key] = today.isoformat()
    Merchant.objects.filter(pk=m.pk).update(text_sent=sent)
    m.text_sent = sent
