"""A merchant's own page (claims.py, claim_views.py): what they say there waits for your one tap and changes nothing by itself;
the polite word before their time; the question about the rest once only a part came back. No real emails."""
from datetime import date
from decimal import Decimal as D

from django.core import mail
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import UserProfile
from apps.notifications.models import Notification
from apps.wallets.models import Wallet

from .. import claims as cl
from .. import merchant_mail as mm
from .. import promise as pr
from .. import services as sv
from ..models import CardEntry, Merchant, MerchantClaim, MerchantReturn
from .test_promise import PromiseBase, at


class ClaimBase(PromiseBase):
    def setUp(self):
        super().setUp()
        self.home = Wallet.objects.create(user=self.me, name="Home cash", kind="cash", opening_date=date(2026, 1, 1))
        self.guest = Client()

    @property
    def url(self):
        return reverse("card_merchant_page", args=[cl.key_of(self.rahim)])

    def owed(self):
        return sv.merchant_owed(self.rahim, timezone.localdate())

    def say(self, lang="en", **data):
        return self.guest.post(self.url + f"?lang={lang}", {"do": "given", "amount": "50000", "how": "cash", **data})

    def claim(self):
        return MerchantClaim.objects.filter(merchant=self.rahim, status="open").first()

    def answer(self, c=None, **data):
        return self.client.post(reverse("card_claim_answer", args=[(c or self.claim()).pk]), {"answer": "yes", **data}, follow=True)


class PageTests(ClaimBase):
    def test_opens_without_signing_in_and_shows_only_their_money(self):
        self.pay(at(26, 17), 50000)
        self.pay(None, 20000, card=self.city)
        r = self.guest.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "70,000")
        self.assertContains(r, "টাকা দিয়েছি")
        for private in ("UCB", "City", "me@example.com", "rahim@example.com", "200,000"):
            self.assertNotContains(r, private)
        self.assertIn("noindex", r["X-Robots-Tag"])
        self.assertIn("no-store", r["Cache-Control"])
        self.assertContains(self.guest.get(self.url + "?lang=en"), "I've given it")

    def test_a_wrong_an_old_and_a_turned_off_link_open_nothing(self):
        self.pay()
        old = self.url
        self.assertEqual(self.guest.get(reverse("card_merchant_page", args=["x" * 32])).status_code, 410)
        self.client.post(reverse("card_merchant_link", args=[self.rahim.pk]), {"do": "new"})
        self.rahim.refresh_from_db()
        self.assertNotEqual(old, self.url)
        self.assertEqual(self.guest.get(old).status_code, 410)
        self.assertEqual(self.guest.get(self.url).status_code, 200)
        self.client.post(reverse("card_merchant_link", args=[self.rahim.pk]), {"do": "off"})
        self.assertEqual(self.guest.get(self.url).status_code, 410)
        self.assertEqual(self.guest.post(self.url, {"do": "given", "amount": "5", "how": "cash"}).status_code, 410)
        self.client.post(reverse("card_merchant_link", args=[self.rahim.pk]), {"do": "on"})
        self.assertEqual(self.guest.get(self.url).status_code, 200)
        self.site(claim_link=False)
        self.assertEqual(self.guest.get(self.url).status_code, 410)

    def test_merchants_without_a_key_dont_open_with_an_empty_one(self):
        self.assertIsNone(cl.by_key(""))

    def test_nothing_owed(self):
        r = self.guest.get(self.url + "?lang=en")
        self.assertContains(r, "All settled")
        self.assertNotContains(r, 'name="amount"')
        self.say()
        self.assertFalse(MerchantClaim.objects.exists())

    def test_saying_it_changes_nothing_and_tells_you(self):
        self.pay()
        mail.outbox.clear()
        r = self.say(note="bKash TrxID 9XA")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.owed(), D(50000))
        self.assertFalse(MerchantReturn.objects.exists())
        c = self.claim()
        self.assertEqual((c.amount, c.how, c.until), (D(50000), "cash", None))
        n = Notification.objects.get(key=cl.bell_key(c))
        self.assertIn("50,000", n.title)
        self.assertEqual([m.to for m in mail.outbox], [["me@example.com"]])
        self.assertIn("9XA", mail.outbox[0].body)
        self.assertIn("#claims", mail.outbox[0].body)
        self.assertContains(self.guest.get(self.url + "?lang=en"), "has been told")

    def test_what_they_cant_say(self):
        self.pay()
        for bad in ({"amount": "50001"}, {"amount": ""}, {"amount": "-5"}, {"amount": "abc"}, {"how": "gold"}, {"amount": "20000", "day": "2026-12-01"},
                    {"amount": "20000", "day": "nonsense"}, {"amount": "20000", "day": "2027-12-01"}, {"do": "later"}, {"do": "later", "day": "2026-12-26", "time": "01:00"}):
            r = self.say(**bad)
            self.assertEqual(r.status_code, 400, bad)
            self.assertContains(r, 'role="alert"', status_code=400)
        self.assertFalse(MerchantClaim.objects.exists())

    def test_twelve_a_day_at_most_and_the_last_one_counts(self):
        self.pay()
        for i in range(cl.DAY_MOST):
            self.assertEqual(self.say(amount=str(1000 + i)).status_code, 302)
        self.assertEqual(self.say().status_code, 400)
        self.assertEqual(MerchantClaim.objects.filter(status="open").count(), 1)
        self.assertEqual(self.claim().amount, D(1011))

    def test_taken_back_by_them(self):
        self.pay()
        self.say()
        self.guest.post(self.url, {"do": "undo"})
        self.assertIsNone(self.claim())
        self.assertNotContains(self.client.get(reverse("card_today")), 'id="claims"')

    def test_a_note_is_shown_as_text(self):
        self.pay()
        self.say(note="<script>alert(1)</script>")
        for page in (self.client.get(reverse("card_dashboard"), {"part": "all"}), self.guest.get(self.url)):
            self.assertNotContains(page, "<script>alert(1)")
        self.assertNotIn("<script>alert(1)", mail.outbox[-1].alternatives[0][0])


