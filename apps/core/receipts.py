"""Receipt photos: where they're stored, how big they may be, and a private
viewer — a receipt is only ever served to the person it belongs to (or, for
the farm, to team members who may see money), never as a public media URL.
A pond's photo comes this way too, so nothing uploaded needs /media/ to be public."""
import mimetypes
import os
import uuid

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

MAX_MB = 8
EXTENSIONS = ["jpg", "jpeg", "png", "webp", "heic", "pdf"]


def _owner_id(instance):
    """The person a record belongs to: its own `user`, or — for a loan or shop
    entry, which hangs off a creditor/debtor/shop, and a photo of a line of the
    "If something happens" sheet — that one's user."""
    owner = getattr(instance, "user_id", None)
    if owner:
        return owner
    for parent in ("creditor", "debtor", "shop", "line", "samity", "person", "trip", "card"):
        if getattr(instance, f"{parent}_id", None):
            return getattr(instance, parent).user_id
    return None


def personal_receipt_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower()[:6] or ".jpg"
    return f"receipts/{_owner_id(instance)}/{uuid.uuid4().hex}{ext}"


def max_size(f):
    if f and getattr(f, "size", 0) > MAX_MB * 1024 * 1024:
        raise ValidationError(_("The photo is too big (over %(mb)s MB). Try a smaller one.") % {"mb": MAX_MB})


RECEIPT_VALIDATORS = [FileExtensionValidator(EXTENSIONS), max_size]


class ReceiptInput(forms.ClearableFileInput):
    """Photo picker that shrinks big phone photos before upload and links the
    current receipt through the private viewer instead of its file path."""

    template_name = "partials/receipt_input.html"

    def __init__(self, attrs=None):
        super().__init__({"accept": "image/*,application/pdf", "data-shrink": "1600", **(attrs or {})})
        self.view_url = ""
        self.view_label = ""

    def get_context(self, name, value, attrs):
        ctx = super().get_context(name, value, attrs)
        ctx["widget"]["attrs"].pop("class", None)      # the input stays hidden (sr-only, in the template): its label is the button
        ctx["widget"]["view_url"] = self.view_url
        ctx["widget"]["view_label"] = self.view_label
        return ctx


def attach_viewer(form, kind, label="", name="receipt"):
    """Point the receipt widget at the private viewer for an existing receipt."""
    field = form.fields.get(name)
    if field is not None and form.instance.pk and getattr(form.instance, name, None):
        field.widget.view_url = reverse("receipt_view", args=[kind, form.instance.pk])
        field.widget.view_label = label


def memo_field(form, kind):
    """A paper memo's photo on a farm form: phone-sized upload, the size limit,
    and a link to the one already saved."""
    field = form.fields.get("receipt")
    if field is None:
        return
    field.widget = ReceiptInput()
    field.validators.append(max_size)
    field.help_text = _("A photo of the paper memo, to check later. Big photos are made smaller before they're sent.")
    attach_viewer(form, kind, _("See the memo"))


