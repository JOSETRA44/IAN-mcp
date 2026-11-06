"""ChatGPT conversation JSON (GET /backend-api/conversation/{id}). Pure functions.

Shape (observed 2026-11-05): {"mapping": {node_id: {"id", "parent", "children",
"message": {"id", "author": {"role"}, "status", "content": {"content_type", "parts"},
"metadata": {...}}}}, "current_node": id}. Images appear as parts
{"content_type": "image_asset_pointer", "asset_pointer": "sediment://file_…" |
"file-service://file-…"} and download via GET /backend-api/files/download/{file_id}.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

POINTER_SCHEMES = ("sediment://", "file-service://")


@dataclass(slots=True)
class Turn:
    user_id: str | None = None
    text: str = ""
    image_file_ids: list[str] = field(default_factory=list)
    complete: bool = False
    status: str | None = None


def _msg(node: dict[str, Any] | None) -> dict[str, Any]:
    return (node or {}).get("message") or {}


def _role(m: dict[str, Any]) -> str | None:
    return (m.get("author") or {}).get("role")


def _parts(m: dict[str, Any]) -> list[Any]:
    return (m.get("content") or {}).get("parts") or []


def is_final_reply(m: dict[str, Any]) -> bool:
    """The assistant's message *to the user*, not an intermediate step. A turn can hold
    reasoning recaps, tool calls (e.g. recipient="bio" memory writes, channel
    "commentary") and tool results before the final message (observed 2026-11-05)."""
    return (_role(m) == "assistant" and (m.get("content") or {}).get("content_type") == "text"
            and m.get("recipient", "all") == "all"
            and m.get("channel") in (None, "final"))


def text_of(m: dict[str, Any]) -> str:
    return "".join(p for p in _parts(m) if isinstance(p, str))


def path_to_leaf(conv: dict[str, Any]) -> list[dict[str, Any]]:
    """Messages from the root to the current node, in order."""
    mapping = conv.get("mapping") or {}
    chain, node_id, seen = [], conv.get("current_node"), set()
    while node_id and node_id in mapping and node_id not in seen:
        seen.add(node_id)
        node = mapping[node_id]
        if node.get("message"):
            chain.append(node["message"])
        node_id = node.get("parent")
    return list(reversed(chain))


def user_message_ids(conv: dict[str, Any]) -> list[str]:
    return [m["id"] for m in path_to_leaf(conv) if _role(m) == "user" and m.get("id")]


def turn_after(conv: dict[str, Any], prompt: str, known_user_ids: set[str]) -> Turn:
    """The turn for our prompt: the newest *new* user message whose text matches it, and
    everything the assistant produced after it on the current branch."""
    chain = path_to_leaf(conv)
    want = " ".join(prompt.split())[:60]
    start = None
    for i in range(len(chain) - 1, -1, -1):
        m = chain[i]
        if _role(m) == "user" and m.get("id") not in known_user_ids and \
                " ".join(text_of(m).split()).startswith(want):
            start = i
            break
    if start is None:
        return Turn()
    out = Turn(user_id=chain[start]["id"])
    texts: list[str] = []
    for m in chain[start + 1:]:
        for part in _parts(m):
            if isinstance(part, dict) and part.get("content_type") == "image_asset_pointer":
                ptr = part.get("asset_pointer") or ""
                for scheme in POINTER_SCHEMES:
                    if ptr.startswith(scheme):
                        out.image_file_ids.append(ptr[len(scheme):])
        if is_final_reply(m) and text_of(m).strip():
            texts.append(text_of(m))
    out.text = "\n\n".join(texts)
    leaf = chain[-1] if chain else {}
    out.status = leaf.get("status")
    out.complete = (len(chain) > start + 1 and is_final_reply(leaf)
                    and leaf.get("status") == "finished_successfully"
                    and (leaf.get("metadata") or {}).get("is_complete", True) is not False)
    return out
