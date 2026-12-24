"""Regression tests for failures found by running IAN, not by reading it (2026-12-12 audit).

Each test names the failure it pins down. Secrets here are fake placeholders.
"""

import asyncio
import json
import os
import random
import sys
import time

import pytest
from typer.testing import CliRunner

from ian.domain.errors import IanError, VaultUnreadable
from ian.domain.models import Credentials
from ian.infrastructure.security import vault as vault_mod
from ian.infrastructure.security.redact import redact
from ian.infrastructure.security.vault import EncryptedFileVault
from ian.interfaces import cli

FAKE = "FAKE-SECRET-0123456789abcdef"
JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1c2VyLWZha2UifQ.c2lnbmF0dXJlLWZha2UtMTIz"


# ---- vault key: never fork the key under existing sessions ------------------------------

class _NoKeyring:
    def get_password(self, *_):
        raise RuntimeError("no backend")

    def set_password(self, *_):
        raise RuntimeError("no backend")


class _MemKeyring:
    def __init__(self):
        self.store = {}

    def get_password(self, service, name):
        return self.store.get((service, name))

    def set_password(self, service, name, value):
        self.store[(service, name)] = value


@pytest.fixture
def no_env_key(monkeypatch):
    monkeypatch.delenv("IAN_VAULT_KEY", raising=False)


def _save(d):
    EncryptedFileVault(d).save(Credentials("gemini", "a", cookies=[{"name": "x",
                                                                     "value": FAKE}]))


def test_keyfile_vault_survives_a_keyring_appearing(tmp_path, monkeypatch, no_env_key):
    """Before: created with a 0600 key file (no keyring), then a keyring became available
    (desktop session, later install) → a NEW key was minted there and every stored session
    failed with a raw InvalidTag."""
    monkeypatch.setitem(sys.modules, "keyring", _NoKeyring())
    _save(tmp_path)
    assert (tmp_path / ".key").exists()
    keyring = _MemKeyring()
    monkeypatch.setitem(sys.modules, "keyring", keyring)
    loaded = EncryptedFileVault(tmp_path).load("gemini", "a")
    assert loaded and loaded.cookies[0]["value"] == FAKE
    assert keyring.store == {}  # no competing key was created


def test_keyring_vault_without_keyring_is_a_typed_error_not_a_new_key(
        tmp_path, monkeypatch, no_env_key):
    """Before: a process without keyring access (e.g. no D-Bus session) minted a key file
    over keyring-encrypted sessions: InvalidTag there, and its later saves were unreadable
    to every other process."""
    monkeypatch.setitem(sys.modules, "keyring", _MemKeyring())
    _save(tmp_path)
    monkeypatch.setitem(sys.modules, "keyring", _NoKeyring())
    with pytest.raises(VaultUnreadable) as exc:
        EncryptedFileVault(tmp_path).load("gemini", "a")
    assert not (tmp_path / ".key").exists()
    assert exc.value.code == "vault_unreadable" and "ian login" in exc.value.hint


def test_wrong_explicit_key_is_reported_typed(tmp_path, monkeypatch):
    _save(tmp_path)  # with the IAN_VAULT_KEY set by the autouse fixture
    monkeypatch.setenv("IAN_VAULT_KEY", "A" * 43 + "=")
    with pytest.raises(VaultUnreadable):
        EncryptedFileVault(tmp_path).load("gemini", "a")


@pytest.mark.parametrize("bad", ["not-base64!!", "c2hvcnQ="])  # not base64 / 5 bytes
def test_malformed_explicit_key_is_a_typed_error(tmp_path, monkeypatch, bad):
    """Before: a raw binascii.Error traceback (a bare tool error over MCP)."""
    monkeypatch.setenv("IAN_VAULT_KEY", bad)
    with pytest.raises(VaultUnreadable, match="IAN_VAULT_KEY"):
        EncryptedFileVault(tmp_path).save(Credentials("gemini", "a"))


def test_listing_accounts_needs_no_key(tmp_path, monkeypatch, no_env_key):
    monkeypatch.setitem(sys.modules, "keyring", _MemKeyring())
    _save(tmp_path)
    monkeypatch.setitem(sys.modules, "keyring", _NoKeyring())
    assert EncryptedFileVault(tmp_path).accounts() == [("gemini", "a")]  # doctor still works


# ---- account lock: a long turn keeps its lock ------------------------------------------

