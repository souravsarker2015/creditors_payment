"""What else needs you, for the bell's check (services.scan): each function returns [(kind, level, title, body, url, key)].

  * cards(): the card warnings the dashboard and the email already have (cards/alerts.build), except the ones the bell
    says in its own words (bills, no-room purchases, healthy use, the annual fee target) or that are plan steps — and a
    dollar bill waiting for the bank to move taka to it, and card debt building up again after it was cleared;
  * farm(): instalments, regular bills and follow-ups of the farms this person works on (money: only for those who may
    see it), papers running out, machines due for a service, low feed and supplies, what's urgent on the ponds, and a
    night when the oxygen may run low;
  * work(): late tasks (one line for all, a new one only when another task turns late), interviews, next steps and
    offers of the job search, exams, a work goal past its date, a sprint that ended open, late roadmap items;
  * goals(): a goal past its date, or behind its plan (once a month);
  * zakat(): the days before your zakat day;
  * pay_day(): money came in, and who to pay back this month;
  * household(): last month's account of each family member is ready to send.

A key says one thing once; when the source stops giving it, an unread notification is marked read by itself.
"""
import logging
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext

from .models import Kind, Level

log = logging.getLogger(__name__)

# Card warnings the bell passes on, by the start of their key.
CARD_KEYS = ("over:", "merchant:", "points:", "trial:", "stop:", "paidnow:", "unseen:", "dispute:", "lost:", "newnum:", "expiry:",
             "renew:", "back:", "wastmt:")
SPENT_KEYS = ("cap:", "addoncat:", "addon:", "quota:")       # a cap or the dollar quota: only once it's passed, not "nearly"
LEVELS = {"critical": Level.CRITICAL, "warn": Level.WARN, "good": Level.GOOD}
FARM_BACK = 60            # a farm bill later than this isn't news any more
EXAM_STEPS = (7, 1)       # days before an exam


def _d(day):
    return date_format(day, "j M")


def _soon(days, day):
    """today / tomorrow / in 3 days (27 Dec)."""
    if days <= 0:
        return _("today")
    if days == 1:
        return _("tomorrow")
    return ngettext("in %(n)s day (%(d)s)", "in %(n)s days (%(d)s)", days) % {"n": days, "d": _d(day)}


def cards(user, today):
    from apps.cards import alerts as al

    out = []
    for a in al.build(user, today):
        if a.key.startswith(CARD_KEYS) or a.key.endswith(":autopay-short") or a.key.startswith(SPENT_KEYS) and a.key.endswith((":over", ":full")):
            out.append((Kind.CARD, LEVELS.get(a.level, Level.INFO), a.title, a.text, a.url, "card:" + a.key))
    for part in (_dollar_moves, _debt_again, _promises, _claims):
        try:
            out += part(user, today)
        except Exception:  # noqa: BLE001 — one part failing leaves the rest
            log.exception("notifications: %s for user %s", part.__name__, user.pk)
    return out


def _dollar_moves(user, today):
    """A dollar bill paid in taka: the bank has to be told (cards/usdfix.py). Said once, and again as its last days come."""
    from apps.cards import usdfix
    from apps.core.templatetags.ui import dollars, money

    out = []
    for f in usdfix.fixes(user, today):
        days = f.days(today)
        step = "late" if days < 0 else "d1" if days <= 1 else "d7" if days <= 7 else "wait"
        out.append((Kind.CARD, Level.CRITICAL if days <= 1 else Level.WARN,
                    _("Ask the bank to move %(t)s to %(card)s's dollar part") % {"t": money(f.taka), "card": f.card},
                    (_("%(u)s was due on %(d)s and still shows unpaid at the bank. Call today.") if days < 0 else
                     _("You paid in taka, so %(u)s still shows unpaid at the bank. Call before %(d)s, then tick it off.")) % {"u": dollars(f.usd), "d": _d(f.due)},
                    reverse("card_detail", args=[f.card.pk]) + "#usd-fix", f"card:usd:{f.card.pk}:{f.due.isoformat()}:{step}"))
    return out


