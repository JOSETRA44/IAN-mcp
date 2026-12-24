"""Claude.ai web protocol. Pure functions, no I/O.

Learned from the maintained clewdr project (MIT, Xerxes-2/clewdr, 2026-11) and checked
against live responses before being marked verified:
- auth: `sessionKey` cookie; the account's organisation comes from GET /api/organizations
  (pick the org whose capabilities include "chat"; prefer the richest one);
- new thread: POST /api/organizations/{org}/chat_conversations {"uuid", "name"};
- turn: POST .../chat_conversations/{conv}/completion as SSE. `rendering_mode: "raw"`
  emits `{"type":"completion","completion":"<chunk>"}`; "messages" emits Anthropic-style
  `content_block_delta`. Both are parsed;
- continuation: the next turn's `parent_message_uuid` is the conversation's
  `current_leaf_message_uuid` (GET .../chat_conversations/{conv}?tree=True).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ian.domain.errors import drift_guard
from ian.domain.models import ModelOption

_guard = drift_guard("Claude.ai", "claude")

BASE = "https://claude.ai"
ROOT_PARENT = "00000000-0000-4000-8000-000000000000"


@dataclass(slots=True)
class SseReply:
    text: str = ""
    error_type: str | None = None
    error_message: str = ""
    stop_reason: str | None = None
    model: str | None = None  # from message_start (rendering_mode="messages")
    blocks: list[str] = field(default_factory=list)  # e.g. thinking, tool_use:web_search


@_guard
def pick_org(orgs: Any) -> str | None:
    if not isinstance(orgs, list):
        return None
    chat = [o for o in orgs if isinstance(o, dict) and "chat" in (o.get("capabilities") or [])]
    best = max(chat, key=lambda o: len(o.get("capabilities") or []), default=None)
    return best.get("uuid") if best else None


WEB_SEARCH_TOOL = {"type": "web_search_v0", "name": "web_search"}


def completion_body(prompt: str, parent: str, timezone: str, *, model: str | None = None,
                    tools: list[dict[str, Any]] | None = None,
                    files: list[str] | None = None,
                    attachments: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Verified 2026-11-05: `model` and `tools` are accepted here; `paprika_mode` is NOT
    (400 "Extra inputs are not permitted") — it lives in the conversation settings.
    rendering_mode "messages" reports the model used and every content block."""
    body: dict[str, Any] = {"prompt": prompt, "parent_message_uuid": parent,
                            "timezone": timezone, "attachments": attachments or [],
                            "files": files or [], "rendering_mode": "messages"}
    if model:
        body["model"] = model
    if tools:
        body["tools"] = tools
    return body


@_guard
def parse_sse(raw: str) -> SseReply:
    out = SseReply()
    parts: list[str] = []
    for line in raw.splitlines():
        if not line.startswith("data:"):
            continue
        try:
            ev = json.loads(line[5:].strip())
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        kind = ev.get("type")
        if kind == "completion":
            parts.append(ev.get("completion") or "")
            out.stop_reason = ev.get("stop_reason") or out.stop_reason
        elif kind == "content_block_delta":
            delta = ev.get("delta") or {}
            if delta.get("type") == "text_delta":
                parts.append(delta.get("text") or "")
        elif kind == "message_start":
            out.model = (ev.get("message") or {}).get("model") or out.model
        elif kind == "content_block_start":
            cb = ev.get("content_block") or {}
            out.blocks.append(cb.get("type", "?") + (f":{cb['name']}" if cb.get("name") else ""))
        elif kind == "message_delta":
            out.stop_reason = (ev.get("delta") or {}).get("stop_reason") or out.stop_reason
        elif kind == "error":
            err = ev.get("error") or {}
            out.error_type, out.error_message = err.get("type"), err.get("message", "")
    out.text = "".join(parts)
    return out


@_guard
def error_from_json(body: str) -> tuple[str | None, str, dict[str, Any]]:
    """(type, message, details) from Claude's JSON error envelope, if it is one."""
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, TypeError):
        return None, "", {}
    err = data.get("error") if isinstance(data, dict) else None
    if not isinstance(err, dict):
        return None, "", {}
    raw_details = err.get("details")
    details: dict[str, Any] = raw_details if isinstance(raw_details, dict) else {}
    message = err.get("message") or ""
    try:  # rate limits carry a JSON string with resetsAt
        inner = json.loads(message)
        if isinstance(inner, dict):
            details = {**inner, **details}
    except (json.JSONDecodeError, TypeError):
        pass
    return err.get("type"), message, details


@_guard
def parse_bootstrap(data: dict[str, Any]) -> tuple[str | None, list[ModelOption], list[str]]:
    """(plan tier, models, account tools) from GET /api/bootstrap (observed 2026-11-05)."""
    memberships = (data.get("account") or {}).get("memberships") or [{}]
    org = memberships[0].get("organization") or {}
    settings = (data.get("account") or {}).get("settings") or {}
    models: list[ModelOption] = []
    for m in org.get("claude_ai_bootstrap_models_config") or []:
        if m.get("inactive"):
            continue
        caps = m.get("capabilities") or {}
        # What the completion request takes is `paprika_mode`; "off" = no extended thinking.
        modes = m.get("paprika_modes") or []
        reasoning = ("off", *modes) if modes else ()
        tools = tuple(t for t, ok in (("web_search", caps.get("web_search", True)),
                                      ("files", caps.get("mm_pdf", True))) if ok)
        notes = "; ".join(x for x in ("more-models menu" if m.get("overflow") else "",
                                      m.get("notice_text") or "") if x)
        models.append(ModelOption(id=m["model"], label=m.get("name") or m["model"],
                                  reasoning=reasoning, tools=tools, notes=notes))
    tools = [t for t, on in (("web_search", settings.get("enabled_web_search")),) if on]
    return org.get("rate_limit_tier"), models, tools