async def test_long_turn_keeps_its_lock(vault, monkeypatch):
    """Before: a lock older than 360 s was treated as stale and taken, but a held lock was
    never refreshed, so a ChatGPT deep-research turn (up to 45 min) lost its account lock
    to any other IAN process after 6 min — two processes on one account (CLAUDE.md rule 2)."""
    monkeypatch.setattr(vault_mod, "_HEARTBEAT_S", 0.05)
    async with vault.lock("chatgpt", "a"):
        lockfile = vault._file("chatgpt", "a").with_suffix(".lock")
        old = time.time() - 3600  # as if this turn had been running for an hour
        os.utime(lockfile, (old, old))
        await asyncio.sleep(0.2)  # the holder's heartbeat refreshes it
        with pytest.raises(TimeoutError):
            async with vault.lock("chatgpt", "a", timeout=0.3):
                pass


async def test_lock_of_a_crashed_process_is_reclaimed(vault):
    lockfile = vault._file("chatgpt", "a").with_suffix(".lock")
    lockfile.write_text("99999")
    old = time.time() - 3600
    os.utime(lockfile, (old, old))
    async with vault.lock("chatgpt", "a", timeout=0.3):
        pass
    assert not lockfile.exists()


# ---- redaction applies to every error payload -------------------------------------------

def test_bare_jwt_and_access_token_are_redacted():
    assert JWT not in redact(f'{{"accessToken":"{JWT}"}}')
    assert JWT not in redact(f"token {JWT} expired")


def test_error_payloads_are_redacted_at_the_source():
    """Before: only ToolError and the web API redacted; job/task records, consult and
    deliberation answers stored and returned `exc.to_dict()` verbatim."""
    d = IanError(f"rejected Cookie: __Secure-1PSID={FAKE}", hint=f"Bearer {FAKE}").to_dict()
    assert FAKE not in json.dumps(d)


async def test_job_records_never_store_secrets(tmp_path):
    from ian.application.jobs import JobRunner
    from ian.domain.models import AskRequest
    from ian.infrastructure.persistence.job_store import SqliteJobStore

    async def boom(_req):
        raise RuntimeError(f"HTTP 401 for Authorization: Bearer {FAKE}")

    runner = JobRunner(SqliteJobStore(tmp_path / "j.db"), boom)
    job = runner.start(AskRequest("fake", "x"))
    await asyncio.sleep(0.05)
    assert runner.store.get(job.id).status == "failed"
    assert FAKE not in (tmp_path / "j.db").read_bytes().decode("latin-1")


# ---- CLI: no tracebacks with cookie values, typed errors everywhere -----------------------

def test_cli_never_prints_local_variables():
    """Typer < 0.23 (our minimum is 0.15.4) shows locals in tracebacks by default: with
    0.15.1 a bad `ian login --import` file printed cookie values (verified 2026-12-12)."""
    assert cli.app.pretty_exceptions_show_locals is False
    assert cli.config_app.pretty_exceptions_show_locals is False


def test_malformed_cookie_import_is_a_clean_error(tmp_path):
    f = tmp_path / "cookies.json"
    f.write_text(json.dumps([{"name": "__Secure-1PSID", "value": FAKE}, {"name": "NID"}]))
    r = CliRunner().invoke(cli.app, ["login", "gemini", "--import", str(f)])
    assert r.exit_code == 2, r.output  # usage error, not a traceback
    assert "cookie #2" in r.output and FAKE not in r.output