class AnswerTests(ClaimBase):
    def test_shown_on_every_card_page_and_one_tap_writes_it_down(self):
        self.pay()
        self.say()
        for name in ("card_dashboard", "card_plan", "card_today"):
            self.assertContains(self.client.get(reverse(name), {"part": "all"}), 'id="claims"', msg_prefix=name)
        r = self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk]))
        self.assertContains(r, "Yes, I got it")
        self.assertEqual(r.context["claims"]["rows"][0].where, str(self.home.pk))          # cash: the cash wallet is picked already
        self.answer(where=str(self.home.pk), keep="1")
        got = MerchantReturn.objects.get()
        self.assertEqual((got.amount, got.wallet, got.date, got.for_bills, got.for_card), (D(50000), self.home, date(2026, 12, 26), True, None))
        self.assertEqual(self.owed(), 0)
        self.assertContains(self.guest.get(self.url + "?lang=en"), "All settled")

    def test_kept_money_does_what_the_plan_counted_on(self):
        """City's bill comes long before UCB's, the card the merchant took from: the money back is no worse than while they had it."""
        from .. import plan as pl

        CardEntry.objects.create(card=self.city, kind="buy", amount=D(80000), date=date(2026, 12, 2), note="fridge")
        self.go(at(20, 15))
        self.pay(None, 50000, day=date(2026, 12, 19))

        def plan():
            return pl.simulate(pl.prepare(self.me, timezone.localdate()), D(10000), {})

        before = plan()
        self.assertTrue(any(p.kind == "merchant" for p in before.bills[0].parts))
        self.say()
        self.answer(where=str(self.home.pk), keep="1")
        after = plan()
        self.assertEqual(after.short, before.short)
        self.assertEqual(next(p.amount for p in after.bills[0].parts if p.kind == "held"), D(50000))

    def test_twice_is_written_down_once(self):
        self.pay()
        self.say()
        c = self.claim()
        self.answer(c, where="used")
        self.answer(c, where="used")
        self.assertEqual(MerchantReturn.objects.count(), 1)

    def test_given_at_home(self):
        self.pay()
        self.say()
        self.answer(where="used")
        self.assertIsNone(MerchantReturn.objects.get().wallet)

    def test_without_a_place_nothing_is_written(self):
        self.pay()
        self.say()
        for where in ("", "999999", "x"):
            self.answer(where=where)
        self.assertFalse(MerchantReturn.objects.exists())
        self.assertIsNotNone(self.claim())

    def test_a_part_with_a_time_for_the_rest(self):
        e = self.pay(at(26, 17))
        self.say(amount="30000", day="2026-12-28", time="18:00")
        r = self.answer(where="used")
        e.refresh_from_db()
        self.assertEqual((self.owed(), e.back_at), (D(20000), at(28, 18)))
        self.assertNotContains(r, 'id="rest"')                       # they've said when already

    def test_a_part_without_one_asks_you(self):
        e = self.pay(at(26, 17))
        self.say(amount="30000")
        r = self.answer(where="used")
        self.assertContains(r, 'id="rest"')
        self.assertContains(r, "20,000")
        self.client.post(reverse("card_promise", args=[self.rahim.pk]), {"entry": [e.pk], "in": "1"})
        e.refresh_from_db()
        self.assertEqual(timezone.localtime(e.back_at).date(), date(2026, 12, 27))

    def test_no_emails_them_and_nothing_is_written(self):
        self.pay(at(26, 14))
        self.say()
        mail.outbox.clear()
        self.answer(answer="no")
        self.assertEqual(self.owed(), D(50000))
        theirs = [m for m in mail.outbox if m.to == ["rahim@example.com"]]
        self.assertEqual(len(theirs), 1)
        self.assertIn(self.url, theirs[0].body)
        self.assertContains(self.guest.get(self.url + "?lang=en"), "hasn't got the")

    def test_more_time(self):
        e = self.pay(at(26, 17))
        self.say(do="later", day="2026-12-29", time="16:00")
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "asks for time until")
        self.answer()
        e.refresh_from_db()
        self.assertEqual(e.back_at, at(29, 16))
        self.say(do="later", day="2027-01-05")
        self.answer(answer="no")
        e.refresh_from_db()
        self.assertEqual(e.back_at, at(29, 16))

    def test_a_bill_they_say_they_paid_goes_to_its_own_form(self):
        self.pay()
        self.say(how="bill")
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, "source=merchant&amp;merchant=")
        self.assertEqual(self.client.get(reverse("card_entry_new", args=["pay"]) + f"?source=merchant&merchant={self.rahim.pk}&amount=50000").status_code, 200)
        self.answer(where="used")
        self.assertFalse(MerchantReturn.objects.exists())

    def test_money_written_down_by_hand_answers_it(self):
        self.pay()
        self.say()
        self.go(at(26, 15, 40))
        self.back(20000)
        self.assertEqual(cl.waiting(sv.merchant_rows(self.me, timezone.localdate())), [])

    def test_someone_elses(self):
        from django.contrib.auth import get_user_model

        self.pay()
        self.say()
        other = Client()
        other.force_login(get_user_model().objects.create_user("other", password="x"))
        self.assertEqual(other.post(reverse("card_claim_answer", args=[self.claim().pk]), {"answer": "yes", "where": "used"}).status_code, 404)
        self.assertEqual(other.post(reverse("card_merchant_link", args=[self.rahim.pk]), {"do": "off"}).status_code, 404)

    def test_no_reminder_and_no_second_question_while_it_waits(self):
        self.pay(at(26, 16))
        self.say()
        self.assertEqual(self.look(at(26, 17))[1], [])
        r = self.client.get(reverse("card_today"))
        self.assertIsNone(r.context["money_back"])
        self.answer(answer="no")
        self.assertEqual(self.look(at(26, 17, 30))[1], [])           # they've just been told
        self.assertIn("rahim@example.com", self.look(at(27, 18))[1])


