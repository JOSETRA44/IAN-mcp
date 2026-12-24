"""Offline contract tests for the Gemini wire format (synthetic frames shaped like the
live responses observed on 2026-11-05)."""

import json

from ian.providers.gemini import GeminiAdapter
from ian.providers.gemini import protocol as p


def _frame(body: list) -> str:
    part = json.dumps([["wrb.fr", None, json.dumps(body)]])
    return f"{len(part)}\n{part}\n"


def _body(text: str, cid="c_abc", rid="r_1", rcid="rc_1", context=None) -> list:
    body: list = [None] * 26
    body[1] = [cid, rid]
    body[4] = [[rcid, [text]]]
    if context:
        body[25] = context
    return body


def test_parse_takes_fullest_text_and_thread():
    raw = ")]}'\n" + _frame(_body("Hola")) + _frame(_body("Hola mundo", context="ctx9"))
    r = p.parse_reply(raw)
    assert r.text == "Hola mundo"
    assert r.thread == p.ThreadState("c_abc", "r_1", "rc_1", "ctx9")
    assert r.frames == 2 and r.error_code is None


def test_parse_tolerates_partial_and_garbage_lines():
    raw = ")]}'\n12\n[[\"wrb.fr\",nu\n" + _frame(_body("ok"))
    assert p.parse_reply(raw).text == "ok"


def test_error_code_is_extracted():
    part = [None, None, None, None, None, [None, None, [[None, [1037]]]]]
    raw = ")]}'\n" + json.dumps([part]) + "\n"
    assert p.parse_reply(raw).error_code == 1037


def test_previous_thread_is_kept_when_frames_omit_it():
    prev = p.ThreadState("c_old", "r_old", "rc_old", "ctx")
    body = [None] * 5
    body[4] = [[None, ["solo texto"]]]
    r = p.parse_reply(_frame(body), prev)
    assert r.thread.cid == "c_old" and r.text == "solo texto"


def test_continuation_form_carries_metadata():
    form = p.build_generate_form("q", "AT", p.ThreadState("c_1", "r_1", "rc_1", "ctx"))
    inner = json.loads(json.loads(form["f.req"])[1])
    assert inner[0][0] == "q" and inner[2][:3] == ["c_1", "r_1", "rc_1"] and inner[2][9] == "ctx"
    assert form["at"] == "AT"


def test_new_conversation_form_has_no_metadata():
    inner = json.loads(json.loads(p.build_generate_form("q", "AT", None)["f.req"])[1])
    assert inner[2] is None


def test_quota_code_maps_to_typed_error():
    import pytest

    from ian.domain.errors import QuotaExhausted

    with pytest.raises(QuotaExhausted):
        GeminiAdapter._raise_for_code(p.ERR_USAGE_LIMIT)


async def test_model_choice_when_the_model_list_is_unavailable_is_upstream_not_unsupported(
        monkeypatch):
    """When the model-list RPC failed, asking for a model said it 'is not available on this
    account' with an empty 'Valid:' list — an outage reported as a false capability claim."""
    import pytest

    import ian.providers.gemini as gemini
    from ian.domain.errors import UpstreamError
    from ian.domain.models import AskRequest, Credentials

    class _Session:
        def __init__(self, *a, **k): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

    async def no_rpc(s, rpcid, payload="[]"):
        return None  # batchexecute answered non-200 / without the expected part

    monkeypatch.setattr(gemini, "GoogleWebSession", _Session)
    adapter = GeminiAdapter()
    monkeypatch.setattr(adapter, "_rpc", no_rpc)
    with pytest.raises(UpstreamError) as exc:
        await adapter.ask(AskRequest(provider="gemini", prompt="hi", model="3.1 Pro"),
                          Credentials("gemini", "default"), None)
    assert exc.value.code == "upstream_error" and exc.value.hint
    catalog = await adapter.catalog(Credentials("gemini", "default"))
    assert not any("pending" in n for n in catalog.notes)
