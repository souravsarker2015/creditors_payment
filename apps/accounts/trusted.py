"""The trusted person: someone who can ask to look at your money if you can't use FinTrack for a long time (ill, travelling,
or worse), and you have some days to say no.

  * They only look. Never a sign-in, never a password: a page of its own with the parts the owner ticked (PARTS), what the
    owner wrote for them, and a PDF or Excel file of it. Two-step sign-in, the PIN and the password stay as they are.
  * They get a link by email, theirs alone (TrustedPerson.key). Every visit also needs a code sent to that same address, so a
    link passed on, or found in a browser, opens nothing.
  * They can ask only when the owner hasn't opened the app by hand for `quiet_days` (UserProfile.used_at, signins.mark_used).
  * The owner is told by email (with a "Don't allow" button that works without signing in), in the bell and on Home, again half
    way and on the last day (always a full day before it opens). No email out, no asking: the days never start behind the owner's back.
  * After `wait_days` it opens by itself only if the owner still hasn't used the app and has an email. An owner who is back
    answers for themself; until they do, it stays shut.
  * Open for the admin's number of days (SecuritySettings.trusted_look_days), and the owner can close it any time. After a "no"
    they can't ask again for REST_DAYS.
  * A practice run (practice, views_trusted.trusted_practice_view) walks them through all of it with made-up names and amounts:
    nothing real opens, nobody is asked, no day is counted. The owner sees that they finished it.
  * The admin can turn the whole thing off (SecuritySettings.trusted_people): then no link opens and no days run out.
"""
import logging
import secrets
import time
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from django.core.mail import EmailMultiAlternatives
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.formats import date_format, number_format
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from . import history, totp
from .models import EventKind, SecuritySettings, ServerSettings, TrustedPerson, UserProfile

log = logging.getLogger(__name__)
ZERO = Decimal("0.00")
MOST = 3                      # people one person can choose
REST_DAYS = 30                # after a "no"
CODES, SEEN = "trusted_codes", "trusted_seen"      # session: codes emailed lately · whose page this browser may look at
CODE_FOR, SEEN_FOR = 15 * 60, 2 * 60 * 60
SEND_AGAIN = 45

# What can be shown: key, name, what it says.
PARTS = [
    ("owed", gettext_lazy("Who owes me money"), gettext_lazy("People and card merchants, with their phone numbers and how much.")),
    ("owe", gettext_lazy("Who I owe money"), gettext_lazy("People, shops and family, with their phone numbers and how much.")),
    ("cards", gettext_lazy("My credit cards"), gettext_lazy("What is owed on each card and by when. Never a card number.")),
    ("wallets", gettext_lazy("My wallets"), gettext_lazy("Cash, bank and bKash: where the money is and how much.")),
    ("sheet", gettext_lazy("My “If something happens” sheet"), gettext_lazy("Who to call, your banks and where the papers are, as you wrote them there.")),
]
PRACTICE = "trusted_practice"      # session: {their key's digest: how far they are}


def on(policy=None):
    return (policy or SecuritySettings.load()).trusted_people


def new_key():
    return secrets.token_urlsafe(32)


# ── Where it stands ─────────────────────────────────────────────────────────

def last_used(user):
    """When the owner last opened the app by hand; before that was kept, their last sign-in."""
    used = UserProfile.objects.filter(user=user).values_list("used_at", flat=True).first()
    return used or max(filter(None, [user.last_login, user.date_joined]))


def _day(moment):
    return date_format(timezone.localtime(moment), "j M Y")


