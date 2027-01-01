"""Where the bell's notifications come from.

What needs you — the check (scan), for one person:
  * a day you told a creditor or a shop you'd pay: some days before it (ServerSettings.promise_eve_days) and on the day;
  * money due within the admin's days, or late: the same list as Upcoming and the morning email (loans to pay
    back, money to collect, shop dues, installments, card bills);
  * the wallets running short this week;
  * a budget near or over its limit this month;
  * a repeating card purchase that couldn't be entered (no room on the card);
  * a card owing more than its healthy level (30% of the limit, or its own) a few days before its bill day;
  * the other card warnings (a trial ending, points running out, a lost card, a complaint the bank hasn't answered…),
    the farm, tasks and study, goals behind their plan, your zakat day, the family's sheet once a year and an unfinished practice run (sources.py);
  * for site admins: the background worker stopped, the weekly backup email late, emails that couldn't be sent.
  Each is said once (its key). When it's put right — paid, collected, a new month — an unread one is marked read
  by itself, so the bell only counts what still needs you.

What the app did without you — events, from the background worker (Celery on): regular income and spending
entered, card repeats entered, auto-saves, a goal reached. When a page does that work instead (Celery off), the
page itself says so as you open it, so no notification is made.

Who runs the check: with background jobs on, the worker, every hour for everyone (core/jobs.py). Otherwise the
first page each hour, after it has been sent (NotificationMiddleware) — the same as before Celery.
"""
import logging
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext

from . import sources
from .models import Kind, Level, Notification

log = logging.getLogger(__name__)

# The keys the check owns: an unread one whose key the check no longer makes is put right (marked read).
CHECK_PREFIXES = ("due:", "late:", "short:", "budget-", "repeat-miss:", "card-use:", "card-waive:", "worker:", "backup-late:", "trial:", "disk-full:", "memory-high:", "often-late:", "drive:", "mail-failed:", "cert:",
                  "block-offer:", "card:", "farm:", "work:", "goal-late:", "goal-behind:", "zakat:", "sheet-check:", "practice-late:", "household:", "balances:", "pay-day:", "pay-month:", "agree:", "warranty:", "big:", "samity-run:", "thing:")
DUE_KINDS = ("due", "plan", "bill", "said", "mine", "samity")          # forecast items that need someone to act (not regular income/spending)


def _settings():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current()


def muted(user):
    from apps.accounts.models import UserProfile

    off = UserProfile.objects.filter(user=user).values_list("notify_off", flat=True).first()
    return set(off or ())


def _language(user):
    from apps.accounts.models import UserProfile

    return UserProfile.objects.filter(user=user).values_list("language", flat=True).first() or "en"


def add(user, kind, title, *, body="", url="", level=Level.INFO, key="", s=None, off=None):
    """One notification, unless notifications are off, this person turned the kind off, or the key was said
    before. Returns whether it was written (False too when the key was there already)."""
    s = s if s is not None else _settings()
    if not s.notify_on:
        return False
    if kind in (off if off is not None else muted(user)):
        return False
    key = key[:150]
    if key and Notification.objects.filter(user=user, key=key).exists():
        return False
    Notification.objects.bulk_create([Notification(          # two at once: the key keeps it to one
        user=user, kind=kind, level=level, title=str(title)[:200], body=str(body)[:400], url=url[:300], key=key)],
        ignore_conflicts=True)
    return True


def unread(user):
    return Notification.objects.filter(user=user, read_at__isnull=True).count()


def mark_read(qs):
    return qs.filter(read_at__isnull=True).update(read_at=timezone.now())


# ── The check ───────────────────────────────────────────────────────────────

def _when(item, today):
    if item.kind == "said":                       # the day they gave themselves
        return (_("They said %(d)s, and it hasn't come. Send them a reminder.") % {"d": date_format(item.date, "j M")} if item.late else
                _("That's today. A reminder is ready to send."))
    if item.kind == "mine":                       # the day you gave them
        days = (item.date - today).days
        return (_("You said %(d)s. Pay it, or tell them a new day.") % {"d": date_format(item.date, "j M")} if item.late else
                _("That's today, the day you gave them.") if days == 0 else
                _("That's tomorrow, the day you gave them. Keep the money ready.") if days == 1 else
                _("On %(d)s, the day you gave them. Keep the money ready.") % {"d": date_format(item.date, "l, j M")})
    if item.late:
        return _("Late since %(d)s") % {"d": date_format(item.date, "j M")}
    days = (item.date - today).days
    if days == 0:
        return _("Due today")
    if days == 1:
        return _("Due tomorrow")
    return ngettext("Due on %(d)s (in %(n)s day)", "Due on %(d)s (in %(n)s days)", days) % {
        "d": date_format(item.date, "j M"), "n": days}