def _promises(user, today):
    """The time a merchant said they'd give the money back has passed (cards/promise.py)."""
    from apps.cards import promise

    return promise.bells(user)


def _claims(user, today):
    """A merchant says they've given the money, or asks for more time (cards/claims.py)."""
    from apps.cards import claims

    return claims.bells(user, today)


def _debt_again(user, today):
    """Every card was clear, and it's more than your own money covers again (cards/alerts.guard_step)."""
    from apps.cards import alerts as al

    return [(Kind.CARD, LEVELS.get(a.level, Level.INFO), a.title, a.text, a.url, "card:" + a.key) for a in al.debt_again(user, today)]


# ── The farm ────────────────────────────────────────────────────────────────

def farm(user, today, days):
    from apps.business.core.access import BUSINESS, has_dashboard, memberships

    if not has_dashboard(user, BUSINESS):
        return []
    mine = list(memberships(user))
    out = []
    for m in mine:
        name = m.business.name if len(mine) > 1 else ""
        for part in (_farm_money, _farm_papers, _farm_machines, _farm_stock, _farm_ponds, _farm_night):
            try:
                rows = part(m, today, days)
            except Exception:  # noqa: BLE001 — one part of one farm failing leaves the rest
                log.exception("notifications: %s for farm %s", part.__name__, m.business_id)
                continue
            for level, title, body, url, key in rows:
                out.append((Kind.FARM, level, title, " · ".join(x for x in (name, body) if x), url, "farm:" + key))
    return out


def _farm_money(m, today, days):
    from apps.business.calendar.services import due_items
    from apps.business.core.access import can

    if not can(m, "view_finance"):
        return []
    out = []
    for i in due_items(m.business, today - timedelta(days=FARM_BACK), today + timedelta(days=days), today):
        late = i.date < today
        when = _("Late since %(d)s") % {"d": _d(i.date)} if late else _("Due %(when)s") % {"when": _soon((i.date - today).days, i.date)}
        out.append((Level.CRITICAL if late else Level.WARN if i.date == today else Level.INFO, i.title,
                    " · ".join(x for x in (i.detail, when) if x), i.url, f"{'late' if late else 'due'}:{i.url}:{i.date.isoformat()}"))
    return out


def _farm_papers(m, today, days):
    from apps.business.papers.models import FarmPaper

    out = []
    for p in FarmPaper.objects.filter(business=m.business, expires_on__isnull=False):
        left = (p.expires_on - today).days
        if left > p.remind_days:
            continue
        gone = left < 0
        out.append((Level.CRITICAL if gone else Level.WARN,
                    (_("%(paper)s has run out") if gone else _("%(paper)s runs out soon")) % {"paper": p.title},
                    (_("It was valid until %(d)s. Renew it, then put in the new date.") if gone else
                     _("Valid until %(d)s — renew it before then.")) % {"d": date_format(p.expires_on, "j M Y")},
                    reverse("business:papers"), f"paper:{p.pk}:{p.expires_on.isoformat()}:{'gone' if gone else 'soon'}"))
    return out


def _farm_machines(m, today, days):
    from apps.business.assets.services import needs_attention

    _broken, due = needs_attention(m.business, today)
    return [(Level.WARN if e.next_due <= today else Level.INFO, _("Service %(machine)s") % {"machine": e.name},
             _("Due %(when)s.") % {"when": _soon((e.next_due - today).days, e.next_due)} if e.next_due >= today else
             _("It was due on %(d)s.") % {"d": _d(e.next_due)},
             reverse("business:equipment_detail", args=[e.pk]), f"service:{e.pk}:{e.next_due.isoformat()}:{'late' if e.next_due < today else 'soon'}")
            for e in due]


