"""Encrypted credential vault.

Layout: one file per provider-account, AES-256-GCM encrypted. The 32-byte key lives in
the OS keyring (Windows Credential Manager / macOS Keychain / Secret Service). The blob
itself cannot go in the keyring: Windows caps a generic credential at ~2.5 KB and a
Google cookie jar is ~20 KB.

Fallback when no keyring backend exists (headless Linux, CI): a key file with 0600
permissions next to the vault, and a one-time warning. Set IAN_VAULT_KEY (base64) to
inject the key explicitly.

File names are a hash of (provider, account) — never a credential value. gemini_webapi
named its cache files after the raw `__Secure-1PSID`, so printing a path leaked a
live session; that class of leak is impossible here.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import os
import secrets
import time
from collections.abc import AsyncIterator
from dataclasses import asdict
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ian.domain.models import Credentials
from ian.infrastructure import paths

log = logging.getLogger(__name__)

_SERVICE = "ian-mcp"
_KEY_NAME = "vault-key-v1"


def _load_or_create_key(vault: Path) -> bytes:
    env = os.environ.get("IAN_VAULT_KEY")
    if env:
        return base64.b64decode(env)
    try:
        import keyring

        stored = keyring.get_password(_SERVICE, _KEY_NAME)
        if stored:
            return base64.b64decode(stored)
        key = AESGCM.generate_key(bit_length=256)
        keyring.set_password(_SERVICE, _KEY_NAME, base64.b64encode(key).decode())
        return key
    except Exception as exc:  # no usable keyring backend
        keyfile = vault / ".key"
        if keyfile.exists():
            return base64.b64decode(keyfile.read_text())
        log.warning("No OS keyring available (%s); using a 0600 key file instead.", exc)
        key = AESGCM.generate_key(bit_length=256)
        fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(base64.b64encode(key).decode())
        return key


class EncryptedFileVault:
    def __init__(self, directory: Path | None = None, key: bytes | None = None):
        self.dir = directory or paths.vault_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        self._aead = AESGCM(key or _load_or_create_key(self.dir))

    # ---- CredentialVault port ------------------------------------------------------

    def load(self, provider: str, account: str) -> Credentials | None:
        f = self._file(provider, account)
        if not f.exists():
            return None
        raw = f.read_bytes()
        data = json.loads(self._aead.decrypt(raw[:12], raw[12:], self._aad(provider, account)))
        return Credentials(**data)

    def save(self, creds: Credentials) -> None:
        creds.updated_at = time.time()
        nonce = secrets.token_bytes(12)
        blob = nonce + self._aead.encrypt(
            nonce, json.dumps(asdict(creds)).encode(), self._aad(creds.provider, creds.account))
        target = self._file(creds.provider, creds.account)
        tmp = target.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(blob)
        os.replace(tmp, target)  # atomic: a reader never sees a half-written vault entry
        self._index_add(creds.provider, creds.account)

    def delete(self, provider: str, account: str) -> None:
        self._file(provider, account).unlink(missing_ok=True)
        self._index_remove(provider, account)

    def accounts(self, provider: str | None = None) -> list[tuple[str, str]]:
        return [(p, a) for p, a in self._index() if provider in (None, p)]

    @contextlib.asynccontextmanager
    async def lock(self, provider: str, account: str, timeout: float = 120.0
                   ) -> AsyncIterator[None]:
        """Cross-process exclusive lock for one account.

        Several agents each run their own `ian mcp` process. Rotating a Google cookie
        invalidates the previous value, so two processes refreshing the same account
        concurrently would log each other out. Held for the whole turn.
        """
        lockfile = self._file(provider, account).with_suffix(".lock")
        deadline = time.monotonic() + timeout
        while True:
            try:
                fd = os.open(lockfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                break
            except FileExistsError:
                with contextlib.suppress(OSError):  # stale lock from a crashed process
                    if time.time() - lockfile.stat().st_mtime > timeout * 3:
                        lockfile.unlink()
                        continue
                if time.monotonic() > deadline:
                    raise TimeoutError(
                        f"{provider}/{account} is busy in another IAN process") from None
                await asyncio.sleep(0.25)
        try:
            yield
        finally:
            lockfile.unlink(missing_ok=True)

    # ---- internals -----------------------------------------------------------------

    @staticmethod
    def _aad(provider: str, account: str) -> bytes:
        # Binds ciphertext to its slot: a blob copied onto another account fails to decrypt.
        return f"{provider}\0{account}".encode()

    def _file(self, provider: str, account: str) -> Path:
        digest = hashlib.sha256(f"{provider}\0{account}".encode()).hexdigest()[:24]
        return self.dir / f"{digest}.bin"

    def _index_path(self) -> Path:
        return self.dir / "index.json"

    def _index(self) -> list[tuple[str, str]]:
        p = self._index_path()
        return [tuple(x) for x in json.loads(p.read_text())] if p.exists() else []  # type: ignore[misc]

    def _index_add(self, provider: str, account: str) -> None:
        idx = self._index()
        if (provider, account) not in idx:
            idx.append((provider, account))
            self._index_path().write_text(json.dumps(idx))

    def _index_remove(self, provider: str, account: str) -> None:
        idx = [x for x in self._index() if x != (provider, account)]
        self._index_path().write_text(json.dumps(idx))