def _due(user, today, days, eve=1):
    """[(kind, level, title, body, url, key)] of money due within `days`, or late. `eve`: a day you gave someone yourself is said this
    many days before it, and again on the day."""
    from apps.core.templatetags.ui import money
    from apps.overview.upcoming import forecast

    f = forecast(user, today, max(days, eve))
    out = []
    for item in f.items:
        ahead = (item.date - today).days
        if item.kind not in DUE_KINDS or ahead > {"said": 0, "mine": eve}.get(item.kind, days):      # the day they gave: said on that day, not before
            continue
        kind = Kind.CARD if item.kind == "bill" else Kind.DUE
        level = Level.CRITICAL if item.late else (Level.WARN if item.date <= today else Level.INFO)
        title = _("%(what)s: %(name)s — %(amount)s") % {"what": item.detail, "name": item.title, "amount": money(abs(item.amount))}
        key = f"{'late' if item.late else 'due'}:{item.url}:{item.date.isoformat()}"
        if item.kind == "mine" and ahead > 0:
            key += ":eve"
        out.append((kind, level, title, _when(item, today), item.url, key))
    if f.short and f.short[0].offset <= days:
        day, amount = f.short
        out.append((Kind.SHORT, Level.WARN, _("Money runs short on %(d)s") % {"d": date_format(day.date, "j M")},
                    _("After what's due, your wallets would be %(amount)s short. Move money in, or ask for more time.") % {"amount": money(amount)},
                    reverse("upcoming"), f"short:{day.date.isoformat()}"))
    return out


def _budgets(user, today):
    from apps.budgets.services import statuses
    from apps.core.templatetags.ui import money

    out, month = [], today.strftime("%Y-%m")
    url = reverse("budget_list")
    for st in statuses(user, today=today):
        b = st["budget"]
        if st["state"] == "over":
            out.append((Kind.BUDGET, Level.CRITICAL, _("%(name)s is over budget") % {"name": b.label},
                        _("%(spent)s spent of %(limit)s this month.") % {"spent": money(st["spent"]), "limit": money(st["limit"])},
                        url, f"budget-over:{b.pk}:{month}"))
        elif st["state"] == "warn":
            body = (_("%(pct)s%% used — %(left)s left for %(days)s more days.") % {"pct": st["pct"], "left": money(st["remaining"]), "days": st["days_left"]}
                    if st["pct"] >= b.alert_at else
                    _("At this pace it would end the month near %(projected)s, over its %(limit)s.") % {
                        "projected": money(st["projected"]), "limit": money(st["limit"])})
            out.append((Kind.BUDGET, Level.WARN, _("%(name)s is close to its limit") % {"name": b.label}, body, url, f"budget-warn:{b.pk}:{month}"))
    return out


def _card_misses(user):
    from apps.cards.models import CardRepeat

    url = reverse("card_repeats")
    return [(Kind.CARD, Level.WARN, _("%(name)s couldn't be entered on %(card)s") % {"name": r.label, "card": r.card.name},
             (_("The card is blocked. It's entered by itself once the new card is in.") if r.card.lost_on else
              _("There wasn't room on the card on %(d)s. Record it by hand, or skip it this month.") % {"d": date_format(r.missed_on, "j M")}),
             url, f"repeat-miss:{r.pk}:{r.missed_on.isoformat()}")
            for r in CardRepeat.objects.filter(card__user=user, is_active=True, missed_on__isnull=False).select_related("card")]


def _card_use(user, today, s):
    """A card owing more than its healthy level, its bill day near: pay some first (cards/alerts.use_alert says the same
    on the dashboard and by email). Paid down, it's marked read by itself."""
    from apps.cards import alerts as al, services as sv

    out = []
    for st in sv.use_due(sv.states(user, today), today, s.card_use_days):
        w = al.use_words(st, today)
        title = (_("%(card)s: pay %(a)s today to keep the bill under %(t)s%%") if st.bill_in <= 0 else
                 _("%(card)s: pay %(a)s by tomorrow to keep the bill under %(t)s%%") if st.bill_in == 1 else
                 _("%(card)s: pay %(a)s before %(day)s to keep the bill under %(t)s%%")) % w
        body = _("%(pct)s%% of the limit is used. The bank reports what you owe on the bill day — under %(t)s%% is better for "
                 "your credit score.") % w + al.coming_line(st, w)
        out.append((Kind.CARD, Level.WARN, title, body, reverse("card_detail", args=[st.card.pk]) + "#use",
                    f"card-use:{st.card.pk}:{st.next_bill.isoformat()}"))
    return out


