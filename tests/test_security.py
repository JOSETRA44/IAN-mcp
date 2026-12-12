import os

import pytest

from ian.domain.errors import VaultUnreadable
from ian.domain.models import Credentials
from ian.infrastructure.security.redact import redact
from ian.infrastructure.security.vault import EncryptedFileVault

SECRET = "g.a000-SUPERSECRETVALUE_123"


def test_vault_roundtrip_and_no_secret_on_disk(vault):
    vault.save(Credentials("gemini", "me@example.com",
                           cookies=[{"name": "__Secure-1PSID", "value": SECRET}]))
    loaded = vault.load("gemini", "me@example.com")
    assert loaded and loaded.cookies[0]["value"] == SECRET
    for f in vault.dir.iterdir():
        assert SECRET not in f.name
        assert SECRET.encode() not in f.read_bytes()
        assert b"me@example.com" not in f.read_bytes() or f.name == "index.json"


def test_vault_entry_cannot_be_moved_to_another_account(vault):
    vault.save(Credentials("gemini", "a", cookies=[{"name": "x", "value": SECRET}]))
    src = vault._file("gemini", "a")
    dst = vault._file("gemini", "b")
    dst.write_bytes(src.read_bytes())
    with pytest.raises(VaultUnreadable):
        vault.load("gemini", "b")


def test_vault_wrong_key_fails(vault, tmp_path):
    vault.save(Credentials("gemini", "a"))
    other = EncryptedFileVault(vault.dir, key=os.urandom(32))
    with pytest.raises(VaultUnreadable):
        other.load("gemini", "a")


async def test_lock_is_exclusive(vault):
    async with vault.lock("gemini", "a"):
        with pytest.raises(TimeoutError):
            async with vault.lock("gemini", "a", timeout=0.3):
                pass
    async with vault.lock("gemini", "a", timeout=0.3):  # released
        pass


@pytest.mark.parametrize("text", [
    f"Cookie: __Secure-1PSID={SECRET}; SAPISID={SECRET}",
    f'{{"SNlM0e":"{SECRET}"}}',
    f"Authorization: Bearer {SECRET}",
    f"f.req=1&at={SECRET}&x=1",
    "key sk-ant-sid01-" + SECRET,
])
def test_redact(text):
    out = redact(text)
    assert SECRET not in out and "[REDACTED]" in out