class SoonTests(ClaimBase):
    def setUp(self):
        super().setUp()
        self.site(promise_before=3)

    def test_once_three_hours_before(self):
        self.pay(at(27, 18))
        self.assertEqual(self.look(at(27, 14, 59))[1], [])
        self.assertEqual(self.look(at(27, 15, 1))[1], ["rahim@example.com"])
        self.assertIn("Just a reminder", mail.outbox[0].body)
        self.assertIn(self.url, mail.outbox[0].body)
        self.assertEqual(self.look(at(27, 15, 2))[1], [])
        self.assertIn("rahim@example.com", self.look(at(27, 18, 1))[1])      # and the usual word when it's over

    def test_not_when_off_given_back_or_set_just_before(self):
        self.site(promise_before=0)
        self.pay(at(27, 18))
        self.assertEqual(self.look(at(27, 16))[1], [])
        self.site(promise_before=3)
        self.back(50000)
        self.assertEqual(self.look(at(27, 16, 1))[1], [])
        self.pay(at(27, 18))                                         # said at 4 pm for 6 pm
        self.assertEqual(self.look(at(27, 16, 5))[1], [])

    def test_a_new_time_gets_its_own_word(self):
        e = self.pay(at(27, 18))
        self.look(at(27, 16))
        pr.set_time([e], at(29, 18))
        self.assertEqual(self.look(at(28, 18))[1], [])
        self.assertEqual(self.look(at(29, 16))[1], ["rahim@example.com"])


