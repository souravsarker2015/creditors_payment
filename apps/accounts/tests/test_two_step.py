"""Two-step sign-in beyond the app's code: codes by email (as the step, or the app's backup), "is it you?" before a
change, the key encrypted, trusted devices, limits, and the ways back in."""
import re
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .. import totp, twofactor
from ..models import QuickLock, SecuritySettings, ServerSettings, SignIn, TwoFactor, TwoFactorMethod, TwoFactorPolicy
from ..quicklock import keep_pin

PW = "Str0ng-pass-123"
ACCOUNT = "account_settings"


def app_code(secret, offset=0):
    return totp.code_at(secret, totp.current_step() + offset)


def mailed_code():
    return re.match(r"(\d{6}) ", mail.outbox[-1].subject).group(1)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = User.objects.create_user("rahim", "rahim@example.com", PW)
        self.codes = totp.new_recovery_codes()

    def on(self, method="app", **kw):
        self.secret = totp.new_secret()
        return TwoFactor.objects.create(
            user=self.user, method=method, secret=twofactor.keep_secret(self.secret) if method == "app" else "", enabled=True,
            enabled_at=timezone.now(), recovery_codes=[totp.hash_code(c) for c in self.codes], **kw)

    def password(self, **kw):
        return self.client.post(reverse("login"), {"username": "rahim", "password": PW, **kw})

    def verify(self, code, use="", **kw):
        return self.client.post(reverse("two_factor_verify") + (f"?use={use}" if use else ""), {"code": code, **kw})

    def signed_in(self):
        return "_auth_user_id" in self.client.session

    def later(self, seconds):
        """The same browser, so many seconds on."""
        s = self.client.session
        s[twofactor.MAILED] = [{**m, "at": m["at"] - seconds} for m in s.get(twofactor.MAILED, [])]
        if twofactor.FRESH in s:
            s[twofactor.FRESH] -= seconds
        s.save()