def _farm_stock(m, today, days):
    from apps.business.core.templatetags.business import num
    from apps.business.feed.services import low_stock
    from apps.business.supplies.services import running_low

    out, month = [], f"{today:%Y-%m}"          # still low next month: said again
    for r in low_stock(m.business):
        empty = r.left_kg <= 0
        out.append((Level.WARN, (_("%(feed)s is used up") if empty else _("%(feed)s is running low")) % {"feed": r.product},
                    _("By the records none is left. Buy more, or count the store.") if empty else
                    _("%(kg)s kg left. Buy more before it runs out.") % {"kg": num(r.left_kg)},
                    reverse("business:feed_stock"), f"feed:{r.product.pk}:{'out' if empty else 'low'}:{month}"))
    for s in running_low(m.business):
        out.append((Level.INFO, (_("%(item)s is used up") if s.is_out else _("%(item)s is running low")) % {"item": s.item},
                    _("Buy more before you need it."), reverse("business:supply_detail", args=[s.item.pk]),
                    f"supply:{s.item.pk}:{'out' if s.is_out else 'low'}:{month}"))
    return out


def _farm_ponds(m, today, days):
    """Only what can't wait: water past its limits, many deaths, a lease ending. Feeding and weighing stay on the farm page."""
    from apps.business.ponds.services import farm_tasks

    week = "{0}-W{1:02d}".format(*today.isocalendar())
    return [(LEVELS.get(t.tone, Level.INFO), t.title, t.detail, t.url, f"pond:{t.kind}:{t.url}:{week}")
            for t in farm_tasks(m.business, today) if t.kind in ("water", "deaths", "lease")]


def _farm_night(m, today, days):
    from apps.business.ponds import weather
    from apps.business.ponds.models import CultureCycle, CycleStatus

    if not weather.has_location(m.business) or today != timezone.localdate():
        return []
    if not CultureCycle.objects.filter(business=m.business, status=CycleStatus.RUNNING).exists():
        return []
    night = weather.tonight(m.business)
    if night is None or night.level != "high":
        return []
    return [(Level.CRITICAL, _("Oxygen may run low in the ponds tonight"), weather.advice(night), reverse("business:home"),
             f"night:{m.business_id}:{night.starts:%Y-%m-%d}")]


# ── Tasks and study ─────────────────────────────────────────────────────────

def work(user, today):
    from apps.productivity.access import can_use

    if not can_use(user):
        return []
    return _tasks(user, today) + _job_search(user, today) + _exams(user, today) + _plans(user, today)


def _tasks(user, today):
    from apps.productivity.models import Status, Task

    late = list(Task.objects.filter(owner=user, due_date__lt=today).exclude(status=Status.DONE).order_by("-due_date", "-pk"))
    if not late:
        return []
    newest = late[0]
    names = ", ".join(t.title for t in late[:4]) + ("…" if len(late) > 4 else "")
    return [(Kind.WORK, Level.WARN,
             _("Late: %(task)s") % {"task": newest.title} if len(late) == 1 else
             ngettext("%(n)s task is late", "%(n)s tasks are late", len(late)) % {"n": len(late)},
             _("It was due on %(d)s. Do it, or give it a new day.") % {"d": _d(newest.due_date)} if len(late) == 1 else
             _("%(names)s. Do them, or give them new days.") % {"names": names},
             reverse("work:task", args=[newest.pk]) if len(late) == 1 else reverse("work:today"),
             f"work:late:{newest.pk}:{newest.due_date.isoformat()}")]