def state(t, policy=None, now=None):
    """idle · asked (the days are running) · held (the days are over, but the owner is back: they answer) · open · refused.
    Also sets t.state and what the pages say with it."""
    policy, now = policy or SecuritySettings.load(), now or timezone.now()
    t.until = None
    if t.answer == "yes" and t.answered_at + timedelta(days=policy.trusted_look_days) > now:
        t.state, t.until = "open", t.answered_at + timedelta(days=policy.trusted_look_days)
    elif t.answer == "no" and t.answered_at + timedelta(days=REST_DAYS) > now:
        t.state, t.until = "refused", t.answered_at + timedelta(days=REST_DAYS)
    elif t.asked_at and not t.answer:
        t.state = "asked" if t.opens_at > now else "held"
        t.until = t.opens_at
        t.left = max((timezone.localtime(t.opens_at).date() - timezone.localtime(now).date()).days, 0)
    else:
        t.state = "idle"
    return t.state


def of(user, policy=None):
    policy = policy or SecuritySettings.load()
    rows = list(user.trusted_people.all())
    names = {key: name for key, name, _text in PARTS}
    days = ServerSettings.current().practice_remind_days if rows else 0
    for t in rows:
        t.user = user
        state(t, policy)
        t.sees = [names[k] for k in t.shows if k in names]
        t.unfinished = t.state == "idle" and unfinished(t, days)
    return rows


def unfinished(t, days, now=None):
    """A practice run they were sent `days` ago or more, and never finished. After one that was finished, a second isn't chased."""
    return bool(days and t.practice_sent_at and t.practiced_at is None and t.practice_sent_at <= (now or timezone.now()) - timedelta(days=days))


def to_answer(user, policy=None):
    """For Home and the account page: someone who asked and waits, or who can look now. The one that needs an answer first."""
    policy = policy or SecuritySettings.load()
    if not policy.trusted_people:
        return None
    rows = [t for t in of(user, policy) if t.state in ("asked", "held", "open")]
    rows.sort(key=lambda t: (t.state == "open", t.until))
    return rows[0] if rows else None


def by_key(key):
    return TrustedPerson.objects.select_related("user").filter(key=key, user__is_active=True).first() if on() else None


def by_stop_key(key):
    return TrustedPerson.objects.select_related("user").filter(stop_key=key, user__is_active=True).first()


def owner_name(user):
    return user.get_full_name() or user.get_username()


# ── Emails ──────────────────────────────────────────────────────────────────

def _url(name, *args):
    from apps.business.core.summary import site_url

    return site_url() + reverse(name, args=args)


def _mail(to, name, subject, lines, *, button=("", ""), danger=False, foot="", code="", now=False):
    """One short email in the language that's on. now: right away, and a failure is raised."""
    from apps.core import mailer

    ctx = {"name": name, "subject": subject, "lines": lines, "button_text": button[0], "button_url": button[1], "danger": danger, "foot": foot, "code": code}
    msg = EmailMultiAlternatives(subject, render_to_string("accounts/email/trusted.txt", ctx), None, [to])
    msg.attach_alternative(render_to_string("accounts/email/trusted.html", ctx), "text/html")
    if now:
        with mailer.direct():
            msg.send()
        return True
    try:
        msg.send()
        return True
    except Exception:  # noqa: BLE001
        log.exception("Couldn't send an email about a trusted person of user %s", name)
        return False


def _tell_owner(t, subject, lines, *, stop=True, key="", now=False, needs=True):
    """The owner, by email and in the bell (and so on their phones)."""
    from apps.notifications import services as bell
    from apps.notifications.models import Kind, Level

    if t.user.email:
        _mail(t.user.email, owner_name(t.user), subject, lines, button=(_("Don't allow"), _url("trusted_stop", t.stop_key)) if stop else (_("Open FinTrack"), _url("home")),
              danger=stop, foot=_("They can only look, never change anything or sign in as you.") if stop else "", now=now)
    bell.add(t.user, Kind.SAFETY, subject, body=lines[0], url=reverse("trusted_people"), level=Level.CRITICAL if needs else Level.WARN,
             key=f"trusted:{t.pk}:{key}:{t.asked_at:%Y%m%d%H%M%S}" if t.asked_at else "")