def _card_waive(user, today):
    """A card's target for skipping its annual fee: the same reminders as the dashboard and email (cards/alerts.waive_alert)
    — how many more purchases by when, a monthly word when behind, and the good news when it's reached."""
    from apps.cards import alerts as al, services as sv

    settings, out = al.waive_settings(), []
    levels = {"warn": Level.WARN, "good": Level.GOOD}
    for w in sv.waivers(user, today):
        a = al.waive_alert(w, today, settings, reverse("card_detail", args=[w.card.pk]))
        if a:
            out.append((Kind.CARD, levels.get(a.level, Level.INFO), a.title, a.text, a.url, "card-waive:" + a.key))
    return out


def _for_admins(user, s):
    if not user.is_superuser:
        return []
    from apps.core import backup_mail, jobs

    out = []
    worker = jobs.warning(s)
    if worker and s.worker_seen_at:
        out.append((Kind.APP, Level.CRITICAL, _("The background worker has stopped"), worker,
                    reverse("server_settings") + "#jobs", f"worker:{timezone.localtime(s.worker_seen_at):%Y-%m-%dT%H}"))
    late = backup_mail.overdue(s)
    if late:
        out.append((Kind.APP, Level.WARN, _("The weekly backup email is late"), late,
                    reverse("server_settings") + "#backup", f"backup-late:{s.backup_sent_at.date().isoformat() if s.backup_sent_at else 'never'}"))
    often = backup_mail.overdue_often(s)
    if often:
        out.append((Kind.APP, Level.CRITICAL if s.backup_often_error else Level.WARN, _("The regular backup email isn't going out"), often,
                    reverse("server_settings") + "#often", f"often-late:{timezone.localdate().isoformat()}"))
    from apps.core import backup_trial

    out += backup_trial.bell(s)
    if s.drive_error and s.drive_on:
        out.append((Kind.APP, Level.WARN, _("The backup copy to Google Drive isn't going"), s.drive_error,
                    reverse("server_settings") + "#drive", f"drive:{timezone.localdate().isoformat()}"))
    texts = (s.text_log or [])[:1] if s.sms_on or s.wa_on else []
    if texts and not texts[0].get("ok"):
        out.append((Kind.APP, Level.WARN, _("A message to a merchant didn't go"), texts[0].get("error") or "",
                    reverse("server_settings") + "#texts", f"text-failed:{texts[0].get('at', '')[:10]}"))
    failed = _failed_mail()
    if failed:
        last = failed[0]
        out.append((Kind.APP, Level.WARN,
                    ngettext("%(n)s email couldn't be sent today", "%(n)s emails couldn't be sent today", len(failed)) % {"n": len(failed)},
                    _("The last: “%(subject)s” to %(to)s — %(error)s. Check the mail settings, then send it again.") % {
                        "subject": last["subject"], "to": last["to"], "error": last["error"] or _("no answer")},
                    reverse("server_settings") + "#recent", f"mail-failed:{timezone.localdate().isoformat()}"))
    from apps.core import ratelimit

    try:
        offers = ratelimit.repeat_offenders()
    except Exception:  # noqa: BLE001 — the cache is down: nothing to say
        offers = []
    if offers:
        first = offers[0]
        out.append((Kind.APP, Level.WARN,
                    ngettext("An address keeps getting shut out", "%(n)s addresses keep getting shut out", len(offers)) % {"n": len(offers)},
                    ngettext("%(ip)s was shut out %(times)s times this week, the way a scanning robot is. Block it for good?",
                             "%(ip)s and others were shut out again and again this week, the way scanning robots are. Block them for good?",
                             len(offers)) % {"ip": first["ip"], "times": first["times"]},
                    reverse("server_settings") + "#limits", f"block-offer:{first['ip']}"))
    from apps.core import cert

    try:
        c = cert.current()
    except Exception:  # noqa: BLE001 — nothing known about it: nothing to say
        log.exception("notifications: certificate")
        c = None
    if c and s.status_cert_warn and (c.expired or c.low(s.status_cert_warn)):
        when = date_format(timezone.localtime(c.end), "j M, g:i A")
        out.append((Kind.APP, Level.CRITICAL, _("The site's HTTPS certificate has run out") if c.expired else _("The site's HTTPS certificate isn't renewing"),
                    (_("It ran out on %(d)s, so browsers refuse the site. Run “sudo certbot renew” on the server.") if c.expired else
                     _("It's good until %(d)s and should have renewed by now. Run “sudo certbot renew” on the server before then.")) % {"d": when},
                    reverse("server_settings") + "#status", f"cert:{c.end:%Y%m%d%H}:{'gone' if c.expired else 'low'}"))
    from apps.core.server_status import room

    r, week = room(s), "{0}-W{1:02d}".format(*timezone.localdate().isocalendar())    # at most once a week each
    if r["disk_high"]:
        out.append((Kind.APP, Level.CRITICAL, _("The server's disk is %(pct)s%% full") % {"pct": r["disk_pct"]},
                    _("When it's full, nothing can be saved. Remove old backups or logs, or make the disk bigger."),
                    reverse("server_settings") + "#status", f"disk-full:{week}"))
    if r["memory_high"]:
        out.append((Kind.APP, Level.WARN, _("The server is using %(pct)s%% of its memory") % {"pct": r["memory_pct"]},
                    _("Pages may slow down. Restarting the app, or fewer background jobs, frees some."),
                    reverse("server_settings") + "#status", f"memory-high:{week}"))
    return out


