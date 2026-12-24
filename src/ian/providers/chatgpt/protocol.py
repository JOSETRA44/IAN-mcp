"""ChatGPT conversation JSON (GET /backend-api/conversation/{id}). Pure functions.

Shape (observed 2026-11-05): {"mapping": {node_id: {"id", "parent", "children",
"message": {"id", "author": {"role"}, "status", "content": {"content_type", "parts"},
"metadata": {...}}}}, "current_node": id}. Images appear as parts
{"content_type": "image_asset_pointer", "asset_pointer": "sediment://file_…" |
"file-service://file-…"} and download via GET /backend-api/files/download/{file_id}.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ian.domain.errors import drift_guard
from ian.domain.models import ModelOption, NamedItem

_guard = drift_guard("ChatGPT", "chatgpt")

POINTER_SCHEMES = ("sediment://", "file-service://")


@dataclass(slots=True)
class Turn:
    user_id: str | None = None
    text: str = ""
    image_file_ids: list[str] = field(default_factory=list)
    complete: bool = False
    status: str | None = None
    model_slug: str | None = None
    searched: bool = False  # web search results were attached to the turn
    tool_names: list[str] = field(default_factory=list)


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


@_guard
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


@_guard
def user_message_ids(conv: dict[str, Any]) -> list[str]:
    return [m["id"] for m in path_to_leaf(conv) if _role(m) == "user" and m.get("id")]


@_guard
def turn_after(conv: dict[str, Any], prompt: str, known_user_ids: set[str]) -> Turn:
    """The turn for our prompt: the newest *new* user message whose text matches it, and
    everything the assistant produced after it on the current branch."""
    chain = path_to_leaf(conv)
    want = normalize_prompt(prompt)[:60]
    start = None
    for i in range(len(chain) - 1, -1, -1):
        m = chain[i]
        if _role(m) == "user" and m.get("id") not in known_user_ids and \
                normalize_prompt(text_of(m)).startswith(want):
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
        meta = m.get("metadata") or {}
        if meta.get("search_result_groups") or meta.get("search_queries"):
            out.searched = True
        name = (m.get("author") or {}).get("name") or m.get("recipient")
        if name and name not in ("all", "assistant") and name not in out.tool_names:
            out.tool_names.append(name)
        # ChatGPT apps (e.g. the Deep Research App) identify themselves here.
        app = ((meta.get("chatgpt_sdk") or {}).get("attribution_id")
               or (meta.get("invoked_resource") or {}).get("app_name"))
        if app and app not in out.tool_names:
            out.tool_names.append(app)
        if _role(m) == "assistant" and meta.get("model_slug"):
            out.model_slug = meta["model_slug"]
    out.text = clean_text("\n\n".join(texts))
    leaf = chain[-1] if chain else {}
    out.status = leaf.get("status")
    out.complete = (len(chain) > start + 1 and is_final_reply(leaf)
                    and leaf.get("status") == "finished_successfully"
                    and (leaf.get("metadata") or {}).get("is_complete", True) is not False)
    return out


# ---- catalog (GET /backend-api/models, gizmos, projects) ------------------------------

TOOL_NAMES = {"search": "web_search", "image_gen_tool_enabled": "image_generation",
              "canvas": "canvas"}


@_guard
def parse_models(data: dict[str, Any]) -> tuple[str | None, list[ModelOption]]:
    out: list[ModelOption] = []
    for m in data.get("models") or []:
        if "hidden" in (m.get("tags") or []):
            continue
        efforts = tuple(e.get("thinking_effort") for e in m.get("thinking_efforts") or []
                        if e.get("thinking_effort"))
        tools = tuple(dict.fromkeys(TOOL_NAMES[t] for t in m.get("enabled_tools") or []
                                    if t in TOOL_NAMES))
        notes = {"research": "deep research", "auto": "auto reasoning",
                 "reasoning": "reasoning model", "none": ""}.get(m.get("reasoning_type") or "", "")
        out.append(ModelOption(id=m["slug"], label=m.get("title") or m["slug"],
                               reasoning=efforts, tools=tools, notes=notes))
    return data.get("default_model_slug"), out


def find_gizmo(obj: Any, depth: int = 0) -> tuple[str, str] | None:
    """First nested {"id", "display": {"name"}} — the GPT/project record."""
    if depth > 6:
        return None
    if isinstance(obj, dict):
        if isinstance(obj.get("id"), str) and isinstance(obj.get("display"), dict):
            return obj["id"], obj["display"].get("name") or obj["id"]
        for v in obj.values():
            if (hit := find_gizmo(v, depth + 1)):
                return hit
    return None


@_guard
def parse_gizmos(items: list[Any], kind: str) -> list[NamedItem]:
    out = []
    for it in items or []:
        if (hit := find_gizmo(it)):
            out.append(NamedItem(id=hit[0], name=hit[1], kind=kind))
    return out


_CONV_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# `<WritingBlock id=\u2026 variant="chat_message">\u2026</WritingBlock>` wraps text ChatGPT drafts
# for the user to send (observed 2026-11-06): keep the draft, drop the wrapper.
_CITE = re.compile(r"\s*<Cite\b[^>]*/>|\ue200[^\ue201]*\ue201|</?text\b[^>]*>"
                   r"|</?WritingBlock\b[^>]*>")


def looks_like_conversation_id(value: str) -> bool:
    """Real server ids are UUIDs; the URL briefly holds `local-chatgpt:…` placeholders."""
    return bool(_CONV_ID.match(value))


def clean_text(text: str) -> str:
    """Drop inline citation markers (`<Cite ref=…/>`, private-use delimited refs)."""
    return _CITE.sub("", text).strip()


_TOOL_MENTION = re.compile(r"\[\$[^\]]*\]\(app://[^)]*\)\s*")

# Composer "+" menu entries (labels in the UI languages seen; matched as visible text).
TOOL_LABELS = {
    "web_search": ("Busca en la web", "Buscar en la web", "Search the web", "Web search"),
    "deep_research": ("Investigación profunda", "Deep research"),
    "image_generation": ("Crea una imagen", "Crear imagen", "Create image", "Create an image"),
}
# Observed 2026-11-06: a selected tool can be stored as an "@<label> " prefix of the user
# message (with `system_hints` in its metadata), e.g. "@Crea una imagen Generate…".
_AT_TOOL = re.compile(r"^\s*@(?:" + "|".join(
    re.escape(label) for labels in TOOL_LABELS.values() for label in labels) + r")\s+",
    re.IGNORECASE)


def normalize_prompt(text: str) -> str:
    """User text as typed: tool chips are stored as `[$name](app://connector…)` prefixes
    (deep research, 2026-11-05) or `@<tool label> ` prefixes (images, 2026-11-06), and
    whitespace is collapsed."""
    return " ".join(_AT_TOOL.sub("", _TOOL_MENTION.sub("", text)).split())


def plain_snippet(text: str, words: int = 4) -> str:
    """A few leading words with markdown/punctuation removed, safe to look for in the DOM."""
    clean = re.sub(r"[*_`#>\[\]()~|]", " ", text)
    return " ".join(clean.split()[:words])