class EmailStepTests(Base):
    def test_turning_it_on_by_email_needs_the_code_sent_there(self):
        self.password()
        page = self.client.get(reverse("two_factor_email"))
        self.assertContains(page, "rahim@example.com")
        self.assertNotContains(page, 'name="code"')                 # nothing to type before one is sent
        self.client.post(reverse("two_factor_email"), {"action": "send"})
        code = mailed_code()
        self.assertEqual(mail.outbox[-1].to, ["rahim@example.com"])
        self.assertIn(code, mail.outbox[-1].body)
        self.assertNotIn(code, str(dict(self.client.session)))      # the session holds only its hash
        self.assertContains(self.client.post(reverse("two_factor_email"), {"code": "000000" if code != "000000" else "111111"}), "too old")
        self.assertFalse(TwoFactor.objects.exists())
        r = self.client.post(reverse("two_factor_email"), {"code": code})
        self.assertEqual(len(re.findall(r"<code>[a-z2-9]{5}-[a-z2-9]{5}</code>", r.content.decode())), 10)
        tf = TwoFactor.objects.get()
        self.assertEqual((tf.method, tf.enabled, tf.secret, tf.recovery_left), (TwoFactorMethod.EMAIL, True, "", 10))

    def test_signing_in_sends_the_code_by_itself(self):
        self.on("email")
        r = self.password(next="/wallets/")
        self.assertRedirects(r, reverse("two_factor_verify"), fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)
        page = self.client.get(reverse("two_factor_verify"))
        self.assertContains(page, "ra•••@example.com")
        self.assertNotContains(page, "rahim@example.com")           # only the password is known so far
        self.assertNotContains(page, "?use=app")
        self.assertRedirects(self.verify(mailed_code()), "/wallets/", fetch_redirect_response=False)
        self.assertTrue(self.signed_in())
        self.assertEqual(SignIn.objects.get().how, "email")

    def test_a_code_works_once_and_not_for_ever(self):
        self.on("email")
        self.password()
        code = mailed_code()
        self.later(11 * 60)
        self.assertContains(self.verify(code), "too old")
        self.client.post(reverse("two_factor_verify"), {"action": "send"})
        code = mailed_code()
        self.assertEqual(self.verify(code).status_code, 302)
        self.client.logout()
        self.password()
        if mailed_code() != code:
            self.assertEqual(self.verify(code).status_code, 200)
            self.assertFalse(self.signed_in())

    def test_a_slow_emails_code_still_works_after_send_again(self):
        self.on("email")
        self.password()
        first = mailed_code()
        self.client.post(reverse("two_factor_verify"), {"action": "send"})
        self.assertEqual(len(mail.outbox), 1)                       # asked again at once: wait a little
        self.later(60)
        self.client.post(reverse("two_factor_verify"), {"action": "send"})
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(self.verify(first).status_code, 302)

    def test_so_many_emails_an_hour(self):
        ServerSettings.objects.update_or_create(pk=1, defaults={"limit_code_mail": 3})
        self.on("email")
        self.password()
        for _i in range(5):
            self.later(60)
            self.client.post(reverse("two_factor_verify"), {"action": "send"})
        self.assertEqual(len(mail.outbox), 3)

    def test_one_persons_code_is_no_use_for_another(self):
        self.on("email")
        self.password()
        code = mailed_code()
        other = User.objects.create_user("karim", "karim@example.com", PW)
        TwoFactor.objects.create(user=other, method="email", enabled=True)
        s = self.client.session
        s[twofactor.PENDING] = {**s[twofactor.PENDING], "uid": other.pk}
        s.save()
        self.verify(code)
        self.assertFalse(self.signed_in())

    def test_when_the_email_cant_be_sent_the_recovery_code_is_the_way(self):
        self.on("email")
        with patch("django.core.mail.backends.locmem.EmailBackend.send_messages", side_effect=OSError), self.assertLogs("apps.accounts.twofactor", "ERROR"):
            self.password()
        page = self.client.get(reverse("two_factor_verify"))
        self.assertContains(page, "couldn&#x27;t be sent")
        self.assertContains(page, "?use=recovery")
        self.assertEqual(self.verify(self.codes[0], use="recovery").status_code, 302)
        self.assertTrue(self.signed_in())

    def test_moving_to_the_app_keeps_the_recovery_codes(self):
        self.on("email")
        self.password()
        self.verify(mailed_code())
        self.client.get(reverse("two_factor_setup"))
        secret = self.client.session["2fa_setup_secret"]
        self.client.post(reverse("two_factor_setup"), {"code": app_code(secret)})
        tf = TwoFactor.objects.get()
        self.assertEqual((tf.method, twofactor.secret_of(tf), tf.recovery_left), ("app", secret, 10))


class BackupByEmailTests(Base):
    def test_off_unless_chosen(self):
        self.on()
        self.password()
        page = self.client.get(reverse("two_factor_verify"))
        self.assertNotContains(page, "?use=email")
        self.client.post(reverse("two_factor_verify"), {"action": "send"})
        self.assertEqual(len(mail.outbox), 0)

    def test_chosen_it_opens_the_account_without_the_phone(self):
        self.on()
        self.password()
        self.verify(app_code(self.secret))
        self.client.post(reverse("two_factor_email"), {"action": "send"})
        self.client.post(reverse("two_factor_email"), {"code": mailed_code()})
        self.assertTrue(TwoFactor.objects.get().email_backup)
        self.client.logout()
        cache.clear()
        self.password()
        sent = len(mail.outbox)
        self.assertContains(self.client.get(reverse("two_factor_verify")), "?use=email")
        self.assertEqual(len(mail.outbox), sent)                     # the app is the usual way: no email unless asked
        self.client.post(reverse("two_factor_verify"), {"action": "send"})
        self.assertEqual(self.verify(mailed_code(), use="email").status_code, 302)
        self.client.post(reverse("two_factor_email_off"))
        self.assertFalse(TwoFactor.objects.get().email_backup)

    def test_the_admin_can_turn_email_codes_off(self):
        SecuritySettings.objects.update_or_create(pk=1, defaults={"email_codes": False})
        tf = self.on(email_backup=True)
        self.password()
        self.assertNotContains(self.client.get(reverse("two_factor_verify")), "?use=email")
        self.assertRedirects(self.verify(app_code(self.secret)), reverse("home"), fetch_redirect_response=False)
        # Someone whose only step is email isn't locked out by it.
        tf.method, tf.secret = "email", ""
        tf.save()
        self.client.logout()
        self.password()
        self.assertEqual(self.verify(mailed_code()).status_code, 302)

    @override_settings(EMAIL_BACKEND="apps.core.mailer.Backend")
    def test_not_offered_without_a_mail_server(self):
        with patch("apps.core.mailer.smtp_config", return_value=None):
            self.password()
            self.assertNotContains(self.client.get(reverse("two_factor_setup")), reverse("two_factor_email"))
            self.assertRedirects(self.client.get(reverse("two_factor_email")), reverse(ACCOUNT) + "#two-factor", fetch_redirect_response=False)


