import pytest

from ian.application.metrics import MetricsService, percentile
from ian.application.registry import ProviderRegistry
from ian.application.service import IanService
from ian.domain.models import AskRequest, Attachment, Credentials, Trace, TurnRecord
from ian.infrastructure.persistence.answer_cache import SqliteAnswerCache
from ian.infrastructure.persistence.sqlite_repo import SqliteConversationRepo
from ian.infrastructure.persistence.workspace_repo import SqliteWorkspaceRepo
from ian.providers.fake import FakeAdapter


def _turn(i, provider="p", status="done", secs=10.0, model=None, cached=False, err=None,
          tools=None):
    return TurnRecord(id=f"t{i}", provider=provider, origin="cli", purpose="ask",
                      prompt_digest="d", prompt_head="h", status=status, started_at=1000.0 + i,
                      finished_at=1000.0 + i + secs, model=model, cached=cached,
                      error_code=err, tools_used=tools)


class _Src:
    def __init__(self, rows):
        self.rows = rows

    def turns_since(self, since):
        return self.rows


def test_percentiles_and_small_sample_honesty():
    assert percentile([1, 2, 3, 4], 0.5) == 2.5
    rows = [_turn(i, secs=s) for i, s in enumerate([5, 7, 9])]
    m = MetricsService(_Src(rows), clock=lambda: 2000).providers()[0]
    assert m.latency.n == 3 and m.latency.p50 == 7 and m.latency.p95 is None  # n < 5


def test_failures_cached_tools_and_health():
    rows = [_turn(0, secs=4, model="m1", tools="web_search"), _turn(1, secs=6, model="m2"),
            _turn(2, cached=True, secs=0), _turn(3, status="failed", err="challenge"),
            _turn(4, status="failed", err="challenge"), _turn(5, status="failed", err="timeout")]
    m = MetricsService(_Src(rows), clock=lambda: 2000).providers()[0]
    assert (m.done, m.failed, m.cached) == (2, 3, 1)
    assert m.latency.n == 2  # cached turn excluded from latency
    assert m.success_rate == 0.4 and m.consecutive_failures == 3 and m.health == "down"
    assert m.errors == {"challenge": 2, "timeout": 1} and m.tools == {"web_search": 1}
    assert set(m.models) == {"m1", "m2"} and m.last_error["code"] == "timeout"


def test_old_failure_streak_is_degraded_not_down():
    rows = [_turn(i, status="failed", err="upstream_error") for i in range(3)]  # t≈1000
    assert MetricsService(_Src(rows), clock=lambda: 1100).providers()[0].health == "down"
    later = 1000 + 3 * 3600  # nothing tried for 3 h: it may have recovered
    assert MetricsService(_Src(rows), clock=lambda: later).providers()[0].health == "degraded"


def test_unknown_health_without_data():
    assert MetricsService(_Src([]), clock=lambda: 2000).compact() == {}


def _svc(tmp_path, vault, ttl=3600):
    vault.save(Credentials("fake", "default"))
    repo = SqliteWorkspaceRepo(tmp_path / "w.db")
    fake = FakeAdapter()
    svc = IanService(ProviderRegistry({"fake": fake}), vault,
                     SqliteConversationRepo(tmp_path / "c.db"), turn_log=repo,
                     answer_cache=SqliteAnswerCache(tmp_path / "w.db"), cache_ttl_s=ttl)
    return svc, fake, repo


async def test_identical_question_is_served_from_cache(tmp_path, vault):
    svc, fake, repo = _svc(tmp_path, vault)
    r1 = await svc.ask(AskRequest("fake", "¿Qué es MCP?"))
    r2 = await svc.ask(AskRequest("fake", "¿Qué es MCP?"))
    assert fake.calls == 1 and r2.cached_at and r2.text == r1.text
    assert r2.conversation_id == r1.conversation_id  # verifiable: points to the original
    turns = repo.turns_since(0)
    assert [t.cached for t in turns] == [False, True]
    await svc.ask(AskRequest("fake", "¿Qué es MCP?", fresh=True))
    assert fake.calls == 2


async def test_never_cached_cases(tmp_path, vault):
    svc, fake, _ = _svc(tmp_path, vault)
    f = tmp_path / "a.txt"
    f.write_text("x")
    for req in (AskRequest("fake", "q", tools=("web_search",)),
                AskRequest("fake", "q", files=(Attachment(f),)),
                AskRequest("fake", "q", trace=Trace(purpose="task"))):
        await svc.ask(req)
        await svc.ask(req)
    assert fake.calls == 6
    r = await svc.ask(AskRequest("fake", "base"))
    await svc.ask(AskRequest("fake", "otra", conversation_id=r.conversation_id))
    await svc.ask(AskRequest("fake", "otra", conversation_id=r.conversation_id))
    assert fake.calls == 9  # continuations always sent