def invite(t):
    """Their link, by email. False when it couldn't go."""
    who = owner_name(t.user)
    with translation.override(t.language):
        quiet = dict(TrustedPerson._meta.get_field("quiet_days").choices)[t.quiet_days]
        lines = [_("%(who)s chose you as their trusted person in FinTrack, the app they keep their money accounts in.") % {"who": who},
                 _("If something happens and they can't use it for %(time)s, you can ask to see what they owe, who owes them and where the money is. You can only look.") % {"time": quiet},
                 _("There's nothing to do now. Keep this email: the button is your way in, and yours alone.")]
        try:
            _mail(t.email, t.name, _("%(who)s trusts you with their accounts") % {"who": who}, lines, button=(_("Open your page"), _url("trusted_page", t.key)),
                  foot=_("Each time, we send a code to this address first. Don't know this person? Then leave this email alone."), now=True)
        except Exception:  # noqa: BLE001
            log.exception("Couldn't send a trusted person's link for user %s", t.user_id)
            return False
    TrustedPerson.objects.filter(pk=t.pk).update(told_at=timezone.now())
    return True


def practice(t):
    """An email that lets them try it, nothing real opened. False when it couldn't go."""
    who = owner_name(t.user)
    with translation.override(t.language):
        lines = [_("%(who)s is fine. This is only a practice, so that you know what to do if you ever need it.") % {"who": who},
                 _("It takes about two minutes: you get a code, ask to look, and see a page with made-up names and amounts. Nothing real opens, and nobody is asked anything.")]
        try:
            _mail(t.email, t.name, _("Practice: how to look at %(who)s's page one day") % {"who": who}, lines, button=(_("Start the practice"), _url("trusted_practice", t.key)),
                  foot=_("Keep the first email with your own link too: that's the one for a real day."), now=True)
        except Exception:  # noqa: BLE001
            log.exception("Couldn't send a practice run to a trusted person of user %s", t.user_id)
            return False
    TrustedPerson.objects.filter(pk=t.pk).update(practice_sent_at=timezone.now())
    return True


def practice_step(request, t):
    """ask · wait · open · done."""
    return (request.session.get(PRACTICE) or {}).get(_digest(t, "practice"), "ask")


def practice_go(request, t, step):
    request.session[PRACTICE] = {_digest(t, "practice"): step}


def practised(request, t):
    """They went through it to the end: the owner sees it on the list, and hears of the first time."""
    from apps.notifications import services as bell
    from apps.notifications.models import Kind, Level

    first = t.practiced_at is None
    t.practiced_at = timezone.now()
    TrustedPerson.objects.filter(pk=t.pk).update(practiced_at=t.practiced_at)
    history.add(request, t.user, EventKind.HELPER_TRIED, name=t.name)
    if first:
        with translation.override(_language(t.user)):
            bell.add(t.user, Kind.SAFETY, _("%(name)s finished the practice run") % {"name": t.name}, body=_("They know now what to do. Nothing real was opened."),
                     url=reverse("trusted_people"), level=Level.INFO, key=f"trusted:{t.pk}:practised")


def practice_parts(t):
    """A page like the real one, with made-up people and amounts, in the parts the owner ticked."""
    today = timezone.localdate()
    soon = date_format(today + timedelta(days=9), "j M Y")
    who = owner_name(t.user)
    made_up = {
        "owed": [Part("owed", _("People who owe %(who)s") % {"who": who}, [Row(_("Rahim, a made-up friend"), Decimal(12000), phone="01700-000001"), Row(_("Salma, a made-up cousin"), Decimal(3500), phone="01700-000002")], "arrow-down", "good")],
        "owe": [Part("owe", _("People %(who)s owes") % {"who": who}, [Row(_("A made-up grocery shop"), Decimal(2400), _("Shop"), "01700-000003")], "arrow-up", "critical")],
        "cards": [Part("cards", _("Credit cards"), [Row(_("A made-up bank's card"), Decimal(18000), _("Pay %(amount)s by %(day)s") % {"amount": _money(Decimal(15000)), "day": soon})], "cards", "critical")],
        "wallets": [Part("wallets", _("Where the money is"), [Row(_("A made-up bank account"), Decimal(45000)), Row(_("Cash at home"), Decimal(6000))], "wallet", "")],
        "sheet": [Part("call", _("Who to call"), [Row(_("Uncle Karim, made up"), None, _("He knows about the land papers"), "01700-000004")], "phone"),
                  Part("paper", _("Where the papers are"), [Row(_("Bank papers"), None, _("Blue folder, bedroom cupboard"))], "folder")],
    }
    return [p for key, _name, _text in PARTS if key in t.shows for p in made_up[key]]


