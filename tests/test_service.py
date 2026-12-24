import pytest

from ian.application.policies import Recovery, next_recovery
from ian.application.registry import ProviderRegistry
from ian.application.service import IanService
from ian.domain.errors import (
    ConversationNotFound,
    NeedsMint,
    NeedsUser,
    NotLoggedIn,
    SessionStale,
    UnknownProvider,
)
from ian.domain.models import AskRequest
from ian.infrastructure.persistence.sqlite_repo import SqliteConversationRepo
from ian.providers.fake import FakeAdapter


async def test_new_conversation_then_continue(svc):
    r1 = await svc.ask(AskRequest("fake", "hola"))
    assert r1.text == "echo#1: hola"
    r2 = await svc.ask(AskRequest("fake", "otra", conversation_id=r1.conversation_id))
    assert r2.text == "echo#2: otra"
    [conv] = svc.list_conversations("fake")
    assert conv.turns == 2 and conv.title == "hola"


async def test_unknown_provider_lists_available(svc):
    with pytest.raises(UnknownProvider) as e:
        await svc.ask(AskRequest("nope", "x"))
    assert "fake" in e.value.hint


async def test_not_logged_in_names_the_login_command(vault, tmp_path):
    s = IanService(ProviderRegistry({"fake": FakeAdapter()}), vault,
                   SqliteConversationRepo(tmp_path / "d.db"))
    with pytest.raises(NotLoggedIn) as e:
        await s.ask(AskRequest("fake", "x"))
    assert "ian login fake" in e.value.hint


async def test_conversation_must_belong_to_provider(svc):
    with pytest.raises(ConversationNotFound):
        await svc.ask(AskRequest("fake", "x", conversation_id="gemini:abc"))


async def test_stale_session_is_retried_once(svc, fake):
    fake.fail_first = 1
    r = await svc.ask(AskRequest("fake", "x"))
    assert r.text.startswith("echo#1") and fake.calls == 2


async def test_persistent_staleness_raises_without_minter(svc, fake):
    fake.fail_first = 5
    with pytest.raises(SessionStale):
        await svc.ask(AskRequest("fake", "x"))
    assert fake.calls == 2  # one retry, then give up — no quota-burning loop


class _Minter:
    def __init__(self, fail=False):
        self.calls, self.fail = 0, fail

    def available(self, provider, account):
        return True

    async def mint(self, info, creds):
        self.calls += 1
        if self.fail:
            raise NeedsUser("signed out", hint="ian login fake")
        return creds


async def test_mint_is_tried_once_after_http_retry(vault, tmp_path, svc, fake):
    fake.fail_first = 2
    minter = _Minter()
    svc.minter = minter
    r = await svc.ask(AskRequest("fake", "x"))
    assert minter.calls == 1 and fake.calls == 3 and r.rung.value == "mint"


async def test_mint_failure_surfaces_needs_user(svc, fake):
    fake.fail_first = 5
    svc.minter = _Minter(fail=True)
    with pytest.raises(NeedsUser):
        await svc.ask(AskRequest("fake", "x"))


async def test_borrowed_sessions_are_never_minted(svc, fake, vault):
    creds = vault.load("fake", "default")
    creds.owner = "borrowed"
    vault.save(creds)
    fake.fail_first = 5
    minter = _Minter()
    svc.minter = minter
    with pytest.raises(SessionStale):
        await svc.ask(AskRequest("fake", "x"))
    assert minter.calls == 0


async def test_consult_reports_failures_per_provider(svc):
    answers = await svc.consult(["fake", "missing"], "q")
    assert answers[0].result and answers[0].result.text == "echo#1: q"
    assert answers[1].result is None and answers[1].error["code"] == "unknown_provider"


@pytest.mark.parametrize(("err", "attempt", "can_mint", "minted", "expected"), [
    (SessionStale("x"), 1, True, False, Recovery.RETRY),
    (SessionStale("x"), 2, True, False, Recovery.MINT),
    (SessionStale("x"), 2, False, False, Recovery.RAISE),
    (NeedsMint("x"), 1, True, False, Recovery.MINT),
    (NeedsMint("x"), 2, True, True, Recovery.RAISE),
])
def test_recovery_policy(err, attempt, can_mint, minted, expected):
    assert next_recovery(err, attempt, can_mint=can_mint, already_minted=minted) == expected


async def test_adapter_shape_errors_reach_callers_as_protocol_drift(svc, fake):
    """A 200 answer that is not JSON (an interstitial page) made ChatGPT's adapter raise a
    bare JSONDecodeError: agents got "Error executing tool" without a code, and consult —
    which promises per-provider failures — lost every answer. Measured with ian_catalog."""
    import json

    from ian.domain.errors import ProtocolDrift

    async def html_page(request, creds, conversation):
        return json.loads("<html>Just a moment...</html>")

    async def catalog(creds):
        return {}.get("x")["models"]  # TypeError, as on a reshaped payload

    fake.ask, fake.catalog = html_page, catalog
    with pytest.raises(ProtocolDrift) as exc:
        await svc.ask(AskRequest("fake", "x"))
    assert exc.value.provider == "fake" and "JSONDecodeError" in exc.value.message
    with pytest.raises(ProtocolDrift):
        await svc.catalog("fake")
    [answer] = await svc.consult(["fake"], "x")
    assert answer.error and answer.error["code"] == "protocol_drift"
