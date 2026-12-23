"""Emailed backups locked with a password (ServerSettings.backup_lock — the admin's, on Email & background jobs).

An emailed backup holds everyone's records. With a password set, the .zip is sealed before it's attached, so someone
who reads the email (or the inbox) can't open it. No password: the backup goes as a plain .zip, as before.

The file (name ending ".locked"):
    MAGIC (8 bytes) · scrypt salt (16) · then pieces, each: length (4, big-endian) · nonce (12) · AES-256-GCM sealed bytes
Each piece's associated data is its number and whether it's the last, so pieces can't be dropped, swapped or cut off.
The key comes from the password with scrypt (n=2^15, r=8, p=1: about 32 MB of memory, a fraction of a second).

To open one: Backup & restore → "Restore from a file" asks for the password, or on any computer with the app:
    python manage.py unlock_backup weekly-backup-….zip.locked
"""
import os
import struct

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"FTLOCK1\n"
SUFFIX = ".locked"
PIECE = 1024 * 1024
SALT_SIZE = 16
MIN_PASSWORD = 8


class WrongPassword(Exception):
    """The password doesn't open it — or the file was changed or cut short."""


def _key(password, salt):
    return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(password.encode("utf-8"))


def _aad(index, last):
    return struct.pack(">QB", index, 1 if last else 0)


def is_locked(head):
    """Whether these first bytes are a locked backup's."""
    return bytes(head[:len(MAGIC)]) == MAGIC


def is_locked_file(path):
    with open(path, "rb") as f:
        return is_locked(f.read(len(MAGIC)))


def lock_file(src, dst, password):
    """Seal the file at src into dst."""
    salt = os.urandom(SALT_SIZE)
    aes = AESGCM(_key(password, salt))
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        fout.write(MAGIC + salt)
        index = 0
        piece = fin.read(PIECE)
        while True:
            following = fin.read(PIECE)
            last = not following
            nonce = os.urandom(12)
            sealed = aes.encrypt(nonce, piece, _aad(index, last))
            fout.write(struct.pack(">I", len(sealed)) + nonce + sealed)
            if last:
                break
            piece, index = following, index + 1


def unlock_file(src, dst, password):
    """Open the sealed file at src into dst. Raises WrongPassword (dst is removed), or ValueError: not a locked file."""
    try:
        with open(src, "rb") as fin, open(dst, "wb") as fout:
            if not is_locked(fin.read(len(MAGIC))):
                raise ValueError("not a locked backup")
            salt = fin.read(SALT_SIZE)
            aes = AESGCM(_key(password, salt))
            index, finished = 0, False
            while True:
                head = fin.read(4)
                if not head:
                    break
                if finished or len(head) < 4:
                    raise WrongPassword
                size = struct.unpack(">I", head)[0]
                nonce, sealed = fin.read(12), fin.read(size)
                if len(nonce) < 12 or len(sealed) < size:
                    raise WrongPassword
                at = fin.tell()
                last = not fin.read(1)
                fin.seek(at)
                try:
                    fout.write(aes.decrypt(nonce, sealed, _aad(index, last)))
                except InvalidTag:
                    raise WrongPassword from None
                finished, index = last, index + 1
            if not finished:
                raise WrongPassword
    except Exception:
        try:
            os.unlink(dst)
        except OSError:
            pass
        raise


def password(s=None):
    """The admin's backup password, or "" (none set, or it can't be read on this server)."""
    from apps.accounts.models import ServerSettings

    from . import mailer

    s = s if s is not None else ServerSettings.current()
    if not s.backup_lock:
        return ""
    return mailer.unlock(s.backup_lock) or ""


def unreadable(s):
    """A password is saved but this server can't read it (its SECRET_KEY changed): emailed backups would go plain."""
    from . import mailer

    return bool(s.backup_lock) and mailer.unlock(s.backup_lock) is None
