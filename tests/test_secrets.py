"""Tests for encryption of stored monitoring credentials (security/secrets.py)."""

import base64

import pytest
from cryptography.fernet import Fernet

from security import secrets


@pytest.fixture
def use_secret(monkeypatch):
    def _use(value: str) -> None:
        monkeypatch.setenv("SECRET_KEY", value)
        monkeypatch.setattr(secrets, "_fernet", None)

    yield _use
    monkeypatch.setattr(secrets, "_fernet", None)


def _old_scheme_fernet(secret: str) -> Fernet:
    return Fernet(base64.urlsafe_b64encode((secret.encode() * 2)[:32]))


def test_round_trip(use_secret):
    use_secret("a-reasonably-long-deployment-secret")
    token = secrets.encrypt_value("Bearer abc123")
    assert token != "Bearer abc123"
    assert secrets.decrypt_value(token) == "Bearer abc123"


def test_short_secret_key_works(use_secret):
    use_secret("abc")  # the old derivation produced an invalid Fernet key here
    assert secrets.decrypt_value(secrets.encrypt_value("x")) == "x"


def test_secrets_sharing_a_32_byte_prefix_give_different_keys(use_secret):
    prefix = "p" * 32
    use_secret(prefix + "-production")
    token = secrets.encrypt_value("credential")
    use_secret(prefix + "-staging")
    assert secrets.decrypt_value(token) is None


def test_credentials_stored_by_earlier_versions_still_decrypt(use_secret):
    secret = "a-reasonably-long-deployment-secret"
    legacy_token = _old_scheme_fernet(secret).encrypt(b"Bearer legacy").decode()
    use_secret(secret)
    assert secrets.decrypt_value(legacy_token) == "Bearer legacy"


def test_new_values_are_not_encrypted_with_the_old_key(use_secret):
    secret = "a-reasonably-long-deployment-secret"
    use_secret(secret)
    token = secrets.encrypt_value("credential")
    with pytest.raises(Exception):
        _old_scheme_fernet(secret).decrypt(token.encode())
