"""The photo a merchant adds to "I've given it": the bank slip, the bKash screenshot.

It comes from a page without a sign-in, so nothing of the file itself is kept: it's opened as a picture, made at most SIDE pixels
long and written again as a new JPEG. What the phone wrote in it (the place, the phone's name) goes with that, and a file that
only says it's a picture never gets in. Seen only by the person the money belongs to (claim_views.photo_view).
"""
from io import BytesIO

from django.core.files.base import ContentFile
from django.utils.translation import gettext as _

SIDE = 2000                  # px: the small print of a slip can still be read
PIXELS = 25_000_000          # more than this (once a big JPEG has been read at a smaller size) isn't opened: memory
KINDS = ("JPEG", "PNG", "WEBP")


class BadPhoto(ValueError):
    """With a message for people."""


def clean(f, mb):
    """The photo as a new, small JPEG (ContentFile). Raises BadPhoto."""
    from PIL import Image, ImageOps

    if f.size > mb * 1024 * 1024:
        raise BadPhoto(_("The photo is too big (over %(mb)s MB). Try a smaller one.") % {"mb": mb})
    try:
        with Image.open(f, formats=KINDS) as im:
            im.draft("RGB", (SIDE, SIDE))                    # a big JPEG is read at a half, a quarter…: less memory
            if im.width * im.height > PIXELS:
                raise BadPhoto(_("The photo is too big. Try a screenshot of it."))
            im = ImageOps.exif_transpose(im)                 # the right way up, before what says so is dropped
            im.thumbnail((SIDE, SIDE))
            im = im.convert("RGBA")
            out = Image.new("RGB", im.size, "white")
            out.paste(im, mask=im.getchannel("A"))
    except BadPhoto:
        raise
    except Exception as e:                                   # not a picture, or a broken one: whatever the reader says
        raise BadPhoto(_("That photo can't be opened. Send a JPEG or PNG photo, or a screenshot.")) from e
    buf = BytesIO()
    out.save(buf, "JPEG", quality=82, optimize=True)
    return ContentFile(buf.getvalue(), name="proof.jpg")