class IsItYouTests(Base):
    def test_an_open_phone_cant_put_an_app_on_the_account(self):
        self.client.force_login(self.user)
        r = self.client.get(reverse("two_factor_setup"))
        self.assertRedirects(r, reverse("two_factor_confirm") + "?next=%2Faccounts%2Faccount%2Ftwo-step%2F", fetch_redirect_response=False)
        url = r["Location"]
        self.assertContains(self.client.post(url, {"password": "wrong"}), "That password isn")
        self.assertRedirects(self.client.post(url, {"password": PW}), reverse("two_factor_setup"))

    def test_with_two_step_on_the_password_isnt_enough(self):
        self.on()
        self.client.force_login(self.user)
        for name in ("two_factor_email", "two_factor_new_email"):
            self.assertIn(reverse("two_factor_confirm"), self.client.get(reverse(name))["Location"])
        url = reverse("two_factor_confirm")
        self.assertNotContains(self.client.get(url), 'name="password"')
        self.client.post(url, {"password": PW})
        self.assertNotIn(twofactor.FRESH, self.client.session)
        self.client.post(url, {"code": app_code(self.secret)})
        self.assertIn(twofactor.FRESH, self.client.session)

    def test_a_trusted_device_is_still_asked_before_a_change(self):
        self.on()
        self.password()
        self.verify(app_code(self.secret), trust="on")
        trust = self.client.cookies[twofactor.TRUST_COOKIE].value
        self.client.logout()
        self.client.cookies[twofactor.TRUST_COOKIE] = trust
        self.assertRedirects(self.password(), reverse("home"), fetch_redirect_response=False)
        self.assertEqual(SignIn.objects.order_by("-pk").first().how, "trusted")
        self.assertIn(reverse("two_factor_confirm"), self.client.get(reverse("two_factor_email"))["Location"])

    def test_guessing_there_is_paused(self):
        self.on()
        self.client.force_login(self.user)
        for name in ("two_factor_recovery", "two_factor_disable", "two_factor_confirm"):
            cache.clear()
            url = reverse(name)
            for _i in range(5):
                self.client.post(url, {"code": "abc", "password": PW})
            r = self.client.post(url, {"code": app_code(self.secret, 1), "password": PW}, follow=True)
            self.assertContains(r, "Too many wrong tries")
        self.assertEqual(TwoFactor.objects.get().recovery_left, 10)

    def test_next_never_leaves_the_site(self):
        self.client.force_login(self.user)
        r = self.client.post(reverse("two_factor_confirm") + "?next=https://evil.example/", {"password": PW})
        self.assertRedirects(r, reverse(ACCOUNT), fetch_redirect_response=False)


