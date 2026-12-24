"""Gemini web protocol: request building and response parsing. Pure functions, no I/O.

Field positions were learned from the public gemini_webapi project (AGPL — knowledge
only, no code copied) and verified live on 2026-11-05 (see docs/research). They are
Google-internal and WILL drift; every lookup goes through `_at()` so a drift surfaces
as a typed ProtocolDrift instead of an IndexError deep in a stack trace.

Wire format of StreamGenerate (rt=c):
    )]}'\\n
    <len>\\n[["wrb.fr", null, "<json body>"], ...]\\n
    <len>\\n[...]
Each body is a JSON array: body[1] = [cid, rid], body[4] = candidates,
candidate[0] = rcid, candidate[1][0] = text, body[25] = context token for the next turn.
A fatal service error is a part whose part[5][2][0][1][0] is a numeric code.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from ian.domain.errors import drift_guard

_guard = drift_guard("Gemini", "gemini")

# Known service error codes (part[5][2][0][1][0]).
ERR_TEMPORARY = 1013
ERR_USAGE_LIMIT = 1037
ERR_MODEL_INCONSISTENT = 1050
ERR_MODEL_HEADER_INVALID = 1052
ERR_BAD_TURN = 1053  # e.g. a turn counter that does not match the conversation
ERR_IP_BLOCKED = 1060
# Observed 2026-11-05 on a session whose /app page had become signed out, while the request
# still carried cached `at`/`bl` tokens. Treated as a session failure, not a generic error.
ERR_SESSION_REJECTED = 1096

_GEMINI_CITE = re.compile(r"\s*\[cite(?::\s*[\d,\s]+)?\]")
# Where a generated image belongs Gemini leaves a placeholder link in the text.
_GEMINI_PLACEHOLDER = re.compile(r"https?://googleusercontent\.com/(?:\w+/)+\d+(?:_\d+)?\n*")
GENERATE_PATH = "/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate"


@dataclass(frozen=True, slots=True)
class ThreadState:
    """What Gemini needs to continue a conversation. Opaque outside this provider."""

    cid: str = ""
    rid: str = ""
    rcid: str = ""
    context: str = ""

    def metadata(self) -> list[Any]:
        # 10-slot metadata block; context token sits in the last slot (2.1-era layout).
        return [self.cid, self.rid, self.rcid, None, None, None, None, None, None,
                self.context]

    def to_dict(self) -> dict[str, str]:
        return {"cid": self.cid, "rid": self.rid, "rcid": self.rcid, "context": self.context}

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> ThreadState:
        d = d or {}
        return cls(d.get("cid", ""), d.get("rid", ""), d.get("rcid", ""), d.get("context", ""))


@dataclass(slots=True)
class ParsedReply:
    text: str = ""
    thread: ThreadState = field(default_factory=ThreadState)
    error_code: int | None = None
    image_urls: list[str] = field(default_factory=list)
    frames: int = 0


def build_generate_form(prompt: str, at_token: str, thread: ThreadState | None,
                        language: str = "en", file_refs: list[Any] | None = None,
                        model_number: int | None = None) -> dict[str, str]:
    """Form body for StreamGenerate. Minimal on purpose: the fewer slots we set, the
    fewer can drift (the old repo's hand-built 69-slot payload broke silently at 81)."""
    message = [prompt, 0, None, file_refs or None, None, None, 0]
    inner: list[Any] = [message, [language], thread.metadata() if thread and thread.cid
                        else None]
    if model_number is not None:
        # The web client also carries the model number in inner[79]; without it the
        # default-number model (3.8 Flash, number 1) hung while others answered (2026-11-05).
        inner += [None] * (79 - len(inner)) + [model_number]
    return {"f.req": json.dumps([None, json.dumps(inner)]), "at": at_token}


def _at(obj: Any, *path: int) -> Any:
    for i in path:
        if not isinstance(obj, list) or i >= len(obj):
            return None
        obj = obj[i]
    return obj


@_guard
def iter_frames(raw: str) -> list[list[Any]]:
    """Split a (possibly partial) response into its JSON frames, tolerating the
    length-prefix lines and the XSSI guard."""
    body = raw.removeprefix(")]}'")
    frames: list[list[Any]] = []
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("["):
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue  # partial frame while streaming; the next read completes it
        if isinstance(value, list):
            frames.append(value)
    return frames


@_guard
def parse_reply(raw: str, previous: ThreadState | None = None) -> ParsedReply:
    """Fold every frame into the final reply. Later frames carry the fuller text."""
    out = ParsedReply(thread=previous or ThreadState())
    cid, rid, rcid, context = (out.thread.cid, out.thread.rid, out.thread.rcid,
                               out.thread.context)
    for frame in iter_frames(raw):
        for part in frame:
            if not isinstance(part, list):
                continue
            code = _at(part, 5, 2, 0, 1, 0)
            if isinstance(code, int):
                out.error_code = code
            if _at(part, 0) != "wrb.fr" or not isinstance(_at(part, 2), str):
                continue
            try:
                body = json.loads(part[2])
            except json.JSONDecodeError:
                continue
            out.frames += 1
            cid = _at(body, 1, 0) or cid
            rid = _at(body, 1, 1) or rid
            if isinstance(_at(body, 25), str):
                context = body[25]
            cand = _at(body, 4, 0)  # first candidate; a drifted slot is skipped, not fatal
            if isinstance(cand, list):
                rcid = _at(cand, 0) or rcid
                text = _at(cand, 22, 0) or _at(cand, 1, 0)
                if isinstance(text, str) and len(text) >= len(out.text):
                    out.text = text
                out.image_urls = _image_urls(cand) or out.image_urls
    out.thread = ThreadState(cid or "", rid or "", rcid or "", context or "")
    out.text = _GEMINI_PLACEHOLDER.sub("", _GEMINI_CITE.sub("", out.text)).strip()
    return out


def _image_urls(cand: Any) -> list[str]:
    """Generated images live in candidate[12][7][0][*][0][3][3] (best effort; drifts)."""
    urls: list[str] = []
    for img in _at(cand, 12, 7, 0) or []:
        url = _at(img, 0, 3, 3)
        if isinstance(url, str) and url.startswith("http"):
            urls.append(url)
    return urls


# ---- batchexecute RPCs (catalog, quota, gems, ...) -----------------------------------

BATCH_PATH = "/_/BardChatUi/data/batchexecute"
RPC_USER_STATUS = "otAQ7b"
# The web client sends these on batchexecute; without them MaZiqc (list chats) is rejected
# with status [7] (observed 2026-11-06). Knowledge from gemini_webapi.
BATCH_HEADERS = {
    "x-goog-ext-525001261-jspb": "[1,null,null,null,null,null,null,null,[4,5,6,8],null,null,"
                                 "null,null,null,null,null]",
    "x-goog-ext-73010989-jspb": "[0]",
}  # body[15] models, [16] tier flags, [17] capability flags


def build_batch_form(rpcid: str, payload: str, at_token: str) -> dict[str, str]:
    return {"f.req": json.dumps([[[rpcid, payload, None, "generic"]]]), "at": at_token}


@_guard
def parse_batch(raw: str, rpcid: str) -> Any:
    """Decoded body of the first `wrb.fr` part answering `rpcid`, or None."""
    for frame in iter_frames(raw):
        for part in frame:
            if isinstance(part, list) and _at(part, 0) == "wrb.fr" and _at(part, 1) == rpcid \
                    and isinstance(_at(part, 2), str):
                try:
                    return json.loads(part[2])
                except json.JSONDecodeError:
                    return None
    return None


@dataclass(frozen=True, slots=True)
class GeminiModel:
    id: str
    label: str
    description: str
    number: int  # goes into the model header and inner[79]


@_guard
def account_capacity(body: Any) -> tuple[int, int]:
    """(capacity, capacity_field) for the model header, from account flags (knowledge from
    gemini_webapi; 21/22 tier -> field 13, 115 cap -> 4, 16 tier|106 cap -> 3,
    8 tier|19 cap -> 2, else 1)."""
    tiers = _at(body, 16) or []
    caps = _at(body, 17) or []
    if 21 in tiers:
        return 1, 13
    if 22 in tiers:
        return 2, 13
    if 115 in caps:
        return 4, 12
    if 16 in tiers or 106 in caps:
        return 3, 12
    return (2, 12) if 8 in tiers or 19 in caps else (1, 12)


@_guard
def parse_user_status(body: Any) -> tuple[str, list[GeminiModel]]:
    """(plan, models) from the GET_USER_STATUS RPC."""
    capacity, _ = account_capacity(body)
    plan = {4: "plus", 3: "pro", 2: "pro"}.get(capacity, "free")
    models = []
    for m in _at(body, 15) or []:
        if not isinstance(m, list) or not _at(m, 0):
            continue
        label = _at(m, 11) or _at(m, 19) or _at(m, 1) or _at(m, 0)
        desc = _at(m, 12) or _at(m, 2) or ""
        number = _at(m, 17) if isinstance(_at(m, 17), int) else (
            _at(m, 9) if isinstance(_at(m, 9), int) else 1)
        models.append(GeminiModel(str(_at(m, 0)), str(label), str(desc), number))
    return plan, models


def model_headers(model_id: str, number: int, capacity: int, field: int) -> dict[str, str]:
    tail = f"null,{capacity}" if field == 13 else str(capacity)
    return {
        "x-goog-ext-525001261-jspb": (f'[1,null,null,null,"{model_id}",null,null,0,'
                                      f"[4,5,6,8],null,null,{tail},null,null,{number}]"),
        "x-goog-ext-73010989-jspb": "[0]",
        "x-goog-ext-73010990-jspb": "[0,0,0]",
    }


# ---- history (knowledge from gemini_webapi: MaZiqc list, hNvQHb turns) ---------------

RPC_LIST_CHATS = "MaZiqc"
RPC_CHAT_TURNS = "hNvQHb"


def list_chats_payload(limit: int, pinned: bool) -> str:
    return json.dumps([limit, None, [1 if pinned else 0, None, 1]])


@_guard
def parse_chat_list(body: Any) -> list[tuple[str, str, float]]:
    """[(cid, title, epoch_seconds)] from a MaZiqc answer (body[2])."""
    out = []
    for c in _at(body, 2) or []:
        cid = _at(c, 0)
        if not isinstance(cid, str) or not cid:
            continue
        ts = _at(c, 5)
        seconds = float(ts[0]) if isinstance(ts, list) and ts and isinstance(ts[0], int | float) \
            else 0.0
        out.append((cid, str(_at(c, 1) or "(untitled)"), seconds))
    return out


def chat_turns_payload(cid: str, limit: int = 50) -> str:
    return json.dumps([cid, limit, None, 1, [1], [4], None, 1])


@_guard
def parse_chat_turns(body: Any) -> list[tuple[str, str]]:
    """[(role, text)] oldest first from a hNvQHb answer (turns come newest first)."""
    out: list[tuple[str, str]] = []
    for turn in reversed(_at(body, 0) or []):
        user = _at(turn, 2, 0, 0)
        if isinstance(user, str) and user.strip():
            out.append(("user", user))
        cand = _at(turn, 3, 0, 0)
        answer = _at(cand, 22, 0) or _at(cand, 1, 0)
        if isinstance(answer, str) and answer.strip():
            out.append(("assistant", _GEMINI_PLACEHOLDER.sub("", _GEMINI_CITE.sub("", answer))))
    return out