def test_unknown_provider_outside_run_is_typed(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["ian", "login", "nope"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    assert "unknown_provider" in capsys.readouterr().err


# ---- web UI: loopback Host only (DNS rebinding) -----------------------------------------

@pytest.fixture
def web(monkeypatch):
    from starlette.testclient import TestClient

    from ian import container
    from ian.interfaces.web.app import create_app

    monkeypatch.setenv("IAN_ENABLE_FAKE", "1")
    container.service.cache_clear()
    with TestClient(create_app(), base_url="http://127.0.0.1:8765") as c:
        yield c
    container.service.cache_clear()


@pytest.mark.parametrize("host", ["attacker.example:8765", "attacker.example",
                                  "127.0.0.1.attacker.example", "[::2]:8765", ""])
def test_web_refuses_foreign_hosts(web, host):
    """Before: `/` served the page with the API token to any Host, so a DNS-rebinding page
    could read it and drive the API with the user's sessions."""
    from ian.interfaces.web.app import TOKEN

    r = web.get("/", headers={"host": host})
    assert r.status_code == 400 and TOKEN not in r.text


@pytest.mark.parametrize("host", ["127.0.0.1:8765", "localhost:8765", "[::1]:8765",
                                  "LOCALHOST", "127.0.0.1"])
def test_web_serves_loopback_hosts(web, host):
    assert web.get("/", headers={"host": host}).status_code == 200


# ---- wire formats: drift is typed, never a bare TypeError ---------------------------------

def test_gemini_reply_skips_a_drifted_candidate_slot():
    from ian.providers.gemini import protocol as g

    body = json.dumps([None, ["c_1", "r_1"], None, None, {"drifted": True}])
    frame = json.dumps([["wrb.fr", None, body]])
    reply = g.parse_reply(f")]}}'\n{len(frame)}\n{frame}\n")  # was KeyError
    assert reply.thread.cid == "c_1" and reply.text == ""


def _junk(rng, depth=0):
    k = rng.randint(0, 8 if depth < 4 else 5)
    if k <= 5:
        return [None, 0, -1, "", "x", True][k]
    if k <= 7:
        return [_junk(rng, depth + 1) for _ in range(rng.randint(0, 5))]
    keys = ["mapping", "message", "current_node", "content", "parts", "author", "role", "id",
            "parent", "models", "slug", "tags", "account", "memberships", "organization",
            "capabilities", "uuid", "error", "type", "display"]
    return {rng.choice(keys): _junk(rng, depth + 1) for _ in range(rng.randint(0, 5))}


def test_parsers_raise_only_typed_errors_on_drifted_shapes():
    """Fuzz every pure parser with shapes the services could drift to. Before: 12 kinds of
    raw TypeError/KeyError/AttributeError escaped (seeded run, 2026-12-12)."""
    from ian.providers.chatgpt import protocol as c
    from ian.providers.claude import protocol as cl
    from ian.providers.gemini import protocol as g

    rng = random.Random(7)

    def gem():
        frame = json.dumps([["wrb.fr", None, json.dumps(_junk(rng))]] if rng.random() < .7
                           else _junk(rng))
        return f")]}}'\n{len(frame)}\n{frame}\n"

    def sse():
        return "".join(f"event: x\ndata: {json.dumps(_junk(rng))}\n\n" for _ in range(3))

    parsers = [
        lambda: g.parse_reply(gem()), lambda: g.parse_batch(gem(), "x"),
        lambda: g.account_capacity(_junk(rng)), lambda: g.parse_user_status(_junk(rng)),
        lambda: g.parse_chat_list(_junk(rng)), lambda: g.parse_chat_turns(_junk(rng)),
        lambda: c.path_to_leaf({"mapping": _junk(rng), "current_node": "x"}),
        lambda: c.turn_after({"mapping": _junk(rng), "current_node": "x"}, "hi", set()),
        lambda: c.parse_models({"models": _junk(rng)}), lambda: c.parse_models(_junk(rng)),
        lambda: c.parse_gizmos([_junk(rng)], "gpt"), lambda: c.parse_gizmos(_junk(rng), "gpt"),
        lambda: cl.pick_org(_junk(rng)), lambda: cl.parse_sse(sse()),
        lambda: cl.error_from_json(json.dumps(_junk(rng))),
        lambda: cl.parse_bootstrap(_junk(rng)),
        lambda: cl.parse_bootstrap({"account": _junk(rng)}),
    ]
    for parse in parsers:
        for _ in range(400):
            try:
                parse()
            except IanError as exc:
                assert exc.code == "protocol_drift"


def test_parser_drift_names_the_provider_by_id():
    """Parser drift carried provider="Claude.ai"/"Gemini" (display names) while every other
    error carries the id an agent passes back as ian_ask(provider=...)."""
    import pytest

    from ian.domain.errors import ProtocolDrift
    from ian.providers.chatgpt import protocol as cg
    from ian.providers.claude import protocol as cl
    from ian.providers.gemini import protocol as gm

    for parse, bad, pid, name in ((gm.account_capacity, [1] * 18, "gemini", "Gemini"),
                                  (cl.parse_bootstrap, 1, "claude", "Claude.ai"),
                                  (cg.path_to_leaf, 1, "chatgpt", "ChatGPT")):
        with pytest.raises(ProtocolDrift) as exc:
            parse(bad)  # type: ignore[arg-type]
        assert exc.value.provider == pid and exc.value.message.startswith(name)