class NewEmailTests(Base):
    def change(self, new="new@example.com"):
        return self.client.post(reverse(ACCOUNT), {"action": "email", "email-email": new, "email-password": PW})

    def test_the_old_inbox_hears_of_it(self):
        self.client.force_login(self.user)
        self.change()
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "new@example.com")
        self.assertEqual(mail.outbox[-1].to, ["rahim@example.com"])
        self.assertIn("•••@example.com", mail.outbox[-1].body)

    def test_with_two_step_on_the_new_address_is_confirmed_first(self):
        self.on("email")
        self.password()
        self.verify(mailed_code())
        self.assertRedirects(self.change(), reverse("two_factor_new_email"), fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "rahim@example.com")
        self.client.post(reverse("two_factor_new_email"), {"action": "send"})
        self.assertEqual(mail.outbox[-1].to, ["new@example.com"])
        self.client.post(reverse("two_factor_new_email"), {"code": mailed_code()})
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "new@example.com")
        self.assertEqual(mail.outbox[-1].to, ["rahim@example.com"])

    def test_a_code_sent_to_the_old_address_doesnt_confirm_the_new(self):
        self.on("email")
        self.password()
        self.verify(mailed_code())
        self.change()
        self.client.post(reverse("two_factor_send"))                # to the address on the account
        self.client.post(reverse("two_factor_new_email"), {"code": mailed_code()})
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "rahim@example.com")