async def test_cache_expires(tmp_path, vault):
    svc, fake, _ = _svc(tmp_path, vault, ttl=0.0001)
    await svc.ask(AskRequest("fake", "q"))
    import asyncio

    await asyncio.sleep(0.01)
    await svc.ask(AskRequest("fake", "q"))
    assert fake.calls == 2


def test_judgements_count_only_what_people_marked():
    class Src(_Src):
        def verdicts_since(self, since):
            return [("p", "A", "preferred", "ui"), ("p", "B", None, None),
                    ("q", "A", "wrong", "ui"), ("q", "B", "preferred", "mcp")]

    m = MetricsService(Src([]), clock=lambda: 2000)
    assert m.judgements() == {"p": {"preferred": 1, "unrated": 1}, "q": {"wrong": 1}}
    assert m.judgements(by="agent") == {"q": {"preferred": 1}}
    assert MetricsService(_Src([])).judgements() == {}


async def test_turn_log_keeps_canonical_tools_and_error_message(tmp_path, vault):
    from ian.domain.errors import UpstreamError
    from ian.domain.models import AskResult

    svc, fake, repo = _svc(tmp_path, vault)

    async def ask_images(request, creds, conversation):
        return AskResult(provider="fake", text="ok", conversation_id="fake:1",
                         applied={"images": 1, "tool_calls": ["t2uay3k.sj1i4kz"]}), {}
    fake.ask = ask_images
    await svc.ask(AskRequest("fake", "draw", tools=("image_generation",)))

    async def boom(request, creds, conversation):
        raise UpstreamError("ChatGPT did not register the message.", provider="fake")
    fake.ask = boom
    with pytest.raises(UpstreamError):
        await svc.ask(AskRequest("fake", "again", fresh=True))
    ok, failed = repo.turns_since(0)
    assert ok.tools_used == "image_generation"
    assert failed.error_code == "upstream_error"
    assert failed.error_message == "ChatGPT did not register the message."


async def test_circuit_breaker_stops_sends_after_a_rate_limit(tmp_path, vault):
    from ian.domain.errors import QuotaExhausted

    svc, fake, repo = _svc(tmp_path, vault)
    real_ask = fake.ask

    async def limited(request, creds, conversation):
        raise QuotaExhausted("HTTP 429", provider="fake")
    fake.ask = limited
    with pytest.raises(QuotaExhausted):
        await svc.ask(AskRequest("fake", "uno", fresh=True))
    fake.ask = real_ask
    calls = fake.calls
    with pytest.raises(QuotaExhausted) as err:
        await svc.ask(AskRequest("fake", "dos"))
    assert "did not send" in err.value.message and fake.calls == calls  # nothing sent
    assert len(repo.turns_since(0)) == 1  # the refusal is not a turn
    r = await svc.ask(AskRequest("fake", "tres", fresh=True))  # explicit override
    assert r.text.startswith("echo")
    await svc.ask(AskRequest("fake", "cuatro"))  # last turn ok again: circuit closed


def test_metrics_show_the_protective_pause_and_canonical_tools():
    rows = [_turn(0, secs=5, tools="images,t2uay3k.sj1i4kz"),
            _turn(1, status="failed", err="quota_exhausted", secs=50)]
    m = MetricsService(_Src(rows), clock=lambda: 1100).providers()[0]
    assert m.tools == {"image_generation": 1}
    assert m.cooldown_until == 1001 + 50 + 600
    assert MetricsService(_Src(rows), clock=lambda: 1100).compact()["p"]["paused_for_s"] == 551
    assert MetricsService(_Src(rows), clock=lambda: 9999).providers()[0].cooldown_until is None


async def test_answers_with_artifacts_are_not_cached(tmp_path, vault):
    """Gemini generates images from a plain prompt (no tools), so such a turn was cached
    without its artifacts: the hit said applied.images=1 but returned no saved path."""
    from ian.domain.models import Artifact, AskResult

    svc, fake, _ = _svc(tmp_path, vault)
    img = tmp_path / "cat.png"
    img.write_bytes(b"png")

    async def ask(request, creds, conversation):
        fake.calls += 1
        r = AskResult(provider="fake", text="here", conversation_id=f"fake:c{fake.calls}",
                      artifacts=[Artifact(kind="image", path=img)])
        r.applied["images"] = 1
        return r, {}

    fake.ask = ask
    await svc.ask(AskRequest("fake", "draw a cat"))
    again = await svc.ask(AskRequest("fake", "draw a cat"))
    assert fake.calls == 2 and not again.cached_at
    assert [a.path for a in again.artifacts] == [img]