class LinkInEmailsTests(ClaimBase):
    def test_in_the_late_email_in_both_languages_unless_off(self):
        self.pay(at(26, 16))
        self.look(at(26, 16, 5))
        m = next(x for x in mail.outbox if x.to == ["rahim@example.com"])
        html = m.alternatives[0][0]
        self.assertIn(self.url + "#given", html)
        self.assertIn(self.url + "?lang=en#given", html)
        self.assertIn(self.url + "?lang=en#time", html)
        Merchant.objects.filter(pk=self.rahim.pk).update(link_on=False)
        self.look(at(27, 18))
        self.assertNotIn("/cards/p/", next(x for x in mail.outbox if x.to == ["rahim@example.com"]).alternatives[0][0])

    def test_in_the_ordinary_reminder(self):
        self.pay()
        row = sv.merchant_rows(self.me, timezone.localdate())[0]
        self.assertIn(self.url, mm.message(self.me, row, mm.Step("x", "before", 3), timezone.localdate()).body)


class RestTests(ClaimBase):
    def test_a_new_time_after_a_missed_one_counts_it(self):
        e = self.pay(at(26, 14))
        pr.set_time([e], at(28, 18))
        e.refresh_from_db()
        self.assertEqual(e.back_missed, 1)
        pr.set_time([e], at(29, 18))                                 # moved before it was over: not missed
        e.refresh_from_db()
        self.assertEqual(e.back_missed, 1)

    def test_all_of_it_back_asks_nothing(self):
        self.pay(at(26, 14))
        self.say()
        self.assertNotContains(self.answer(where="used"), 'id="rest"')


def picture(kind="PNG", size=(1200, 2600), color="red", **kw):
    from io import BytesIO

    from django.core.files.uploadedfile import SimpleUploadedFile
    from PIL import Image

    b = BytesIO()
    Image.new("RGB", size, color).save(b, kind, **kw)
    return SimpleUploadedFile("Screenshot of bKash.png", b.getvalue(), content_type="image/png")


