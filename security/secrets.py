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
    from cryptography.fernet import Fernet, InvalidToken
    _CRYPTO_AVAILABLE = True
except ImportError:  # pragma: no cover
    _CRYPTO_AVAILABLE = False


_KEY_FILE = Path(__file__).resolve().parent.parent / ".secret_key"


def _load_or_create_key() -> bytes:
    env_key = os.getenv("SECRET_KEY")
    if env_key:
        # Derive a valid 32-byte urlsafe-base64 Fernet key from any provided secret.
        padded = (env_key.encode("utf-8") * 2)[:32]
        return base64.urlsafe_b64encode(padded)

    if _KEY_FILE.exists():
        return _KEY_FILE.read_bytes()

    key = Fernet.generate_key()
    try:
        _KEY_FILE.write_bytes(key)
        os.chmod(_KEY_FILE, 0o600)
    except OSError:  # pragma: no cover
        logger.warning("Could not persist local encryption key file; using in-memory key only.")
    return key


_fernet: "Fernet | None" = None


def _get_fernet():
    global _fernet
    if not _CRYPTO_AVAILABLE:
        return None
    if _fernet is None:
        _fernet = Fernet(_load_or_create_key())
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
