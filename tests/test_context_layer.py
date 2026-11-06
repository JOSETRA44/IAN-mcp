from dataclasses import dataclass

import pytest

from ian.application.context import ContextService
from ian.application.deliberation import Deliberation, parse_position, summarize
from ian.application.registry import ProviderRegistry
from ian.application.service import IanService
from ian.domain.models import (
    AskResult,
    Capability,
    CapabilitySpec,
    CapabilityStatus,
    Credentials,
    ProviderInfo,
    RemoteConversation,
    TranscriptMessage,
)
from ian.infrastructure.persistence.context_index import (
    SqliteContextIndex,
    fts_query,
    split_passages,
)
from ian.infrastructure.persistence.sqlite_repo import SqliteConversationRepo


class HistFake:
    """Provider with a mutable remote history and a call counter."""

    def __init__(self, pid="hist"):
        self.info = ProviderInfo(id=pid, name=pid.title(), home_url="", login_url="",
                                 capabilities=(CapabilitySpec(Capability.CHAT,
                                                              CapabilityStatus.VERIFIED),))
        self.remote: dict[str, tuple[str, float, list[TranscriptMessage]]] = {}
        self.reads = 0
        self.prompts: list[str] = []

    async def check_session(self, creds):
        return "ok"

    async def ask(self, request, creds, conversation):
        self.prompts.append(request.prompt)
        text = ("ANSWER: Sí, pero con matices.\nREASONS: barato | rápido\n"
                "COUNTERARGUMENT: puede fallar\nCONFIDENCE: 70\nCHANGE_MY_MIND: datos\n"
                "REVISED: no")
        return AskResult(self.info.id, text, f"{self.info.id}:c{len(self.prompts)}"), {}

    async def list_history(self, creds, limit):
        return [RemoteConversation(self.info.id, k, t, u) for k, (t, u, _) in self.remote.items()]

    async def read_history(self, creds, native_id):
        self.reads += 1
        return self.remote[native_id][2]


@pytest.fixture
def setup(tmp_path, vault):
    a, b = HistFake("hist"), HistFake("other")
    for pid in ("hist", "other"):
        vault.save(Credentials(pid, "default"))
    svc = IanService(ProviderRegistry({"hist": a, "other": b}), vault,
                     SqliteConversationRepo(tmp_path / "c.db"))
    ctx = ContextService(svc, SqliteContextIndex(tmp_path / "i.db"))
    return svc, ctx, a, b


def _msgs(*texts):
    return [TranscriptMessage("user" if i % 2 == 0 else "assistant", t)
            for i, t in enumerate(texts)]


def test_split_and_query_helpers():
    long = "palabra " * 300
    parts = split_passages(f"Intro corta.\n\n{long}")
    assert all(len(p) <= 600 for p in parts) and parts[0] == "Intro corta."
    assert fts_query('migración "DROP TABLE" ; --') == '"migración"* OR "drop"* OR "table"*'


async def test_incremental_sync_reads_only_changed(setup):
    _, ctx, a, _ = setup
    a.remote = {"1": ("Migración Postgres", 100.0, _msgs("¿Cómo migro a Postgres 17?",
                                                         "Usa pg_upgrade con --link.")),
                "2": ("Receta", 90.0, _msgs("Pan de masa madre", "Hidratación 75%"))}
    r1 = await ctx.sync("hist")
    assert (r1.read, r1.skipped_unchanged) == (2, 0)
    r2 = await ctx.sync("hist")
    assert (r2.read, r2.skipped_unchanged) == (0, 2) and a.reads == 2
    a.remote["2"] = ("Receta", 95.0, _msgs("Pan de masa madre", "Hidratación 78% ahora"))
    r3 = await ctx.sync("hist")
    assert r3.read == 1 and a.reads == 3


async def test_sync_budget_defers_instead_of_reading_everything(setup):
    _, ctx, a, _ = setup
    a.remote = {str(i): (f"chat {i}", float(i), _msgs(f"tema {i}")) for i in range(5)}
    r = await ctx.sync("hist", max_reads=2)
    assert r.read == 2 and r.deferred == 3


async def test_search_diacritics_grouping_budget_and_provenance(setup):
    _, ctx, a, b = setup
    a.remote = {"1": ("Migración", 100.0, _msgs("migracion de base de datos", "pg_upgrade"))}
    b.remote = {"9": ("Otra", 100.0, _msgs("nada que ver", "recetas de cocina"))}
    await ctx.sync("hist")
    await ctx.sync("other")
    hits = ctx.search("migración base datos")
    assert [h.conversation_id for h in hits] == ["hist:1"]
    assert hits[0].origin == "user" and hits[0].snippets[0]["role"] in ("user", "assistant")
    assert sum(len(s["text"]) for h in ctx.search("migración", max_chars=10)
               for s in h.snippets) <= 10


async def test_context_block_is_labelled_quoted_and_sourced(setup):
    _, ctx, a, _ = setup
    a.remote = {"1": ("Decisión DB", 100.0, _msgs("¿Postgres o MySQL?", "Elegimos Postgres."))}
    await ctx.sync("hist")
    block = ctx.context_block(["hist:1"], "base de datos elegida")
    assert 'source="hist:1"' in block and "may be outdated" in block
    assert "Elegimos Postgres." in block


def test_parse_position_spanish_and_fallback():
    pos = parse_position("**ANSWER:** No conviene.\nREASONS: caro | lento - frágil\n"
                         "CONFIDENCE: 85%\nREVISED: sí")
    assert pos["answer"] == "No conviene." and pos["confidence"] == 85
    assert pos["reasons"] == ["caro", "lento", "frágil"] and pos["revised"] is True
    assert "raw" in parse_position("respuesta libre sin formato")


async def test_debate_is_anonymised_and_neutral(setup):
    svc, _, a, b = setup
    positions = await Deliberation(svc).run(["hist", "other"], "¿Conviene X?", debate=True)
    assert all(p.round2 is not None for p in positions)
    round2 = [x for x in a.prompts + b.prompts if "Other analysts" in x]
    # provider ids never reach the peers (case-sensitive: the template says "Other analysts")
    assert round2 and all("hist" not in x and "other" not in x for x in round2)
    # each analyst sees only the OTHERS, by anonymous label
    assert sorted("Analyst A" in x for x in round2) == [False, True]
    assert "Do not guess or adopt what the person asking believes" in a.prompts[0]
    s = summarize(positions)
    assert s["answered"] == 2 and s["confidence_range"] == [70, 70]


@dataclass
class _Unused:
    pass


async def test_one_shared_word_is_noise_not_a_hit(setup):
    _, ctx, a, _ = setup
    a.remote = {"1": ("MCP", 100.0, _msgs("clientes que soportan el protocolo MCP en 2026",
                                          "Claude Code, Codex, OpenCode")),
                "2": ("probe", 100.0, _msgs("model only probe", "OK"))}
    await ctx.sync("hist")
    ids = [h.conversation_id for h in ctx.search("Model Context Protocol MCP clientes")]
    assert ids == ["hist:1"]


async def test_turns_made_through_ian_are_captured_for_any_provider(setup):
    from ian.domain.models import AskRequest

    svc, ctx, _, _ = setup
    svc.on_answer.append(ctx.record)  # what the container wires
    await svc.ask(AskRequest("other", "¿Qué base de datos elegimos para el inventario?"))
    hits = ctx.search("base de datos inventario")
    assert hits and hits[0].provider == "other" and hits[0].origin == "ian"