class PhotoTests(ClaimBase):
    """The slip or screenshot they add: opened, made small, written again — and shown to nobody but you."""

    def setUp(self):
        import shutil
        import tempfile

        from django.test import override_settings

        super().setUp()
        self.dir = tempfile.mkdtemp(prefix="fintrack-proof-")
        o = override_settings(MEDIA_ROOT=self.dir)
        o.enable()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.addCleanup(o.disable)
        self.pay()

    def photo(self, c):
        return reverse("card_claim_photo", args=[c.pk])

    def test_it_waits_with_the_claim_and_stays_after_the_answer(self):
        from PIL import Image

        self.assertEqual(self.say(photo=picture()).status_code, 302)
        c = self.claim()
        self.assertIn("They sent a photo.", mail.outbox[-1].body)                # the email about their word
        with Image.open(c.photo.open("rb")) as im:
            self.assertEqual((im.format, im.size), ("JPEG", (923, 2000)))
        self.assertTrue(c.photo.name.startswith(f"receipts/{self.me.pk}/claim-"))
        self.assertContains(self.guest.get(self.url + "?lang=en"), "Your photo was sent too.")
        self.assertNotContains(self.guest.get(self.url + "?lang=en"), c.photo.name)
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), self.photo(c))
        r = self.client.get(self.photo(c))
        self.assertEqual((r.status_code, r["Content-Type"], r["X-Content-Type-Options"]), (200, "image/jpeg", "nosniff"))
        self.assertTrue(b"".join(r.streaming_content).startswith(b"\xff\xd8"))
        self.answer(where="used")
        self.assertContains(self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk])), self.photo(c))

    def test_nobody_else_sees_it(self):
        from django.contrib.auth.models import User

        self.say(photo=picture())
        self.assertEqual(self.guest.get(self.photo(self.claim())).status_code, 302)
        other = Client()
        other.force_login(User.objects.create_user("other", password="x"))
        self.assertEqual(other.get(self.photo(self.claim())).status_code, 404)

    def test_what_the_phone_wrote_in_it_is_taken_out(self):
        from PIL import Image

        ex = Image.Exif()
        ex[0x010F], ex[0x0112] = "Secret phone", 6
        self.say(photo=picture("JPEG", (400, 200), exif=ex, comment=b"at home"))
        raw = self.claim().photo.open("rb").read()
        self.assertNotIn(b"Secret phone", raw)
        self.assertNotIn(b"at home", raw)
        with Image.open(self.claim().photo.open("rb")) as im:
            self.assertEqual(im.size, (200, 400))                      # the right way up

    def test_what_is_not_a_photo_is_refused(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        whole = picture().read()
        for blob in (b"<svg onload=alert(1)>", b"GIF89a<script>", whole[:200], b"%PDF-1.7"):
            r = self.say(photo=SimpleUploadedFile("slip.jpg", blob, content_type="image/jpeg"))
            self.assertContains(r, "can&#x27;t be opened", status_code=400)
        self.site(claim_photo_mb=1)
        r = self.say(photo=SimpleUploadedFile("slip.jpg", b"x" * (1024 * 1024 + 1), content_type="image/jpeg"))
        self.assertContains(r, "over 1 MB", status_code=400)
        self.assertFalse(MerchantClaim.objects.exists())

    def test_another_mistake_says_to_add_it_again(self):
        self.assertContains(self.say(amount="", photo=picture()), "Add the photo again too.", status_code=400)

    def test_turned_off_there_is_none(self):
        self.site(claim_photo=False)
        self.assertNotContains(self.guest.get(self.url), 'type="file"')
        self.say(photo=picture())
        self.assertFalse(self.claim().photo)
        self.assertEqual(self.client.get(self.photo(self.claim())).status_code, 404)

    def test_the_backup_carries_it(self):
        import io
        import zipfile

        from apps.core.my_data import build_zip

        self.say(photo=picture())
        names = zipfile.ZipFile(io.BytesIO(build_zip(self.me)[0])).namelist()
        self.assertIn("backup/media/" + self.claim().photo.name, names)
