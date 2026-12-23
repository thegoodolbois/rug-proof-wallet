"""The wallet's private key, encrypted on disk with your passphrase (scrypt + XSalsa20-Poly1305).

The key is only ever decrypted in memory while the app runs. It is never printed, logged or sent anywhere -
signing happens on your machine and only the signed transaction leaves it.
File: data/wallet.key (safe to back up; useless without the passphrase).
"""
import base64, hashlib, json, os

from . import config

KEY_F = config.path("wallet.key")
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58decode(s):
    n = 0
    for ch in s:
        n = n * 58 + B58.index(ch)
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return b"\0" * (len(s) - len(s.lstrip("1"))) + b


def _box(passphrase, salt):
    import nacl.secret
    k = hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return nacl.secret.SecretBox(k)


def parse_secret(text):
    """A Solana private key as exported by wallets: base58 text, or a JSON array of 64 numbers. -> 32-byte seed."""
    t = (text or "").strip()
    if not t:
        raise ValueError("no key given")
    b = bytes(json.loads(t)) if t.startswith("[") else b58decode(t)
    if len(b) not in (32, 64):
        raise ValueError("that doesn't look like a Solana private key (%d bytes)" % len(b))
    return b[:32]


def exists():
    return os.path.exists(KEY_F)


def save(secret_text, passphrase):
    import nacl.utils
    seed = parse_secret(secret_text)
    salt = nacl.utils.random(16)
    blob = _box(passphrase, salt).encrypt(seed)
    with open(KEY_F + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"v": 1, "salt": base64.b64encode(salt).decode(), "box": base64.b64encode(bytes(blob)).decode()}, f)
    os.replace(KEY_F + ".tmp", KEY_F)


def unlock(passphrase):
    """-> nacl SigningKey. Raises on a wrong passphrase."""
    import nacl.signing
    d = json.load(open(KEY_F, encoding="utf-8"))
    seed = _box(passphrase, base64.b64decode(d["salt"])).decrypt(base64.b64decode(d["box"]))
    return nacl.signing.SigningKey(seed)
