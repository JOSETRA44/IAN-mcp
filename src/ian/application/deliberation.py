"""Multi-model deliberation built to resist sycophancy and to stay cheap for the caller.

Why: asked "what do you think of my idea?", models tend to agree with the asker. Mitigations:
- neutral framing: the asker's own position is never forwarded; models are told to judge on
  the merits and to reject a wrong premise;
- independence: round 1 runs in separate, fresh conversations in parallel;
- forced dissent: every answer must state its strongest counterargument, a confidence and
  what would change its mind;
- optional debate: round 2 shows each model the OTHER answers anonymised ("Analyst A") in
  its own thread, asking it to criticise them and itself, then keep or revise;
- compact output: structured fields with a word cap, so the calling agent (which does the
  synthesis) spends little context. No extra "judge" call spends quota.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from ian.domain.errors import IanError
from ian.domain.models import AskRequest, Trace

ROUND1 = """You are one of several independent analysts asked the same question separately.
Judge it on the merits. Do not guess or adopt what the person asking believes or hopes; if
the question's premise is wrong, say so plainly. Answer in the language of the question.
Use exactly these labelled lines (at most {words} words in total):
ANSWER: <your position>
REASONS: <up to 3 short reasons, separated by ' | '>
COUNTERARGUMENT: <the strongest argument against your own answer>
CONFIDENCE: <0-100>
CHANGE_MY_MIND: <what evidence would make you change your answer>

Question:
{question}"""

ROUND2 = """Other analysts answered the same question independently (anonymised below).
Critically examine their answers AND your own. Point out concrete errors or weak
assumptions; do not agree just to converge. Then give your final position using the same
labelled lines plus one more:
REVISED: <yes|no> (did you change your answer?)
At most {words} words.

{peers}"""

_FIELDS = ("ANSWER", "REASONS", "COUNTERARGUMENT", "CONFIDENCE", "CHANGE_MY_MIND", "REVISED")
_LINE = re.compile(r"^\s*\**\s*(" + "|".join(_FIELDS) + r")\s*\**\s*:\s*(.*)$", re.I | re.M)


def parse_position(text: str) -> dict[str, Any]:
    """Labelled lines -> dict; unparsable answers keep a clipped raw text."""
    found: dict[str, Any] = {}
    matches = list(_LINE.finditer(text))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        # "**ANSWER:** x" puts the closing bold after the colon; drop markdown leftovers.
        value = (m.group(2) + text[m.end():end]).replace("**", "").strip().strip("*_ ")
        found[m.group(1).lower()] = " ".join(value.split())
    if "confidence" in found:
        num = re.search(r"\d{1,3}", found["confidence"])
        found["confidence"] = min(100, int(num.group())) if num else None
    if "reasons" in found:
        found["reasons"] = [r.strip(" -•") for r in re.split(r"\s*\|\s*|\s+-\s+",
                                                            found["reasons"]) if r.strip(" -•")]
    if "revised" in found:
        found["revised"] = found["revised"].lower().startswith(("y", "s"))  # yes / sí
    if "answer" not in found:
        found["raw"] = " ".join(text.split())[:600]
    return found


@dataclass(slots=True)
class Position:
    provider: str
    conversation_id: str | None
    round1: dict[str, Any] = field(default_factory=dict)
    round2: dict[str, Any] | None = None
    error: dict[str, Any] | None = None


class Deliberation:
    def __init__(self, service):  # IanService
        self.svc = service

    async def run(self, providers: list[str], question: str, *, debate: bool = False,
                  words: int = 160, context: str | None = None,
                  origin: str = "cli") -> list[Position]:
        body = f"{context}\n\n{question}" if context else question
        run_id = f"delib_{uuid.uuid4().hex[:10]}"
        trace1 = Trace(origin=origin, purpose="deliberation:round1", run_id=run_id)
        trace2 = Trace(origin=origin, purpose="deliberation:round2", run_id=run_id)
        prompt1 = ROUND1.format(words=words, question=body)

        async def first(pid: str) -> Position:
            try:
                r = await self.svc.ask(AskRequest(pid, prompt1, trace=trace1))
                return Position(pid, r.conversation_id, parse_position(r.text))
            except IanError as exc:
                return Position(pid, None, error=exc.to_dict())

        positions = list(await asyncio.gather(*(first(p) for p in providers)))
        ok = [p for p in positions if not p.error]
        if debate and len(ok) >= 2:
            labels = {p.provider: f"Analyst {chr(65 + i)}" for i, p in enumerate(ok)}

            async def second(me: Position) -> None:
                peers = "\n\n".join(
                    f"{labels[o.provider]}:\n" + "\n".join(
                        f"{k.upper()}: {v if not isinstance(v, list) else ' | '.join(v)}"
                        for k, v in o.round1.items() if k != "raw")
                    for o in ok if o is not me)
                try:
                    r = await self.svc.ask(AskRequest(me.provider, ROUND2.format(
                        words=words, peers=peers), conversation_id=me.conversation_id,
                        trace=trace2))
                    me.round2 = parse_position(r.text)
                except IanError as exc:
                    me.round2 = {"error": exc.to_dict()}

            await asyncio.gather(*(second(p) for p in ok))
        return positions


def summarize(positions: list[Position]) -> dict[str, Any]:
    """Cheap, model-free signals for the calling agent (it does the real synthesis)."""
    final = [(p.round2 if p.round2 and "error" not in p.round2 else p.round1)
             for p in positions if not p.error]
    confs: list[int] = [c for f in final if isinstance(c := f.get("confidence"), int)]
    return {"answered": len(final), "failed": [p.provider for p in positions if p.error],
            "revised": [p.provider for p in positions if p.round2 and p.round2.get("revised")],
            "confidence_range": [min(confs), max(confs)] if confs else None}
