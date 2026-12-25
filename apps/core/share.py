"""What another app on the phone shared with FinTrack (the installed app's share target, core/pwa.py).

It comes as a POST: a bank's message must not sit in the page's address, where the phone's history and the server's log keep it.
Android sends it with no form of ours before it, so there is no CSRF token to check — which is why nothing is saved here. Each
page only carries what was shared to a form of the app's own, and the person goes on from there:

  a statement PDF        → which card it is of, its password, and the statement reader (cards/bank_pdf.py)
  a bank's SMS on a card → the SMS reader (cards/from_sms.py), at once; its offer → the offer form (cards/offer_sms.py)
  anything else          → a task, a note, something to read (Productivity), for those who have it

The PDF goes back to the phone inside the page (never to the disk or the database), and is sent on from there.
"""
import base64
import os
import re

from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt

LINK = re.compile(r"https?://\S+")


def card_sms(user, text):
    """The shared text when it's a bank's message about a card (and there's a card to put it on), else ""."""
    from django.utils import timezone

    from apps.cards.models import Card
    from apps.cards.sms import MANY_CHARS, is_offer, read_new, split

    parts = split(text[:MANY_CHARS]) or [text]
    x = read_new(parts[0], timezone.localdate())
    if is_offer(parts[0]):                             # "10% cashback at Shwapno with your EBL card" — not every shop's own advert
        if not re.search(r"card|কার্ড|visa|master|amex|american express|\bbank\b|ব্যাংক", text, re.I):
            return ""
    elif not (x.last4 or "card" in text.lower()) or not (x.amounts or x.usd) or x.nothing:
        return ""
    return text[:MANY_CHARS] if Card.objects.filter(user=user, is_active=True).exists() else ""


@csrf_exempt
@never_cache
def share_in_view(request):
    if not request.user.is_authenticated:
        messages.info(request, _("Sign in first, then share it again."))
        return redirect("login")
    if request.method != "POST":                       # reloaded, or its address opened: there's nothing in it any more
        messages.info(request, _("Share it again from the other app: nothing of it was kept."))
        return redirect("home")
    up = request.FILES.get("file")
    if up is not None:
        return _pdf(request, up)
    title, text, url = (request.POST.get(k, "").strip() for k in ("title", "text", "url"))
    sms = card_sms(request.user, text or title)
    if sms:
        return render(request, "core/share_sms.html", {"sms": sms})
    return _keep(request, title, text, url)


def _pdf(request, up):
    from apps.cards.bank_pdf import MAX_BYTES
    from apps.cards.models import Card

    cards = list(Card.objects.filter(user=request.user, is_active=True).select_related("bank"))
    if not cards:
        messages.info(request, _("Add your card first, then share its statement again."))
        return redirect("card_create")
    if up.size > MAX_BYTES:
        messages.error(request, _("The file is too big: up to 5 MB."))
        return redirect("card_dashboard")
    data = up.read()
    if not data[:1024].lstrip().startswith(b"%PDF"):
        messages.error(request, _("That isn't a PDF file."))
        return redirect("card_dashboard")
    name = os.path.basename(up.name or "")[:120] or "statement.pdf"
    return render(request, "core/share_pdf.html", {"cards": cards, "name": name, "data": base64.b64encode(data).decode()})


def _keep(request, title, text, url):
    from apps.productivity.access import can_use

    if not can_use(request.user):
        messages.info(request, _("FinTrack can take a bank's SMS about a card, or a card statement as a PDF. This looks like neither."))
        return redirect("home")
    from apps.productivity.views import render_work

    if not url and (m := LINK.search(text)):           # many apps put the link in the text
        url, text = m.group(0), (text[:m.start()] + text[m.end():]).strip()
    return render_work(request, "work/share.html", {"title": title or text[:200], "text": text, "url": url})
