"""A merchant's own page: "I've given it back", "I need a little more time" — said by them, confirmed by you with one tap.

The page opens with a secret link (Merchant.link_key, no sign-in): in the emails they get (promise.py, merchant_mail.py), in the
WhatsApp words you send, or copied from their page here. It shows only what they still hold and by when they said they'd give
it: no card, no bank, nothing of anyone else's. Turned off for one merchant (link_on) or for everyone
(ServerSettings.claim_link), or with a new key made, the old link opens nothing.

What they say is a MerchantClaim, and changes nothing by itself. You get an alert and an email; it waits at the top of the
cards' pages (_claims.html) until you answer:
  · yes: the money is written down (MerchantReturn), and a time they gave for the rest is set (promise.set_time)
  · no: they're emailed that it hasn't come
While one waits for you, they aren't reminded and you aren't asked the same thing twice. One of them waits at a time: saying it
again replaces it. Money or a bill of theirs written down after it answers it too.
"""
import logging
import secrets
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.core.templatetags.ui import money
from apps.wallets.models import WalletKind

from . import promise as pr
from . import services as sv
from .models import ClaimHow, Merchant, MerchantClaim, MerchantReturn

log = logging.getLogger(__name__)
ZERO = Decimal(0)
ONE = Decimal(1)
DAY_MOST = 12            # what one merchant can say in a day: more is someone playing with the link
KINDS = {ClaimHow.CASH: WalletKind.CASH, ClaimHow.BANK: WalletKind.BANK, ClaimHow.MOBILE: WalletKind.MOBILE}


# ── The link ────────────────────────────────────────────────────────────────

def takes_photo(s=None):
    """The biggest photo they can add, in MB (0: they can't)."""
    s = s or pr._settings()
    return s.claim_photo_mb if s.claim_photo else 0


def link_works(m, s=None):
    return bool((s or pr._settings()).claim_link and m.link_on and m.is_active)


def key_of(m, new=False):
    """Their key, made now if there's none (`new`: another one — the old link opens nothing from now on)."""
    if new or not m.link_key:
        was, m.link_key = m.link_key, secrets.token_urlsafe(24)
        if new:
            Merchant.objects.filter(pk=m.pk).update(link_key=m.link_key)
        elif not Merchant.objects.filter(pk=m.pk, link_key=was).update(link_key=m.link_key):      # made this very moment by another page
            m.link_key = Merchant.objects.values_list("link_key", flat=True).get(pk=m.pk)
    return m.link_key


def link(m, base):
    """https://…/cards/p/<key>/ — "" when it's off, or the site's address isn't known."""
    return base.rstrip("/") + reverse("card_merchant_page", args=[key_of(m)]) if base and link_works(m) else ""


def by_key(key):
    """The merchant of a link, or None."""
    if not key or len(key) < 20 or not pr._settings().claim_link:
        return None
    return Merchant.objects.filter(link_key=key, link_on=True, is_active=True, user__is_active=True).select_related("user", "user__profile").first()


# ── What waits for you ──────────────────────────────────────────────────────

@dataclass
class Waiting:
    """One claim to answer, with what the pages need."""
    claim: MerchantClaim
    row: object                  # services.MerchantRow
    amount: Decimal              # …never more than they still owe
    day: object                  # the day it's written down under
    first: object                # the oldest payment they hold money of: OpenMoney
    where: str = "used"          # the wallet picked already (its pk), or "used"

    @property
    def merchant(self):
        return self.row.merchant

    @property
    def rest(self):
        return max(self.row.owed - self.amount, ZERO)

    @property
    def is_bill(self):
        return self.claim.how == ClaimHow.BILL

    @property
    def too_late(self):
        """The time they ask for is no use for the bill the money is for."""
        return self.claim.until is not None and timezone.localtime(self.claim.until).date() >= self.first.needed_by


def _answered(row, claim):
    """Written down since: money back, or a bill they paid."""
    return any(x["kind"] != "card" and x["obj"].created_at > claim.said_at for x in row.moves)


def waiting(rows):
    """[Waiting], the oldest first. `rows`: services.merchant_rows."""
    by = {r.merchant.pk: r for r in rows if r.owed >= ONE}
    out = []
    for c in MerchantClaim.objects.filter(merchant__in=list(by), status=MerchantClaim.OPEN).order_by("said_at", "pk") if by else ():
        row = by[c.merchant_id]
        open_ = sv.merchant_open(row)
        if not open_ or _answered(row, c):
            continue
        day = max(timezone.localtime(c.said_at).date(), open_[0].entry.date)
        out.append(Waiting(c, row, min(c.amount, row.owed), day, open_[0]))
    return out


def waiting_ids(user):
    """{merchant pk} with a claim not answered — a light first look (waiting() knows better)."""
    return set(MerchantClaim.objects.filter(merchant__user=user, status=MerchantClaim.OPEN).values_list("merchant", flat=True))