# ── The code before anything is shown ───────────────────────────────────────

def _digest(t, code):
    return salted_hmac("fintrack-trusted", f"{t.key}:{code}", algorithm="sha256").hexdigest()


def known(request, t):
    """Did this browser type a code from their mailbox lately?"""
    at = (request.session.get(SEEN) or {}).get(_digest(t, "seen"), 0)
    return 0 <= time.time() - at < SEEN_FOR


def wait_to_send(request, t):
    rows = [r for r in request.session.get(CODES) or [] if r["t"] == t.pk]
    return max(int(SEND_AGAIN - (time.time() - rows[-1]["at"])), 0) if rows else 0


def sent(request, t):
    return any(r["t"] == t.pk and time.time() - r["at"] < CODE_FOR for r in request.session.get(CODES) or [])


def send_code(request, t):
    """"" when it went, else what to tell them."""
    from apps.core.ratelimit import conf, over

    if wait_to_send(request, t):
        return _("A code was sent just now. Wait %(n)s seconds before asking for another.") % {"n": wait_to_send(request, t)}
    if over("trusted-mail", t.pk, conf().get("limit_code_mail") or 5, 3600):
        return _("Too many codes were sent in the last hour. Try again later.")
    code = f"{secrets.randbelow(10 ** totp.DIGITS):0{totp.DIGITS}d}"
    try:
        _mail(t.email, t.name, _("%(code)s is your FinTrack code") % {"code": code},
              [_("Type it on the page of %(who)s that you have open.") % {"who": owner_name(t.user)}], code=code,
              foot=_("It works for %(n)s minutes. Never give this code to anyone.") % {"n": CODE_FOR // 60}, now=True)
    except Exception:  # noqa: BLE001
        log.exception("Couldn't email a code to a trusted person of user %s", t.user_id)
        return _("The email couldn't be sent. Try again in a minute.")
    rows = [r for r in request.session.get(CODES) or [] if time.time() - r["at"] < CODE_FOR]
    request.session[CODES] = (rows + [{"t": t.pk, "h": _digest(t, code), "at": time.time()}])[-3:]
    return ""


def check_code(request, t, code):
    """"" when it's right (this browser may look for two hours), else what to tell them."""
    from apps.core.ratelimit import over

    from .twofactor import max_tries

    code = totp.only_digits(code)
    if over("trusted-code", t.pk, max_tries() * 3, 3600):
        return _("Too many wrong codes. Try again in an hour.")
    rows = [r for r in request.session.get(CODES) or [] if r["t"] == t.pk and time.time() - r["at"] < CODE_FOR]
    if not any([constant_time_compare(r["h"], _digest(t, code)) for r in rows]):
        return _("That code isn't right. Use the newest one from your email.")
    request.session.pop(CODES, None)
    seen = {k: at for k, at in (request.session.get(SEEN) or {}).items() if time.time() - at < SEEN_FOR}
    request.session[SEEN] = seen | {_digest(t, "seen"): time.time()}
    return ""


# ── Asking and answering ────────────────────────────────────────────────────

def may_ask(t, policy=None, now=None):
    now = now or timezone.now()
    return state(t, policy, now) == "idle" and bool(t.user.email) and last_used(t.user) <= now - timedelta(days=t.quiet_days)


def ask(request, t):
    """They ask. True once the owner has been told; until the email is out no day is counted."""
    policy, now = SecuritySettings.load(), timezone.now()
    if not may_ask(t, policy, now):
        return False
    before = {"asked_at": t.asked_at, "opens_at": t.opens_at, "answer": t.answer, "answered_at": t.answered_at, "reminded": t.reminded, "seen_at": t.seen_at}
    new = {"asked_at": now, "opens_at": now + timedelta(days=t.wait_days), "answer": "", "answered_at": None, "reminded": [], "seen_at": None}
    if not TrustedPerson.objects.filter(pk=t.pk, asked_at=t.asked_at, answer=t.answer).update(**new):      # tapped twice: asked once
        return True
    for k, v in new.items():
        setattr(t, k, v)
    try:
        with translation.override(_language(t.user)):
            _tell_owner(t, _("%(name)s asks to look at your money") % {"name": t.name}, _asked_lines(t), key="asked", now=True)
    except Exception:  # noqa: BLE001
        log.exception("Couldn't tell user %s that a trusted person asked", t.user_id)
        TrustedPerson.objects.filter(pk=t.pk).update(**before)
        for k, v in before.items():
            setattr(t, k, v)
        return False
    history.add(request, t.user, EventKind.HELPER_ASKED, name=t.name)
    return True


def _asked_lines(t):
    return [_("You haven't opened FinTrack for a while, and %(name)s, your trusted person, asked to see your page.") % {"name": t.name},
            _("If you don't answer, it opens for them on %(day)s. If you're fine and don't want that, press the button.") % {"day": _day(t.opens_at)}]


def _language(user):
    from apps.business.core.summary import _language as language

    return language(user)


def allow(t, request=None, by_itself=False):
    """Open from now. Returns False when someone answered in the meantime."""
    now = timezone.now()
    rows = TrustedPerson.objects.filter(pk=t.pk)
    if by_itself:
        rows = rows.filter(answer="", asked_at=t.asked_at)
    if not rows.update(answer="yes", answered_at=now, seen_at=None):
        return False
    t.answer, t.answered_at, t.seen_at = "yes", now, None
    state(t)
    history.add(request, t.user, EventKind.HELPER_YES, name=t.name, **({"auto": True} if by_itself else {}))
    with translation.override(t.language):
        _mail(t.email, t.name, _("You can look at %(who)s's page now") % {"who": owner_name(t.user)},
              [_("It's open until %(day)s. Everything there is only to look at; you can download it as a PDF.") % {"day": _day(t.until)}],
              button=(_("Open the page"), _url("trusted_page", t.key)))
    if by_itself:
        with translation.override(_language(t.user)):
            _tell_owner(t, _("%(name)s can look at your money now") % {"name": t.name},
                        [_("You didn't answer in %(n)s days, so the page you made for them is open until %(day)s. You can close it any time.") % {"n": t.wait_days, "day": _day(t.until)}],
                        key="open", needs=False)
    return True


def refuse(t, request=None):
    """No, or enough: closed at once."""
    was = state(t)
    now = timezone.now()
    TrustedPerson.objects.filter(pk=t.pk).update(answer="no", answered_at=now)
    t.answer, t.answered_at = "no", now
    history.add(request, t.user, EventKind.HELPER_NO, name=t.name)
    if was in ("asked", "held", "open"):
        with translation.override(t.language):
            who = owner_name(t.user)
            _mail(t.email, t.name, _("%(who)s is back") % {"who": who},
                  [_("%(who)s closed the page for now. It means they're using FinTrack themself again.") % {"who": who}])


def first_look(request, t):
    """The first time they really see it, the owner hears of it. Later ones only go into the security history."""
    history.add(request, t.user, EventKind.HELPER_SAW, name=t.name)
    if not TrustedPerson.objects.filter(pk=t.pk, seen_at=None).update(seen_at=timezone.now()):
        return
    with translation.override(_language(t.user)):
        _tell_owner(t, _("%(name)s opened the page you made for them") % {"name": t.name},
                    [_("They saw: %(parts)s. Close it from Account & security any time.") % {"parts": ", ".join(str(n) for k, n, _x in PARTS if k in t.shows)}],
                    stop=True, key="seen", needs=False)


def run_due(now=None):
    """The worker: reminds the owner half way and on the last day, and opens the page when the days are over."""
    now = now or timezone.now()
    if not on():
        return 0
    return sum(_due(t, now) for t in TrustedPerson.objects.select_related("user").filter(asked_at__isnull=False, answer="", user__is_active=True))


def catch_up(t, now=None):
    """The same for one of them, when they open their page and there's no worker to do it. Returns them as they are now."""
    from apps.core import jobs

    if t.asked_at and not t.answer and not jobs.background() and _due(t, now or timezone.now()):
        return by_key(t.key) or t
    return t


def _due(t, now):
    if t.opens_at <= now:
        if last_used(t.user) > t.asked_at or not t.user.email:
            return _remind(t, "held")
        if "last" in t.reminded:
            return allow(t, by_itself=True)
        # Nothing ran on the last day (no worker, or the server was off): the owner still gets that warning, and a day after it.
        if not TrustedPerson.objects.filter(pk=t.pk, asked_at=t.asked_at, answer="", reminded=t.reminded).update(opens_at=now + timedelta(days=1)):
            return 0
        t.opens_at = now + timedelta(days=1)
        return _remind(t, "last")
    if now >= t.opens_at - timedelta(days=1):
        return _remind(t, "last")
    return _remind(t, "half") if now >= t.asked_at + (t.opens_at - t.asked_at) / 2 else 0


def _remind(t, which):
    if which in t.reminded:
        return 0
    if not TrustedPerson.objects.filter(pk=t.pk, asked_at=t.asked_at, answer="", reminded=t.reminded).update(reminded=t.reminded + [which]):
        return 0
    with translation.override(_language(t.user)):
        if which == "held":
            subject, lines = _("%(name)s still waits for your answer") % {"name": t.name}, [
                _("They asked to look at your money. You've used FinTrack since, so it stays shut until you answer.")]
        else:
            subject = _("%(name)s can look at your money tomorrow, unless you say no") % {"name": t.name} if which == "last" \
                else _("%(name)s asked to look at your money") % {"name": t.name}
            lines = _asked_lines(t)
        _tell_owner(t, subject, lines, key=which)
    return 1


# ── What they see ───────────────────────────────────────────────────────────

@dataclass
class Row:
    name: str
    amount: Decimal | None     # None: a line of the sheet, with no money in it
    note: str = ""             # "Pay by 4 Jan 2027", "Shop"…
    phone: str = ""


@dataclass
class Part:
    key: str
    title: str
    rows: list = field(default_factory=list)
    icon: str = ""
    tone: str = ""

    @property
    def total(self):
        sums = [r.amount for r in self.rows if r.amount is not None]
        return sum(sums, ZERO) if sums else None


def page(t):
    """The parts the owner ticked, as they are today, in the language that's on."""
    makers = {"owed": _owed, "owe": _owe, "cards": _cards, "wallets": _wallets}
    today = timezone.localdate()
    out = [makers[key](t.user, today) for key, _name, _text in PARTS if key in t.shows and key in makers]
    return _sheet(t.user) + out if "sheet" in t.shows else out


def _sheet(user):
    """What the owner wrote on their "If something happens" sheet (sheet.py): first, because it says who to call."""
    from . import sheet

    icons = {"call": "phone", "bank": "bank", "paper": "folder", "todo": "check"}
    parts = [Part(kind, title, [Row(r.name, None, r.detail, r.phone) for r in rows], icons[kind]) for kind, title, rows in sheet.written(user)]
    words = sheet.words(user)
    return ([Part("words", _("A few words"), [Row(words, None)], "note")] if words else []) + parts


def _sorted(rows):
    return sorted(rows, key=lambda r: (-r.amount, r.name.casefold()))


def _owed(user, today):
    from apps.cards.services import merchant_rows
    from apps.debtors.models import Debtor, Transaction
    from apps.goals.samity import all_states
    from apps.overview.people import _with_balance

    rows = [Row(d.name, d._out - d._in, phone=d.phone) for d in _with_balance(Debtor.objects.filter(user=user), Transaction.LEND, Transaction.RECEIVE) if d._out > d._in]
    rows += [Row(m.merchant.name, m.owed, _("Card merchant, holds money from the cards"), m.merchant.phone) for m in merchant_rows(user, today) if m.owed > 0]
    rows += [Row(st.s.name, st.held, _("Samity, holds money that was paid in") + (f" · {st.s.holder}" if st.s.holder else ""), st.s.phone) for st in all_states(user, today) if st.held > 0]
    return Part("owed", _("People who owe %(who)s") % {"who": owner_name(user)}, _sorted(rows), "arrow-down", "good")


def _owe(user, today):
    from apps.creditors.models import Creditor, Transaction
    from apps.goals.samity import all_states
    from apps.overview.people import _with_balance
    from apps.shops.models import Shop
    from apps.shops.models import Transaction as ShopTx

    rows = [Row(c.name, c._out - c._in, phone=c.phone) for c in _with_balance(Creditor.objects.filter(user=user), Transaction.BORROW, Transaction.REPAY) if c._out > c._in]
    rows += [Row(s.name, s._out - s._in, _("Shop"), s.phone) for s in _with_balance(Shop.objects.filter(user=user), ShopTx.PURCHASE, ShopTx.PAYMENT) if s._out > s._in]
    rows += [Row(m.name, m.balance_due, _("Family, paid for the bazar"), m.phone) for m in user.household_members.with_balances() if m.balance_due > 0]
    rows += [Row(st.s.name, st.owe, _("Samity, the turn was taken, payments are left") + (f" · {st.s.holder}" if st.s.holder else ""), st.s.phone) for st in all_states(user, today) if st.owe > 0]
    return Part("owe", _("People %(who)s owes") % {"who": owner_name(user)}, _sorted(rows), "arrow-up", "critical")


def _cards(user, today):
    from apps.cards.services import states

    rows = []
    for st in states(user, today):
        bill = st.to_pay
        if bill is None:
            note = _("No bill to pay now")
        else:
            words = _("%(amount)s was due on %(day)s") if bill.due < today else _("Pay %(amount)s by %(day)s")
            note = words % {"amount": _money(bill.left), "day": date_format(bill.due, "j M Y")}
        if st.usd and st.usd.owed > 0:
            note = "%s · %s" % (note, _("and $%(dollars)s in dollars") % {"dollars": number_format(st.usd.owed, 2, force_grouping=True)})
        rows.append(Row(str(st.card), max(st.owed, ZERO), note))
    return Part("cards", _("Credit cards"), rows, "cards", "critical")


def _wallets(user, today):
    from apps.wallets.services import holding

    return Part("wallets", _("Where the money is"), _sorted([Row(w.name, w.balance, w.get_kind_display() if hasattr(w, "get_kind_display") else "") for w in holding(user)]), "wallet", "")


def _money(value):
    from apps.core.templatetags.ui import money

    return money(value)


def report(t, parts):
    """The same as one PDF or Excel file."""
    from apps.core.exports import Col, Report
    from apps.core.numerals import Said

    rows, tones = [], []
    for p in parts:
        for r in p.rows:
            rows.append([p.title, r.name, Said(r.note), r.phone, r.amount])
            tones.append(None)
    return Report(title=_("The accounts of %(who)s") % {"who": owner_name(t.user)}, filename="fintrack-page",
                  columns=[Col(_("Part"), width=1.6), Col(_("Name"), width=1.8), Col(_("Details"), width=2.2), Col(_("Phone"), width=1.2), Col(_("Amount"), "money", 1.2)],
                  rows=rows, tones=tones, summary=[(p.title, _money(p.total), p.tone or None) for p in parts if p.total is not None], prepared_for=t.name, note=t.note, typed=[owner_name(t.user), t.note])