def _job_search(user, today):
    from apps.productivity.models import JobApplication, JobRound, JobStage
    from apps.productivity.services import day_bounds

    lo, _hi = day_bounds(today)
    _lo, hi = day_bounds(today + timedelta(days=1))
    out = []
    for r in JobRound.objects.filter(application__owner=user, at__gte=max(lo, timezone.now() - timedelta(hours=1)), at__lt=hi).select_related("application"):
        at = timezone.localtime(r.at)
        now = at.date() == today
        out.append((Kind.WORK, Level.CRITICAL if now else Level.WARN,
                    (_("Interview today at %(t)s — %(company)s") if now else _("Interview tomorrow at %(t)s — %(company)s")) % {
                        "t": f"{at:%H:%M}", "company": r.application.company},
                    r.get_kind_display() + (" · " + r.with_whom if r.with_whom else ""),
                    reverse("work:job", args=[r.application_id]), f"work:interview:{r.pk}:{at:%Y%m%d%H%M}:{'today' if now else 'soon'}"))
    done = (JobStage.ACCEPTED, JobStage.CLOSED)
    for a in JobApplication.objects.filter(owner=user, next_on__lte=today).exclude(stage__in=done).order_by("next_on")[:10]:
        out.append((Kind.WORK, Level.WARN, _("Next step with %(company)s") % {"company": a.company},
                    " · ".join(x for x in (a.next_step, _d(a.next_on)) if x), reverse("work:job", args=[a.pk]), f"work:step:{a.pk}:{a.next_on.isoformat()}"))
    for a in JobApplication.objects.filter(owner=user, stage=JobStage.OFFER, offer_deadline__gte=today, offer_deadline__lte=today + timedelta(days=3)):
        out.append((Kind.WORK, Level.CRITICAL, _("Answer %(company)s's offer %(when)s") % {
                        "company": a.company, "when": _soon((a.offer_deadline - today).days, a.offer_deadline)},
                    _("After that day the offer may be gone."), reverse("work:job", args=[a.pk]), f"work:offer:{a.pk}:{a.offer_deadline.isoformat()}"))
    return out


def _exams(user, today):
    from apps.productivity.models import ExamSubject

    out = []
    for x in ExamSubject.objects.filter(owner=user, exam_date__gte=today, exam_date__lte=today + timedelta(days=max(EXAM_STEPS))):
        days = (x.exam_date - today).days
        step = min(s for s in EXAM_STEPS if days <= s)
        out.append((Kind.WORK, Level.CRITICAL if days <= 1 else Level.WARN,
                    _("%(exam)s exam %(when)s") % {"exam": x.name, "when": _soon(days, x.exam_date)},
                    _("Go through the questions that are due again, and rest well the night before."),
                    reverse("work:exam_subject", args=[x.pk]), f"work:exam:{x.pk}:{x.exam_date.isoformat()}:{step}"))
    return out


def _plans(user, today):
    """The exam prepared for, work goals past their day, sprints that ended open, roadmap items that are late."""
    from apps.productivity.models import Goal, GoalStatus, RoadmapItem, RoadmapStatus, Sprint, WorkSettings

    out = []
    s = WorkSettings.objects.filter(owner=user, prep_exam_date__gte=today, prep_exam_date__lte=today + timedelta(days=max(EXAM_STEPS))).first()
    if s:
        days = (s.prep_exam_date - today).days
        out.append((Kind.WORK, Level.CRITICAL if days <= 1 else Level.WARN,
                    _("%(exam)s %(when)s") % {"exam": s.prep_exam or _("Your exam"), "when": _soon(days, s.prep_exam_date)},
                    _("Go through the questions that are due again, and rest well the night before."),
                    reverse("work:prep"), f"work:prep:{s.prep_exam_date.isoformat()}:{min(x for x in EXAM_STEPS if days <= x)}"))
    for g in Goal.objects.filter(owner=user, status=GoalStatus.ACTIVE, target_date__lt=today).order_by("target_date")[:10]:
        out.append((Kind.WORK, Level.WARN, _("%(goal)s: its day has passed") % {"goal": g.title},
                    _("It was to be done by %(d)s. Finish it, pick a new day, or let it go.") % {"d": _d(g.target_date)},
                    reverse("work:goal", args=[g.pk]), f"work:goal:{g.pk}:{g.target_date.isoformat()}"))
    for x in Sprint.objects.filter(owner=user, completed_at__isnull=True, end_date__lte=today).order_by("end_date")[:5]:
        last = x.end_date == today
        out.append((Kind.WORK, Level.INFO if last else Level.WARN,
                    (_("%(sprint)s ends today") if last else _("%(sprint)s has ended")) % {"sprint": x.name},
                    _("Close it: what's done is kept, and what's left goes on to the next one."),
                    reverse("work:sprint", args=[x.pk]), f"work:sprint:{x.pk}:{x.end_date.isoformat()}:{'today' if last else 'over'}"))
    late = list(RoadmapItem.objects.filter(roadmap__owner=user, end_date__lt=today, completed_at__isnull=True)
                .exclude(status__in=(RoadmapStatus.DONE, RoadmapStatus.DROPPED)).select_related("roadmap").order_by("-end_date", "-pk"))
    if late:
        new = late[0]
        out.append((Kind.WORK, Level.WARN, _("Late on the roadmap: %(item)s") % {"item": new.title} if len(late) == 1 else
                    ngettext("%(n)s roadmap item is late", "%(n)s roadmap items are late", len(late)) % {"n": len(late)},
                    ", ".join(x.title for x in late[:4]) + ("…" if len(late) > 4 else "") if len(late) > 1 else
                    _("It was to end on %(d)s. Finish it, or move it.") % {"d": _d(new.end_date)},
                    reverse("work:roadmap", args=[new.roadmap_id]), f"work:roadmap:{new.pk}:{new.end_date.isoformat()}"))
    return out