def _record(request, kind, pk):
    if kind == "expense":
        from apps.expense.models import Expense

        return get_object_or_404(Expense, pk=pk, user=request.user)
    if kind == "bazar":
        from apps.household.models import Purchase

        return get_object_or_404(Purchase, pk=pk, user=request.user)
    if kind == "loan":
        from apps.creditors.models import Transaction

        return get_object_or_404(Transaction, pk=pk, creditor__user=request.user)
    if kind == "lent":
        from apps.debtors.models import Transaction

        return get_object_or_404(Transaction, pk=pk, debtor__user=request.user)
    if kind == "shop":
        from apps.shops.models import Transaction

        return get_object_or_404(Transaction, pk=pk, shop__user=request.user)
    if kind in ("warranty", "warranty-card"):
        from apps.expense.models import Warranty

        return get_object_or_404(Warranty, pk=pk, user=request.user)
    if kind == "samity":
        from apps.goals.models import SamityEntry

        return get_object_or_404(SamityEntry, pk=pk, samity__user=request.user)
    if kind == "bill":
        from apps.debtors.models import SplitBill

        return get_object_or_404(SplitBill, pk=pk, user=request.user)
    if kind == "trip":
        from apps.debtors.models import TripBill

        return get_object_or_404(TripBill, pk=pk, trip__user=request.user)
    if kind == "thing":
        from apps.debtors.models import LentThing

        return get_object_or_404(LentThing, pk=pk, user=request.user)
    if kind == "gift":
        from apps.contributors.models import Gift

        return get_object_or_404(Gift, pk=pk, person__user=request.user)
    if kind in ("creditor-paper", "debtor-paper"):
        from .loan_paper import model_of

        return get_object_or_404(model_of(kind.split("-")[0]), pk=pk, person__user=request.user)
    if kind == "card-paper":
        from apps.cards.models import CardPaper

        return get_object_or_404(CardPaper, pk=pk, card__user=request.user)
    if kind == "sheet":
        from apps.accounts.models import SheetPhoto

        return get_object_or_404(SheetPhoto, pk=pk, line__user=request.user)
    if kind == "farm":
        from apps.business.core.access import active_membership, can
        from apps.business.finance.models import Transaction

        t = get_object_or_404(Transaction.objects.select_related("business"), pk=pk)
        m = active_membership(request)
        if m is None or m.business_id != t.business_id or not can(m, "view_finance"):
            raise Http404
        return t
    if kind == "pond":
        from apps.business.core.access import active_membership
        from apps.business.ponds.models import Pond

        m = active_membership(request)
        if m is None:
            raise Http404
        return get_object_or_404(Pond, pk=pk, business=m.business)
    if kind in ("sale", "feed"):
        # A memo is seen by whoever on the farm can see the sale or purchase it belongs to.
        from apps.business.core.access import active_membership

        if kind == "sale":
            from apps.business.sales.models import FishSale as Model
        else:
            from apps.business.feed.models import FeedPurchase as Model
        obj = get_object_or_404(Model, pk=pk)
        m = active_membership(request)
        if m is None or m.business_id != obj.business_id:
            raise Http404
        return obj
    raise Http404


SMALL, MOST_PIXELS = 320, 16_000_000       # pixels held in memory at once: the server is small


def _small(handle):
    """A little JPEG of a photo for a list, so ten of them don't cost ten full photos of mobile data. None when it
    can't be made (a PDF, a HEIC, something far too big for a small server): then the file itself goes."""
    from io import BytesIO

    from PIL import Image, ImageOps

    try:
        with Image.open(handle) as img:
            img.draft("RGB", (SMALL * 2, SMALL * 2))              # a JPEG is read at a fraction of its size
            if img.width * img.height > MOST_PIXELS:
                return None
            img = ImageOps.exif_transpose(img)
            img.thumbnail((SMALL, SMALL))
            if img.mode != "RGB":
                flat = Image.new("RGB", img.size, "white")
                img = img.convert("RGBA")
                flat.paste(img, mask=img.getchannel("A"))
                img = flat
            out = BytesIO()
            img.save(out, "JPEG", quality=72)
            return out.getvalue()
    except Exception:  # noqa: BLE001 — not a photo Pillow can read
        return None


@login_required
def receipt_view(request, kind, pk):
    """The file. ?small=1: a little picture of it."""
    record = _record(request, kind, pk)
    f = record.file if kind == "warranty-card" else getattr(record, "receipt", None) or getattr(record, "photo", None) or getattr(record, "file", None)
    if not f:
        raise Http404
    try:
        handle = f.open("rb")
    except (FileNotFoundError, OSError):
        raise Http404
    content_type = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
    if request.GET.get("small"):
        small = _small(handle)
        if small is not None:
            handle.close()
            response = HttpResponse(small, content_type="image/jpeg")
            response["Cache-Control"] = "private, max-age=86400"
            response["X-Content-Type-Options"] = "nosniff"
            return response
        handle.seek(0)
    response = FileResponse(handle, content_type=content_type)
    response["Content-Disposition"] = f'inline; filename="{os.path.basename(f.name)}"'
    response["Cache-Control"] = "private, max-age=3600"
    response["X-Content-Type-Options"] = "nosniff"
    return response
