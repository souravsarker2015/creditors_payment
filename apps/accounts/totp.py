"""Time-based one-time passwords (RFC 6238), as used by Google Authenticator,
Microsoft Authenticator, Authy, 1Password, Bitwarden…: 6 digits that change
every 30 seconds, from a secret shared once through a QR code."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
import unicodedata
from urllib.parse import quote, urlencode

STEP = 30       # seconds a code lasts
DIGITS = 6
WINDOW = 1      # also accept the code just before and just after (phone clocks drift)


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def only_digits(text):
    """"১২৩ 456" → "123456": spaces dropped, and digits from a Bangla keyboard read as they are meant."""
    out = (unicodedata.decimal(ch, None) for ch in str(text or ""))
    return "".join(str(d) for d in out if d is not None)


def _key(secret):
    secret = secret.replace(" ", "").upper()
    return base64.b32decode(secret + "=" * (-len(secret) % 8))


def code_at(secret, step):
    digest = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** DIGITS).zfill(DIGITS)


def current_step(now=None):
    return int((now if now is not None else time.time()) // STEP)


def verify(secret, code, last_step=0, now=None):
    """The time step the code belongs to, or None. A step at or before
    `last_step` (already used) is refused, so a code can't be used twice."""
    code = only_digits(code)
    if len(code) != DIGITS:
        return None
    step = current_step(now)
    for candidate in range(step - WINDOW, step + WINDOW + 1):
        if candidate > last_step and hmac.compare_digest(code_at(secret, candidate), code):
            return candidate
    return None


def drift_minutes(secret, code, now=None, steps=40):
    """Only while setting the app up (the key is still the person's own secret): whole minutes the phone's clock is ahead
    (+) or behind (−) when the code belongs to another time within 20 minutes; None when it's simply not a right code."""
    code = only_digits(code)
    if len(code) != DIGITS:
        return None
    step = current_step(now)
    for off in sorted(range(-steps, steps + 1), key=abs):
        if abs(off) > WINDOW and hmac.compare_digest(code_at(secret, step + off), code):
            return round(off * STEP / 60) or (1 if off > 0 else -1)
    return None


def qr_svg(text):
    """The QR code as an SVG in the page itself: drawn here, so the key goes to nobody else and it works without a CDN."""
    import segno

    return segno.make(text, error="m", micro=False).svg_inline(scale=5, border=3, omitsize=True, dark="#111", light="#fff")


def provisioning_uri(secret, account, issuer="FinTrack"):
    """otpauth:// link the authenticator app reads from the QR code."""
    label = quote(issuer) + ":" + quote(account)
    return f"otpauth://totp/{label}?" + urlencode({"secret": secret, "issuer": issuer, "digits": DIGITS, "period": STEP})


# ── Recovery codes: for when the phone is lost ────────────────────────────
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"   # no 0/o, 1/l/i


def new_recovery_codes(n=10):
    return ["".join(secrets.choice(ALPHABET) for _ in range(5)) + "-" + "".join(secrets.choice(ALPHABET) for _ in range(5)) for _ in range(n)]


def hash_code(code):
    clean = "".join(ch for ch in str(code).lower() if ch.isalnum())
    return hashlib.sha256(("fintrack-recovery:" + clean).encode()).hexdigest()