# ── Goals and zakat ─────────────────────────────────────────────────────────

def goals(user, today):
    from apps.core.templatetags.ui import money
    from apps.goals.services import goal_rows

    out = []
    for p in goal_rows(user, today=today):
        g, url = p["goal"], reverse("goal_detail", args=[p["goal"].pk])
        if p["state"] == "overdue":
            out.append((Kind.GOAL, Level.WARN, _("%(goal)s: its day has passed") % {"goal": g.name},
                        _("%(left)s still to save. Pick a new day, or finish it now.") % {"left": money(p["remaining"])},
                        url, f"goal-late:{g.pk}:{g.target_date.isoformat()}"))
        elif p["state"] == "behind":
            out.append((Kind.GOAL, Level.INFO, _("%(goal)s is falling behind") % {"goal": g.name},
                        _("Saving %(need)s a month gets you there by %(d)s. Lately it's been about %(pace)s.") % {
                            "need": money(p["needed_per_month"]), "d": date_format(g.target_date, "j M Y"), "pace": money(max(p["pace"], 0))},
                        url, f"goal-behind:{g.pk}:{today:%Y-%m}"))
    return out


def zakat(user, today, s):
    from apps.zakat.services import reminder

    r = reminder(user, today, s.zakat_days)
    return [(Kind.DUE, Level.WARN if r["late"] or r["days"] <= 1 else Level.INFO, r["title"], r["text"], reverse("zakat"), "zakat:" + r["key"])] if r else []


def household(user, today, s):
    """Early in a month: last month's account of each member is ready to send (household/month_end.py), until it's sent."""
    from apps.household import month_end

    found = month_end.waiting(user, today, s.household_send_days)
    if not found:
        return []
    month, left = found
    names = ", ".join(a.member.name for a in left[:3]) + ("…" if len(left) > 3 else "")
    return [(Kind.DUE, Level.INFO, _("%(m)s's bazar accounts are ready to send") % {"m": date_format(month, "F")},
             ngettext("A message is written for %(who)s: what they bought, what you gave back and what's left.",
                      "A message is written for each of %(who)s: what they bought, what you gave back and what's left.", len(left)) % {"who": names},
             reverse("household_messages") + f"?month={month:%Y-%m}", f"household:{month:%Y-%m}")]


def year(user, today, s):
    """The first days of January: the year that ended, on one page (overview/year.py)."""
    from apps.overview.year import bell

    y = bell(user, today, s.year_page_days)
    return [(Kind.DUE, Level.INFO, _("Your %(y)s, on one page") % {"y": y}, _("What came in, what you kept, your best month, and budgets for the new year from what you really spent."),
             reverse("year") + f"?year={y}", f"year:{y}")] if y else []


