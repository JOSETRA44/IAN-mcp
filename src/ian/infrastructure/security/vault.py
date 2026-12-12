"""Encrypted credential vault.

Layout: one file per provider-account, AES-256-GCM encrypted. The 32-byte key lives in
the OS keyring (Windows Credential Manager / macOS Keychain / Secret Service). The blob
itself cannot go in the keyring: Windows caps a generic credential at ~2.5 KB and a
Google cookie jar is ~20 KB.

Fallback when no keyring backend exists (headless Linux, CI): a key file with 0600
permissions next to the vault, and a one-time warning. Set IAN_VAULT_KEY (base64) to
inject the key explicitly.

Which key opens the vault is decided by *trying* the reachable ones (IAN_VAULT_KEY, else
keyring then key file) against an existing entry, and a new key is created only for an
empty vault. Before, a key file made while no keyring existed was ignored as soon as a
keyring appeared (a desktop session, a later install), a fresh key was minted there, and
every stored session became undecryptable; the reverse happened to a process without
keyring access. A vault no reachable key opens raises the typed VaultUnreadable.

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

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ian.domain.errors import VaultUnreadable
from ian.domain.models import Credentials
from ian.infrastructure import paths

log = logging.getLogger(__name__)

_SERVICE = "ian-mcp"
_KEY_NAME = "vault-key-v1"


# A held lock is refreshed (mtime) every _HEARTBEAT_S; one not refreshed for _STALE_AFTER_S
# belongs to a process that died without cleaning up. A turn may legitimately hold the lock
# far longer (ChatGPT deep research: up to 45 min), so age alone must never mean "stale".
_HEARTBEAT_S = 30.0
_STALE_AFTER_S = 360.0


def _decode_key(value: str) -> bytes | None:
    """base64 AES key (128/192/256-bit) → bytes; None if it is not one."""
    try:
        key = base64.b64decode(value.strip(), validate=True)
    except ValueError:  # binascii.Error
        return None
    return key if len(key) in (16, 24, 32) else None


def _candidate_keys(vault: Path) -> list[tuple[str, bytes]]:
    """Keys this process can reach, in preference order, as (source, key)."""
    env = os.environ.get("IAN_VAULT_KEY")
    if env:  # explicit: the only candidate, so a wrong value is reported, not bypassed
        key = _decode_key(env)
        if key is None:
            raise VaultUnreadable("IAN_VAULT_KEY is not a valid key.",
                                  hint="Set it to the base64 of a 32-byte key, e.g. the "
                                       "output of `python -c \"import os,base64;print(base64."
                                       "b64encode(os.urandom(32)).decode())\"` (for a NEW "
                                       "vault), or unset it to use the OS keyring.")
        return [("IAN_VAULT_KEY", key)]
    found: list[tuple[str, bytes]] = []
    try:
        import keyring

        stored = keyring.get_password(_SERVICE, _KEY_NAME)
        if stored and (key := _decode_key(stored)):
            found.append(("keyring", key))
    except Exception:  # no usable keyring backend in this session
        pass
    keyfile = vault / ".key"
    if keyfile.exists() and (key := _decode_key(keyfile.read_text())):
        found.append(("keyfile", key))
    return found


def _create_key(vault: Path) -> bytes:
    """A new key for an EMPTY vault: in the OS keyring, else a 0600 key file."""
    key = AESGCM.generate_key(bit_length=256)
    try:
        import keyring

        keyring.set_password(_SERVICE, _KEY_NAME, base64.b64encode(key).decode())
        return key
    except Exception as exc:  # no usable keyring backend
        log.warning("No OS keyring available (%s); using a 0600 key file instead.",
                    type(exc).__name__)
    fd = os.open(vault / ".key", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(base64.b64encode(key).decode())
    return key


def _unreadable_hint(vault: Path) -> str:
    return ("IAN cannot reach the key that encrypted your sessions here (OS keyring locked "
            "or unavailable in this session, or a different IAN_VAULT_KEY). Run IAN where "
            "the keyring is unlocked or set the original IAN_VAULT_KEY; to start over, "
            f"delete {vault} and run `ian login <provider>` again.")


class EncryptedFileVault:
    def __init__(self, directory: Path | None = None, key: bytes | None = None):
        self.dir = directory or paths.vault_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        # Resolved on first use: listing accounts (`ian doctor`, ian_providers) needs no key.
        self._aead_cache: AESGCM | None = AESGCM(key) if key else None

    @property
    def _aead(self) -> AESGCM:
        if self._aead_cache is None:
            self._aead_cache = AESGCM(self._resolve_key())
        return self._aead_cache

    def _resolve_key(self) -> bytes:
        candidates = _candidate_keys(self.dir)
        probe = self._probe_entry()
        if probe is None:  # empty vault: nothing can be orphaned
            return candidates[0][1] if candidates else _create_key(self.dir)
        provider, account, raw = probe
        for _source, key in candidates:
            try:
                AESGCM(key).decrypt(raw[:12], raw[12:], self._aad(provider, account))
                return key
            except (InvalidTag, ValueError):
                continue
        raise VaultUnreadable("Stored sessions cannot be decrypted with any key available "
                              "to this process.", hint=_unreadable_hint(self.dir))

    def _probe_entry(self) -> tuple[str, str, bytes] | None:
        for provider, account in self._index():
            f = self._file(provider, account)
            if f.exists():
                return provider, account, f.read_bytes()
        return None

    # ---- CredentialVault port ------------------------------------------------------

    def load(self, provider: str, account: str) -> Credentials | None:
        f = self._file(provider, account)
        if not f.exists():
            return None
        raw = f.read_bytes()
        try:
            plain = self._aead.decrypt(raw[:12], raw[12:], self._aad(provider, account))
        except InvalidTag as exc:  # other key, damaged file, or a blob moved between slots
            raise VaultUnreadable(f"The stored {provider} session cannot be decrypted.",
                                  hint=_unreadable_hint(self.dir), provider=provider) from exc
        return Credentials(**json.loads(plain))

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
                    if time.time() - lockfile.stat().st_mtime > _STALE_AFTER_S:
                        lockfile.unlink()
                        continue
                if time.monotonic() > deadline:
                    raise TimeoutError(
                        f"{provider}/{account} is busy in another IAN process") from None
                await asyncio.sleep(0.25)
        beat = asyncio.create_task(self._heartbeat(lockfile))
        try:
            yield
        finally:
            beat.cancel()  # not awaited: awaiting here could swallow the caller's own cancel
            lockfile.unlink(missing_ok=True)

    @staticmethod
    async def _heartbeat(lockfile: Path) -> None:
        """Keep a held lock visibly alive, so waiters never mistake a long turn for a
        crashed process and take the account while it is in use."""
        while True:
            await asyncio.sleep(_HEARTBEAT_S)
            with contextlib.suppress(OSError):
                os.utime(lockfile)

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
