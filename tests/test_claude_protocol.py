import json

import pytest

from ian.domain.errors import NeedsUser, QuotaExhausted, UpstreamError
from ian.providers.claude import ClaudeWebAdapter
from ian.providers.claude import protocol as p


def _sse(*events):
    return "".join(f"event: x\ndata: {json.dumps(e)}\n\n" for e in events)


def test_raw_completion_chunks_are_joined():
    raw = _sse({"type": "completion", "completion": "Hola"},
               {"type": "completion", "completion": " mundo", "stop_reason": "stop_sequence"})
    r = p.parse_sse(raw)
    assert r.text == "Hola mundo" and r.stop_reason == "stop_sequence" and r.error_type is None


def test_messages_mode_deltas_are_joined():
    raw = _sse({"type": "message_start", "message": {}},
               {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "A"}},
               {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "B"}},
               {"type": "message_delta", "delta": {"stop_reason": "end_turn"}})
    r = p.parse_sse(raw)
    assert r.text == "AB" and r.stop_reason == "end_turn"


def test_stream_error_event():
    r = p.parse_sse(_sse({"type": "error", "error": {"type": "overloaded_error",
                                                       "message": "busy"}}))
    assert r.error_type == "overloaded_error" and r.error_message == "busy"


def test_pick_org_prefers_chat_capable_richest():
    orgs = [{"uuid": "api", "capabilities": ["api"]},
            {"uuid": "small", "capabilities": ["chat"]},
            {"uuid": "pro", "capabilities": ["chat", "claude_pro"]}]
    assert p.pick_org(orgs) == "pro"
    assert p.pick_org([{"uuid": "api", "capabilities": ["api"]}]) is None


def test_rate_limit_maps_to_quota_with_reset():
    inner = json.dumps({"type": "exceeded_limit", "resetsAt": 1800000000})
    body = json.dumps({"type": "error", "error": {"type": "rate_limit_error", "message": inner}})
    etype, msg, details = p.error_from_json(body)
    with pytest.raises(QuotaExhausted) as e:
        ClaudeWebAdapter._raise_typed(etype or "", msg, details, 429)
    assert e.value.reset_hint.startswith("2027")


def test_auth_and_other_errors():
    with pytest.raises(NeedsUser):
        ClaudeWebAdapter._raise_typed("permission_error", "", {}, 403)
    with pytest.raises(UpstreamError):
        ClaudeWebAdapter._raise_typed("overloaded_error", "busy", {}, 529)


def test_completion_body_shape():
    b = p.completion_body("hi", p.ROOT_PARENT, "America/Lima")
    assert b["parent_message_uuid"] == p.ROOT_PARENT and b["rendering_mode"] == "messages"
