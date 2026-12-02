"""Stdlib authenticated encryption at rest, password hashing, and SQLite-backed sessions."""

import base64
import hashlib
import hmac
import os
import secrets
import time


ENC_PREFIX = "enc:v1:"
PW_PREFIX = "pbkdf2_sha256$"
PW_ITERATIONS = 200_000


def _derive_keys(secret_material, salt):
    raw = hashlib.pbkdf2_hmac("sha256", secret_material.encode("utf-8"), salt, 100_000, dklen=64)
    return raw[:32], raw[32:]


def _keystream(enc_key, nonce, length):
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(8, "big")).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_secret(plaintext, secret_material):
    """Encrypt a sensitive string using Encrypt-then-MAC (SHA-256 CTR + HMAC-SHA256)."""
    if not plaintext:
        return ""
    if plaintext.startswith(ENC_PREFIX):
        return plaintext
    if not secret_material:
        return plaintext
    salt = os.urandom(16)
    nonce = os.urandom(16)
    enc_key, mac_key = _derive_keys(secret_material, salt)
    data = plaintext.encode("utf-8")
    stream = _keystream(enc_key, nonce, len(data))
    ct = bytes(a ^ b for a, b in zip(data, stream))
    mac = hmac.new(mac_key, salt + nonce + ct, hashlib.sha256).digest()
    token = base64.urlsafe_b64encode(salt + nonce + mac + ct).decode("ascii")
    return ENC_PREFIX + token


def decrypt_secret(stored, secret_material):
    """Decrypt an enc:v1 value, or transparently return legacy plaintext values."""
    if not stored:
        return ""
    if not stored.startswith(ENC_PREFIX):
        return stored
    if not secret_material:
        return ""
    try:
        blob = base64.urlsafe_b64decode(stored[len(ENC_PREFIX):].encode("ascii"))
        if len(blob) < 64:
            return ""
        salt, nonce, mac, ct = blob[:16], blob[16:32], blob[32:64], blob[64:]
        enc_key, mac_key = _derive_keys(secret_material, salt)
        expected = hmac.new(mac_key, salt + nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(mac, expected):
            return ""
        stream = _keystream(enc_key, nonce, len(ct))
        return bytes(a ^ b for a, b in zip(ct, stream)).decode("utf-8")
    except Exception:
        return ""


def hash_password(password):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PW_ITERATIONS, dklen=32)
    return f"{PW_PREFIX}{PW_ITERATIONS}${base64.urlsafe_b64encode(salt).decode('ascii')}${base64.urlsafe_b64encode(dk).decode('ascii')}"


def verify_password(password, stored_hash):
    if not stored_hash or not stored_hash.startswith(PW_PREFIX):
        return False
    try:
        _, iters_s, salt_b64, dk_b64 = stored_hash.split("$", 3)
        iters = int(iters_s)
        salt = base64.urlsafe_b64decode(salt_b64.encode("ascii"))
        expected = base64.urlsafe_b64decode(dk_b64.encode("ascii"))
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters, dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def hash_session_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class SessionStore:
    """SQLite-persisted session store so Railway deploys/restarts never log users out."""

    def __init__(self, desk, session_seconds=8 * 60 * 60):
        self.desk = desk
        self.session_seconds = session_seconds

    def start(self, user_id=0, username="admin", role="admin", name="Admin"):
        token = secrets.token_urlsafe(32)
        digest = hash_session_token(token)
        stamp = int(time.time())
        expires = stamp + self.session_seconds
        with self.desk.db(True) as db:
            db.execute("DELETE FROM sessions WHERE expires<=?", (stamp,))
            db.execute(
                """INSERT INTO sessions(token_hash, user_id, username, role, name, expires, created)
                   VALUES (?,?,?,?,?,?,?)""",
                (digest, int(user_id or 0), username, role, name, expires, stamp),
            )
            # Keep table bounded to 512 most recent sessions.
            db.execute(
                """DELETE FROM sessions WHERE token_hash NOT IN (
                       SELECT token_hash FROM sessions ORDER BY created DESC LIMIT 512
                   )"""
            )
        return token

    def lookup(self, token):
        if not token:
            return None
        digest = hash_session_token(token)
        stamp = int(time.time())
        try:
            with self.desk.db() as db:
                row = db.execute(
                    "SELECT user_id, username, role, name, expires FROM sessions WHERE token_hash=? AND expires>?",
                    (digest, stamp),
                ).fetchone()
            return dict(row) if row else None
        except Exception:
            return None

    def active(self, token):
        return self.lookup(token) is not None

    def end(self, token):
        if not token:
            return
        digest = hash_session_token(token)
        try:
            with self.desk.db(True) as db:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (digest,))
        except Exception:
            pass
