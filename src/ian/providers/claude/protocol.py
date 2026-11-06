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
from dataclasses import dataclass
from typing import Any

BASE = "https://claude.ai"
ROOT_PARENT = "00000000-0000-4000-8000-000000000000"


@dataclass(slots=True)
class SseReply:
    text: str = ""
    error_type: str | None = None
    error_message: str = ""
    stop_reason: str | None = None


def pick_org(orgs: Any) -> str | None:
    if not isinstance(orgs, list):
        return None
    chat = [o for o in orgs if isinstance(o, dict) and "chat" in (o.get("capabilities") or [])]
    best = max(chat, key=lambda o: len(o.get("capabilities") or []), default=None)
    return best.get("uuid") if best else None


def completion_body(prompt: str, parent: str, timezone: str) -> dict[str, Any]:
    return {"prompt": prompt, "parent_message_uuid": parent, "timezone": timezone,
            "attachments": [], "files": [], "rendering_mode": "raw"}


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
        elif kind == "message_delta":
            out.stop_reason = (ev.get("delta") or {}).get("stop_reason") or out.stop_reason
        elif kind == "error":
            err = ev.get("error") or {}
            out.error_type, out.error_message = err.get("type"), err.get("message", "")
    out.text = "".join(parts)
    return out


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