def pay_day(user, today, s):
    """Money came in: who to pay back this month (overview/pay_day.py)."""
    from apps.overview.pay_day import bell

    return bell(user, today, s)


def pay_month(user, today, s):
    """How last month went against the pay-back plan (overview/pay_back_months.py)."""
    from apps.overview.pay_back_months import bell

    return bell(user, today, s)


def agreed(user, today, s):
    """Did they agree to the new day you asked for? (overview/pay_back.py)"""
    from apps.overview.pay_back import agree_bell

    return agree_bell(user, today, s)


def warranties(user, today, s):
    """A warranty ends soon (expense/warranties.py)."""
    from apps.expense.warranties import bell

    return bell(user, today, s)


def big_costs(user, today, s):
    """Eid, school fees, insurance… is near: is the money put aside? (goals/big_costs.py)"""
    from apps.goals.big_costs import bell

    return bell(user, today, s)


def samity_run(user, today, s):
    """Who hasn't paid into a samity you run (goals/samity_run.py)."""
    from apps.goals.samity_run import bell

    return bell(user, today, s)


def things(user, today, s):
    """A thing somebody has of yours, or you of theirs, should go back (debtors/things.py)."""
    from apps.debtors.things import bell

    return bell(user, today, s)


def balances(user, today, s):
    """Nobody has matched the wallets and cards to the real thing for a while (wallets/check.py): asked once each time that many days go by."""
    from apps.wallets.check import overdue, sooner

    found = overdue(user, today, s.balance_check_days)
    if not found:
        again = sooner(user, today, s.balance_check_days)          # wrong again and again: those few, after half the days
        return [(Kind.DUE, Level.INFO, _("%(names)s: check it a bit sooner") % {"names": ", ".join(x.name for x in again)},
                 _("It had to be corrected in most of its last checks. A look now, while you still remember, finds what was forgotten."),
                 reverse("wallet_check"), "balances-soon:" + ",".join(f"{x._meta.model_name[0]}{x.pk}:{x.checked_on}" for x in again))] if again else []
    last, ever = found
    days = (today - last).days
    return [(Kind.DUE, Level.INFO, _("Do your balances still match?"),
             (_("You last checked %(n)s days ago. Count the cash, look in the bank apps, type what they show: a few minutes.") if ever else
              _("It's been %(n)s days and they were never checked. Count the cash, look in the bank apps, type what they show: a few minutes.")) % {"n": days},
             reverse("wallet_check"), f"balances:{last.isoformat()}:{days // s.balance_check_days}")]


def family(user, today, s):
    """Two things nobody would think of by themselves: a sheet for the family nobody has looked at for a year (accounts/sheet.py),
    and a trusted person who never finished the practice run (accounts/trusted.py)."""
    from apps.accounts import sheet, trusted

    out = []
    since = sheet.check_due(user, sheet.of(user), s.sheet_check_months)
    if since:
        day = timezone.localtime(since).date()
        out.append((Kind.SAFETY, Level.WARN, _("Is your “If something happens” sheet still right?"),
                    _("You last looked at it on %(day)s. Phone numbers and banks change. Checking takes a minute.") % {"day": date_format(day, "j M Y")},
                    reverse("safety_sheet"), f"sheet-check:{day}"))
    if s.practice_remind_days and trusted.on():
        for t in trusted.of(user):
            if t.unfinished:
                day = timezone.localtime(t.practice_sent_at).date()
                out.append((Kind.SAFETY, Level.WARN, _("%(name)s hasn't finished the practice run") % {"name": t.name},
                            _("We emailed it on %(day)s. One tap sends it again, and a call from you helps.") % {"day": date_format(day, "j M Y")},
                            reverse("trusted_people") + f"#p{t.pk}", f"practice-late:{t.pk}:{day}"))
    return out
