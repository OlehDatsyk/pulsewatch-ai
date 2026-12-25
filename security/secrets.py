"""
PulseWatch AI - Monitoring Credential Storage
================================================
Optional support for authenticated monitoring endpoints (e.g. an
Authorization header required to reach a health endpoint). Values are
encrypted at rest using Fernet (symmetric AES-based encryption) with a
key derived from the app's SECRET_KEY environment variable (or a
locally generated key file as a fallback for local dev).

Raw header values are NEVER returned by the API after being saved -
only a boolean `has_auth_header` flag is exposed. This is a lightweight
protection appropriate for a portfolio/demo project; see SECURITY.md
for the documented limitations of this approach versus a dedicated
secrets manager.
"""
from __future__ import annotations

import base64
import logging
import os
from pathlib import Path

logger = logging.getLogger("pulsewatch.security.secrets")

try:
    from cryptography.fernet import Fernet, InvalidToken, MultiFernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    _CRYPTO_AVAILABLE = True
except ImportError:  # pragma: no cover
    _CRYPTO_AVAILABLE = False


_KEY_FILE = Path(__file__).resolve().parent.parent / ".secret_key"


_HKDF_SALT = b"pulsewatch-ai/monitoring-credentials"


def _derive_key(secret: str) -> bytes:
    """Derive a Fernet key from SECRET_KEY with HKDF-SHA256.

    Every byte of the secret counts, and a secret of any length gives a
    valid 32-byte key.
    """
    raw = HKDF(algorithm=hashes.SHA256(), length=32, salt=_HKDF_SALT, info=b"fernet-key").derive(
        secret.encode("utf-8")
    )
    return base64.urlsafe_b64encode(raw)


def _legacy_key(secret: str) -> bytes | None:
    """The key earlier versions derived: the secret repeated and cut to 32 bytes.

    Kept only so credentials stored by those versions still decrypt. It
    ignored everything after byte 32 and produced an invalid key for
    secrets shorter than 16 bytes, so it is never used to encrypt.
    """
    padded = (secret.encode("utf-8") * 2)[:32]
    if len(padded) < 32:
        return None
    return base64.urlsafe_b64encode(padded)


def _load_or_create_key() -> bytes:
    env_key = os.getenv("SECRET_KEY")
    if env_key:
        return _derive_key(env_key)

    if _KEY_FILE.exists():
        return _KEY_FILE.read_bytes()

    key = Fernet.generate_key()
    try:
        _KEY_FILE.write_bytes(key)
        os.chmod(_KEY_FILE, 0o600)
    except OSError:  # pragma: no cover
        logger.warning("Could not persist local encryption key file; using in-memory key only.")
    return key


_fernet: "MultiFernet | None" = None


def _get_fernet():
    global _fernet
    if not _CRYPTO_AVAILABLE:
        return None
    if _fernet is None:
        keys = [Fernet(_load_or_create_key())]
        env_key = os.getenv("SECRET_KEY")
        legacy = _legacy_key(env_key) if env_key else None
        if legacy is not None:
            keys.append(Fernet(legacy))
        # MultiFernet encrypts with the first key and decrypts with any of them.
        _fernet = MultiFernet(keys)
    return _fernet


def encrypt_value(plaintext: str) -> str:
    f = _get_fernet()
    if f is None:
        # cryptography not installed: document limitation, refuse to store in plaintext.
        raise RuntimeError(
            "The 'cryptography' package is required to store monitoring credentials securely. "
            "Install it (already listed in requirements.txt) or avoid storing auth headers."
        )
    return f.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_value(ciphertext: str) -> str | None:
    f = _get_fernet()
    if f is None:
        return None
    try:
        return f.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        logger.error("Failed to decrypt stored monitoring credential (invalid token/key mismatch).")
        return None