class KeyAndCodesTests(Base):
    def test_the_key_isnt_readable_in_the_database(self):
        self.password()
        self.client.get(reverse("two_factor_setup"))
        secret = self.client.session["2fa_setup_secret"]
        self.client.post(reverse("two_factor_setup"), {"code": app_code(secret)})
        tf = TwoFactor.objects.get()
        self.assertNotIn(secret, tf.secret)
        self.assertEqual(twofactor.secret_of(tf), secret)

    def test_a_key_from_before_is_encrypted_on_its_next_use(self):
        tf = self.on()
        TwoFactor.objects.update(secret=self.secret)
        tf.refresh_from_db()
        self.assertEqual(twofactor.check_code(tf, app_code(self.secret)), "app")
        tf.refresh_from_db()
        self.assertNotEqual(tf.secret, self.secret)
        self.assertEqual(twofactor.secret_of(tf), self.secret)

    def test_on_a_moved_server_the_recovery_code_opens_it(self):
        self.on()
        TwoFactor.objects.update(secret="gAAAAABnot-readable-here")
        self.password()
        page = self.client.get(reverse("two_factor_verify"))
        self.assertContains(page, "it was moved")
        self.assertContains(page, "Use a recovery code")
        self.assertEqual(self.verify(self.codes[0]).status_code, 302)
        self.assertContains(self.client.get(reverse(ACCOUNT)), "Set up your authenticator app again")

    def test_the_same_code_twice_at_once_counts_once(self):
        tf = self.on()
        again = TwoFactor.objects.get()
        code = app_code(self.secret)
        self.assertEqual(twofactor.check_code(tf, code), "app")
        self.assertIsNone(twofactor.check_code(again, code))         # still holds the old last_step
        a, b = TwoFactor.objects.get(), TwoFactor.objects.get()
        self.assertEqual(twofactor.check_code(a, self.codes[0]), "recovery")
        self.assertIsNone(twofactor.check_code(b, self.codes[0]))

    def test_digits_from_a_bangla_keyboard(self):
        self.on()
        self.password()
        bangla = app_code(self.secret).translate(str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯"))
        self.assertEqual(self.verify(bangla[:3] + " " + bangla[3:]).status_code, 302)
        self.assertTrue(self.signed_in())

    def test_a_phone_with_a_wrong_clock_is_told(self):
        self.password()
        self.client.get(reverse("two_factor_setup"))
        secret = self.client.session["2fa_setup_secret"]
        r = self.client.post(reverse("two_factor_setup"), {"code": app_code(secret, -10)})
        self.assertContains(r, "about 5 minutes slow")
        self.assertFalse(TwoFactor.objects.exists())

    def test_the_qr_holds_the_key(self):
        import segno

        uri = totp.provisioning_uri("ABCDEFGHIJKLMNOP", "a@b.c")
        self.assertEqual(totp.qr_svg(uri), segno.make(uri, error="m", micro=False).svg_inline(scale=5, border=3, omitsize=True, dark="#111", light="#fff"))


class TrustAndWarningTests(Base):
    def trusted(self):
        self.password()
        self.verify(app_code(self.secret), trust="on")
        return self.client.cookies.get(twofactor.TRUST_COOKIE)

    def test_never_means_never(self):
        SecuritySettings.objects.update_or_create(pk=1, defaults={"trust_days": 0})
        self.on()
        self.password()
        self.assertNotContains(self.client.get(reverse("two_factor_verify")), 'name="trust"')
        self.assertIsNone(self.trusted())

    def test_a_new_password_asks_every_other_device_again(self):
        self.on()
        old = self.trusted().value
        new = "N3w-pass-456!"
        r = self.client.post(reverse(ACCOUNT), {"action": "password", "pw-old_password": PW, "pw-new_password1": new, "pw-new_password2": new})
        here = r.cookies[twofactor.TRUST_COOKIE].value
        for value, goes_to in ((old, "two_factor_verify"), (here, "home")):
            self.client.logout()
            self.client.cookies[twofactor.TRUST_COOKIE] = value
            r = self.client.post(reverse("login"), {"username": "rahim", "password": new})
            self.assertRedirects(r, reverse(goes_to), fetch_redirect_response=False)

    def test_right_password_and_wrong_codes_warn_the_owner(self):
        self.on()
        self.password()
        for _i in range(5):
            self.verify("999999" if app_code(self.secret) != "999999" else "888888")
        self.assertIn("typed your password but not the code", mail.outbox[-1].subject)
        self.assertIn("They did not get in", mail.outbox[-1].body)


class WaysBackTests(Base):
    def test_the_command_on_the_server(self):
        self.on()
        out = StringIO()
        call_command("two_step_off", "RAHIM@example.com", stdout=out)
        self.assertIn("off for rahim", out.getvalue())
        self.assertFalse(TwoFactor.objects.exists())
        with self.assertRaises(CommandError):
            call_command("two_step_off", "nobody")

    def test_required_but_the_key_is_gone_it_can_be_set_up_again(self):
        SecuritySettings.objects.update_or_create(pk=1, defaults={"two_factor": TwoFactorPolicy.EVERYONE})
        self.on()
        TwoFactor.objects.update(secret="gAAAAABnot-readable-here")
        self.client.force_login(self.user)
        self.client.post(reverse("two_factor_disable"), {"password": PW, "code": self.codes[0]})
        self.assertFalse(TwoFactor.objects.exists())


class PagesTests(Base):
    def test_home_suggests_it_until_it_is_on(self):
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse("home")), "Lock your account with your phone")
        self.client.post(reverse("two_factor_later"))
        self.assertNotContains(self.client.get(reverse("home")), "Lock your account with your phone")
        self.user.profile.refresh_from_db()
        self.user.profile.two_step_later = timezone.localdate() - timedelta(days=1)
        self.user.profile.save()
        self.assertContains(self.client.get(reverse("home")), "Lock your account with your phone")
        self.on()
        self.assertNotContains(self.client.get(reverse("home")), "Lock your account with your phone")

    def test_the_account_page_in_every_state(self):
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse(ACCOUNT)), "1 of 3 done")
        tf = self.on()
        QuickLock.objects.create(user=self.user, pin=keep_pin("7391"))
        page = self.client.get(reverse(ACCOUNT))
        self.assertContains(page, "Your account is well protected")
        self.assertContains(page, "Code by email, as a backup")
        tf.recovery_codes = tf.recovery_codes[:2]
        tf.method = "email"
        tf.save()
        page = self.client.get(reverse(ACCOUNT))
        self.assertContains(page, "Move to an authenticator app")
        self.assertContains(page, "Only a few left")

    def test_the_key_and_codes_are_never_kept_by_the_browser(self):
        self.password()
        r = self.client.get(reverse("two_factor_setup"))
        self.assertIn("no-store", r["Cache-Control"])
        self.assertNotRegex(r.content.decode(), r'name="code"[^>]*autofocus')     # opens at step 1, not down at the box
        r = self.client.post(reverse("two_factor_setup"), {"code": app_code(self.client.session["2fa_setup_secret"])})
        self.assertIn("no-store", r["Cache-Control"])

    def test_masking(self):
        self.assertEqual([twofactor.masked_email(e) for e in ("sourav@x.com", "ab@x.com", "")], ["so•••@x.com", "a•••@x.com", ""])