def _failed_mail():
    """Emails that couldn't be sent in the last day (the admin page's Recent emails), newest first."""
    from apps.core import mailer

    since = timezone.now() - timedelta(days=1)
    return [m for m in mailer.recent() if m["status"] == "failed" and m["at"] and m["at"] >= since]


def scan(user, today=None, s=None):
    """Look at what needs this person now: new ones are added, those put right are marked read.
    Returns how many were added. Never raises (a page or the worker goes on)."""
    s = s if s is not None else _settings()
    if not s.notify_on:
        return 0
    today = today or timezone.localdate()
    off = muted(user)
    found = []
    with translation.override(_language(user)):
        for part, run in (("due", lambda: _due(user, today, s.notify_due_days, s.promise_eve_days)), ("budgets", lambda: _budgets(user, today)),
                          ("cards", lambda: _card_misses(user)), ("card-use", lambda: _card_use(user, today, s)),
                          ("card-waive", lambda: _card_waive(user, today)),
                          ("card-alerts", lambda: sources.cards(user, today)),
                          ("farm", lambda: sources.farm(user, today, s.notify_due_days)),
                          ("work", lambda: sources.work(user, today)),
                          ("goals", lambda: sources.goals(user, today)),
                          ("zakat", lambda: sources.zakat(user, today, s)),
                          ("household", lambda: sources.household(user, today, s)),
                          ("pay-day", lambda: sources.pay_day(user, today, s)),
                          ("pay-month", lambda: sources.pay_month(user, today, s)),
                          ("agreed", lambda: sources.agreed(user, today, s)),
                          ("warranties", lambda: sources.warranties(user, today, s)),
                          ("big-costs", lambda: sources.big_costs(user, today, s)),
                          ("samity-run", lambda: sources.samity_run(user, today, s)),
                          ("things", lambda: sources.things(user, today, s)),
                          ("balances", lambda: sources.balances(user, today, s)),
                          ("year", lambda: sources.year(user, today, s)),
                          ("family", lambda: sources.family(user, today, s)),
                          ("admin", lambda: _for_admins(user, s))):
            try:
                found += run()
            except Exception:  # noqa: BLE001 — one part failing leaves the others
                log.exception("notifications: %s for user %s", part, user.pk)
    added = 0
    current = set()
    waiting = {n.key: n for n in Notification.objects.filter(user=user, read_at__isnull=True).exclude(key="")}
    for kind, level, title, body, url, key in found:
        current.add(key)
        if kind in off:
            continue
        said = waiting.get(key[:150])
        if said and (said.title, said.body) != (str(title)[:200], str(body)[:400]):      # still true, in other words now ("2 are late" → one)
            Notification.objects.filter(pk=said.pk).update(title=str(title)[:200], body=str(body)[:400])
            continue
        added += add(user, kind, title, body=body, url=url, level=level, key=key, s=s, off=off)
    stale = Notification.objects.filter(user=user, read_at__isnull=True).exclude(key="").exclude(key__in=current)
    stale_ids = [pk for pk, key in stale.values_list("pk", "key") if key.startswith(CHECK_PREFIXES)]
    if stale_ids:
        mark_read(Notification.objects.filter(pk__in=stale_ids))
    return added


def scan_all(today=None):
    """From the worker: the check for everyone who can sign in. Returns how many were added."""
    s = _settings()
    if not s.notify_on:
        return 0
    return sum(scan(user, today, s) for user in get_user_model().objects.filter(is_active=True))


def prune(s=None, now=None, user=None):
    """Forget notifications older than the admin's choice — everyone's (the worker's daily upkeep) or one
    person's (the hourly page check, when the worker isn't running). Returns how many."""
    s = s if s is not None else _settings()
    now = now or timezone.now()
    old = Notification.objects.filter(created_at__lt=now - timedelta(days=s.notify_keep_days or 60))
    if user is not None:
        old = old.filter(user=user)
    return old.delete()[0]


# ── What the worker did without you ─────────────────────────────────────────

def entered(user, title, body, url, key="", s=None):
    return add(user, Kind.ENTERED, title, body=body, url=url, level=Level.GOOD, key=key, s=s)


def goal_reached(user, name, url, s=None):
    return add(user, Kind.GOAL, _("Goal reached: %(name)s!") % {"name": name},
               body=_("Its auto-save has stopped. Well done!"), url=url, level=Level.GOOD, key=f"goal:{name}:{timezone.localdate():%Y-%m}", s=s)