def place(items, wallets):
    """Pick where the money most likely is, for each: where this merchant's last money went, if it can be that; else the first
    wallet of the kind they said."""
    for w in items:
        kind = KINDS.get(w.claim.how)
        last = MerchantReturn.objects.filter(merchant=w.merchant).order_by("-date", "-pk").values("wallet").first()
        of_kind = [x for x in wallets if kind is None or x.kind == kind]
        if last and last["wallet"] is None and w.claim.how in ("", ClaimHow.CASH):
            w.where = "used"
        elif last and any(x.pk == last["wallet"] for x in of_kind):
            w.where = str(last["wallet"])
        elif kind is not None and of_kind:
            w.where = str(of_kind[0].pk)
    return items


# ── They say it ─────────────────────────────────────────────────────────────

def too_many(m, now=None):
    return MerchantClaim.objects.filter(merchant=m, said_at__gte=(now or timezone.now()) - timedelta(days=1)).count() >= DAY_MOST


def say(m, amount=ZERO, how="", until=None, note="", base="", photo=None):
    """Their word is kept, and you're told. `photo`: proof.clean's. Returns the claim."""
    now = timezone.now()
    MerchantClaim.objects.filter(merchant=m, status=MerchantClaim.OPEN).update(status=MerchantClaim.GONE, answered_at=now)
    c = MerchantClaim(merchant=m, amount=amount, how=how if amount else "", until=until, note=note[:200], said_at=now)
    if photo is not None and amount:
        c.photo.save(photo.name, photo, save=False)
    c.save()
    tell_you(c, base)
    return c


def words(c):
    """(title, text) for the alert and the email."""
    v = {"m": c.merchant.name, "a": money(c.amount), "t": pr.when_text(c.until) if c.until else "", "h": c.get_how_display()}
    if not c.amount:
        return _("%(m)s asks for more time, until %(t)s") % v, _("They'd give your money back by then. Is that all right?")
    if c.how == ClaimHow.BILL:
        title, text = _("%(m)s says they paid %(a)s of your card bill") % v, _("Check it with the bank, then write the bill payment down.")
    else:
        title = _("%(m)s says they gave you %(a)s") % v
        text = _("Did you get it? One tap writes it down.")
    if c.photo:
        text += " " + _("They sent a photo.")
    if c.until:
        text += " " + _("They'll give the rest by %(t)s.") % v
    return title, text


def url_for(c):
    return reverse("card_merchant_detail", args=[c.merchant_id]) + "#claims"


def bell_key(c):
    return f"card:claim:{c.pk}"


def tell_you(c, base=""):
    """The bell (and the phone), and an email unless your card emails are off."""
    from django.core.mail import EmailMultiAlternatives
    from django.template.loader import render_to_string

    from apps.accounts.models import UserProfile
    from apps.business.core.summary import site_url
    from apps.notifications import services as notify
    from apps.notifications.models import Kind, Level

    user = c.merchant.user
    profile, _created = UserProfile.objects.get_or_create(user=user)
    with translation.override(profile.language or "en"):
        title, text = words(c)
        notify.add(user, Kind.CARD, title, body=text + (f" “{c.note}”" if c.note else ""), url=url_for(c), level=Level.WARN, key=bell_key(c))
        if not (user.email and profile.card_alerts):
            return
        ctx = {"c": c, "m": c.merchant, "title": title, "text": text, "url": (base or site_url()).rstrip("/") + url_for(c), "when": pr.when_text(c.said_at)}
        msg = EmailMultiAlternatives(title, render_to_string("cards/email/claim.txt", ctx), None, [user.email],
                                     reply_to=[c.merchant.email] if c.merchant.email else None)
        msg.attach_alternative(render_to_string("cards/email/claim.html", ctx), "text/html")
    pr._send(lambda: msg, user)


def bells(user, today):
    """[(kind, level, title, text, url, key)] for the bell's own check: the same key, so it's marked read once it's answered."""
    from apps.notifications.models import Kind, Level

    if not waiting_ids(user):
        return []
    return [(Kind.CARD, Level.WARN, *words(w.claim), url_for(w.claim), bell_key(w.claim)) for w in waiting(sv.merchant_rows(user, today))]


# ── You answer ──────────────────────────────────────────────────────────────

def told(m, most=8):
    """What they've said on their page and you've answered, newest first — with the photos, to look at later."""
    return m.claims.filter(status__in=(MerchantClaim.YES, MerchantClaim.NO))[:most]


def answer(c, status):
    """Once: False when it was answered (or taken back) meanwhile."""
    return bool(MerchantClaim.objects.filter(pk=c.pk, status=MerchantClaim.OPEN).update(status=status, answered_at=timezone.now()))


def tell_no(user, w, base=""):
    """They're emailed that it hasn't come. True when it went."""
    from django.template.loader import render_to_string

    from . import merchant_mail as mm

    m = w.merchant
    if not mm.can_email(m):
        return False
    who, v = mm._who(user), {"a": money(w.amount)}

    def part(lang):
        ctx = {"m": m, "who": who, "amount": v["a"], "how": w.claim.get_how_display(), "when": pr.when_text(w.claim.said_at),
               "link": link(m, base), "lang": lang}
        return (render_to_string("cards/email/claim_no_part.html", ctx), render_to_string("cards/email/claim_no_part.txt", ctx),
                _("%(who)s hasn't got the %(a)s yet") % {**v, "who": who})

    return pr._send(lambda: pr.both_ways(user, m, part), user)
