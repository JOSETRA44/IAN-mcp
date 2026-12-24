"""Use cases. The only place that orchestrates adapters, vault, repo and policies.

Interfaces (MCP server, CLI, a future OpenAI-compatible HTTP API) call this class and
nothing below it, so every interface gets identical behaviour.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from ian.application.policies import (
    RATE_LIMIT_COOLDOWN_S,
    Recovery,
    cooldown_until,
    next_recovery,
)
from ian.application.ports import (
    AnswerCache,
    CatalogAdapter,
    ConversationRepo,
    CredentialVault,
    SessionMinter,
    TurnLog,
)
from ian.application.registry import ProviderRegistry
from ian.domain.errors import (
    CapabilityUnsupported,
    ConversationNotFound,
    IanError,
    NeedsMint,
    NotLoggedIn,
    QuotaExhausted,
    SessionStale,
    shape_errors_as_drift,
)
from ian.domain.models import (
    AskRequest,
    AskResult,
    Capability,
    Catalog,
    Conversation,
    Credentials,
    ProviderInfo,
    Rung,
    Trace,
    TurnRecord,
)

log = logging.getLogger(__name__)


@dataclass(slots=True)
class ConsultAnswer:
    provider: str
    result: AskResult | None
    error: dict[str, str | None] | None


class IanService:
    def __init__(
        self,
        registry: ProviderRegistry,
        vault: CredentialVault,
        conversations: ConversationRepo,
        minter: SessionMinter | None = None,
        on_answer: list[Callable[[AskRequest, AskResult], None]] | None = None,
        turn_log: TurnLog | None = None,
        answer_cache: AnswerCache | None = None,
        cache_ttl_s: float = 6 * 3600,
    ):
        self.registry = registry
        self.vault = vault
        self.conversations = conversations
        self.minter = minter
        # Observers notified after every successful turn (e.g. the context layer's local
        # capture). Failures in an observer never affect the answer.
        self.on_answer: list[Callable[[AskRequest, AskResult], None]] = list(on_answer or [])
        self.turn_log = turn_log
        self.answer_cache = answer_cache
        self.cache_ttl_s = cache_ttl_s
        # One in-flight turn per account: web sessions are single-user, and parallel
        # turns on one account starve each other (gemini-web-api devlog, media lock).
        self._locks: defaultdict[tuple[str, str], asyncio.Lock] = defaultdict(asyncio.Lock)

    # ---- queries -------------------------------------------------------------------

    def providers(self) -> list[ProviderInfo]:
        return [a.info for a in self.registry.all()]

    async def provider_status(self, provider: str, account: str = "default") -> dict:
        adapter = self.registry.get(provider)
        status: dict = {"provider": provider, "account": account}
        async with self.vault.lock(provider, account):
            creds = self.vault.load(provider, account)
            if creds is None:
                status |= {"session": "missing", "hint": f"Run `ian login {provider}`."}
                return status
            try:
                with shape_errors_as_drift(adapter.info.id, "check_session"):
                    detail = await adapter.check_session(creds)
                status |= {"session": "fresh", "detail": detail}
            except IanError as exc:
                status |= {"session": exc.code, "detail": exc.message, "hint": exc.hint}
            finally:
                self.vault.save(creds)  # check_session may have refreshed tokens in place
        status["minted_by"] = creds.minted_by
        status["owner"] = creds.owner
        return status

    async def catalog(self, provider: str, account: str = "default") -> Catalog:
        """What this account can use right now (models, reasoning, tools, assistants...)."""
        adapter = self.registry.get(provider)
        if not isinstance(adapter, CatalogAdapter):
            raise CapabilityUnsupported(f"{adapter.info.name} has no live catalog yet.",
                                        provider=provider)
        async with (self._locks[(provider, account)], self.vault.lock(provider, account)):
            creds = self._creds(adapter.info, account)
            try:
                with shape_errors_as_drift(adapter.info.id, "catalog"):
                    return await adapter.catalog(creds)
            finally:
                self.vault.save(creds)

    def list_conversations(self, provider: str | None = None, limit: int = 20):
        return self.conversations.list(provider, limit)

    # ---- commands ------------------------------------------------------------------

    async def ask(self, request: AskRequest) -> AskResult:
        adapter = self.registry.get(request.provider)
        info = adapter.info
        accepted = getattr(adapter, "ACCEPTS", frozenset())
        rejected = sorted(k for k in request.options() if k not in accepted)
        if rejected:
            raise CapabilityUnsupported(
                f"{info.name} does not accept option(s) {', '.join(rejected)} in IAN yet.",
                hint=f"Accepted by {info.name}: {', '.join(sorted(accepted)) or 'none'}. "
                     "See ian_catalog for valid values.", provider=info.id)
        if request.files and not info.supports(Capability.FILES):
            raise CapabilityUnsupported(
                f"{info.name} does not support file attachments in IAN yet.",
                hint=self._suggest(Capability.FILES), provider=info.id)

        conversation = None
        if request.conversation_id:
            conversation = self.conversations.get(request.conversation_id)
            if conversation is None or conversation.provider != info.id:
                raise ConversationNotFound(
                    f"No {info.id} conversation '{request.conversation_id}'.",
                    hint="Omit conversation_id to start a new one, or list recent "
                         "ones with ian_context().", provider=info.id)

        key = self._cache_key(info.id, request)
        if key and self.answer_cache is not None:
            hit = self.answer_cache.get(key, self.cache_ttl_s)
            if hit is not None:
                return self._cached_result(info.id, request, *hit)
        self._circuit_check(info.id, request)
        record = self._turn_started(info.id, request)
        try:
            async with (self._locks[(info.id, request.account)],
                        self.vault.lock(info.id, request.account)):
                creds = self._creds(info, request.account)  # re-read inside the lock: another
                # process may have rotated the cookies since we last looked
                result, state = await self._with_recovery(adapter, request, creds,
                                                          conversation)
        except IanError as exc:
            self._turn_finished(record, None, exc.code, message=exc.message)
            raise
        except BaseException as exc:
            self._turn_finished(record, None, "internal", message=type(exc).__name__)
            raise
        self._turn_finished(record, result.conversation_id, None, result)
        # A turn that produced files (Gemini draws images from a plain prompt) is not
        # idempotent and its artifacts are not stored: a hit would drop the saved paths.
        if key and self.answer_cache is not None and not result.artifacts:
            self.answer_cache.put(key, info.id, {
                "text": result.text, "conversation_id": result.conversation_id,
                "url": result.url, "model": result.model, "applied": dict(result.applied)})

        self._remember(info, request, result, state, conversation)
        for observer in self.on_answer:
            try:
                observer(request, result)
            except Exception:  # never let bookkeeping break an answer
                log.warning("answer observer failed", exc_info=True)
        return result

    async def consult(self, providers: list[str], prompt: str,
                      origin: str = "cli") -> list[ConsultAnswer]:
        """Same prompt to several web AIs in parallel — a second (third...) opinion."""

        async def one(pid: str) -> ConsultAnswer:
            try:
                return ConsultAnswer(pid, await self.ask(AskRequest(
                    pid, prompt, trace=Trace(origin=origin))), None)
            except IanError as exc:
                return ConsultAnswer(pid, None, exc.to_dict())

        return list(await asyncio.gather(*(one(p) for p in providers)))

    # ---- internals -----------------------------------------------------------------

    # Circuit breaker: measured 2026-11-06, agents retried a rate-limited ChatGPT twice per
    # run, and every send may still run on the service (an image generated in the user's
    # account that IAN cannot read back) while prolonging the limit. After a typed
    # rate-limit/quota error, IAN refuses to send to that provider for a cool-down.
    def _circuit_check(self, provider: str, request: AskRequest) -> None:
        if self.turn_log is None or request.fresh:
            return
        now = time.time()
        until = cooldown_until(self.turn_log.turns_since(now - RATE_LIMIT_COOLDOWN_S),
                               provider, now)
        if until is not None:
            wait_s = int(until - now)
            raise QuotaExhausted(
                f"{provider} was rate-limiting this account recently; IAN did not send "
                "(protecting the account).",
                reset_hint=f"retry in ~{max(wait_s, 60) // 60} min",
                hint="Use another provider now (ian_providers shows health), or retry later. "
                     "fresh=true forces a send.", provider=provider)

    # Only plain questions are cacheable: no thread, no files, no tools (web search and
    # research are time-sensitive; images/files are not idempotent), no task/continuation.
    CACHEABLE_PURPOSES = frozenset({"ask", "deliberation:round1"})

    def _cache_key(self, provider: str, request: AskRequest) -> str | None:
        purpose = (request.trace or Trace()).purpose
        if (request.fresh or request.conversation_id or request.files or request.tools
                or purpose not in self.CACHEABLE_PURPOSES):
            return None
        parts = [provider, request.account, request.model or "", request.reasoning or "",
                 request.assistant or "", request.project or "", request.prompt]
        return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()

    def _cached_result(self, provider: str, request: AskRequest, data: dict,
                       created_at: float) -> AskResult:
        result = AskResult(provider=provider, text=data["text"],
                           conversation_id=data["conversation_id"], model=data.get("model"),
                           url=data.get("url"), applied=dict(data.get("applied") or {}),
                           elapsed_s=0.0, cached_at=created_at)
        record = self._turn_started(provider, request)
        if record is not None and self.turn_log is not None:
            record.cached = True
            record.model = result.model if isinstance(result.model, str) else None
        self._turn_finished(record, result.conversation_id, None, None)
        return result

    def _turn_started(self, provider: str, request: AskRequest) -> TurnRecord | None:
        if self.turn_log is None:
            return None
        trace = request.trace or Trace()
        record = TurnRecord(
            id=f"turn_{uuid.uuid4().hex[:12]}", provider=provider, origin=trace.origin,
            purpose=trace.purpose,
            prompt_digest=hashlib.sha256(request.prompt.encode()).hexdigest()[:16],
            prompt_head=" ".join(request.prompt.split())[:120], status="started",
            started_at=time.time(), conversation_id=request.conversation_id,
            task_id=trace.task_id, assignment_id=trace.assignment_id, run_id=trace.run_id)
        self.turn_log.start(record)
        return record

    def _turn_finished(self, record: TurnRecord | None, conversation_id: str | None,
                       error_code: str | None, result: AskResult | None = None,
                       message: str | None = None) -> None:
        if record is None or self.turn_log is None:
            return
        record.status = "failed" if error_code else "done"
        record.error_code = error_code
        if message:  # diagnosable later; never credentials (redacted), never long
            from ian.infrastructure.security.redact import redact

            record.error_message = redact(message)[:240]
        record.conversation_id = conversation_id or record.conversation_id
        record.finished_at = time.time()
        if result is not None:  # only what the service itself reported
            model = result.model or result.applied.get("model")
            record.model = model if isinstance(model, str) else None
            record.rung = result.rung.value
            # Canonical capability names only (provider-internal tool ids such as
            # "t2uay3k.sj1i4kz" stay in `applied.tool_calls`, not in metrics).
            canon = {"web_search": "web_search", "deep_research": "deep_research",
                     "images": "image_generation", "files": "files"}
            used = [canon[k] for k, v in result.applied.items() if k in canon and v]
            if result.artifacts and "image_generation" not in used:
                used.append("image_generation")
            record.tools_used = ",".join(dict.fromkeys(used)) or None
        self.turn_log.finish(record)

    def _creds(self, info: ProviderInfo, account: str) -> Credentials:
        creds = self.vault.load(info.id, account)
        if creds is None:
            raise NotLoggedIn(
                f"No {info.name} session for account '{account}'.",
                hint=f"Ask the user to run `ian login {info.id}` (one-time, interactive).",
                provider=info.id)
        return creds

    async def _with_recovery(self, adapter, request, creds, conversation):
        attempt, minted, rung = 0, False, Rung.HTTP
        while True:
            started = time.monotonic()
            try:
                with shape_errors_as_drift(adapter.info.id, "ask"):
                    result, state = await adapter.ask(request, creds, conversation)
                result.elapsed_s = round(time.monotonic() - started, 2)
                if rung is Rung.MINT:  # recovery path; otherwise keep what the adapter used
                    result.rung = rung
                return result, state
            except (SessionStale, NeedsMint) as exc:
                attempt += 1
                can_mint = self.minter is not None and self.minter.available(
                    creds.provider, creds.account) and creds.owner == "ian"
                action = next_recovery(exc, attempt, can_mint=can_mint, already_minted=minted)
                if action is Recovery.RAISE:
                    raise
                if action is Recovery.MINT:
                    assert self.minter is not None
                    creds = await self.minter.mint(adapter.info, creds)
                    minted, rung = True, Rung.MINT
                # RETRY: the adapter already refreshed tokens in place on the way out.
            finally:
                self.vault.save(creds)  # persist any rotation, even on failure

    def _remember(self, info, request, result, state, conversation) -> None:
        now = datetime.now(UTC)
        if conversation is None:
            conversation = Conversation(
                id=result.conversation_id, provider=info.id, account=request.account,
                title=request.prompt.strip().splitlines()[0][:80] if request.prompt.strip()
                else "(untitled)", state=state, created_at=now, updated_at=now)
        conversation.state = state
        conversation.updated_at = now
        conversation.turns += 1
        self.conversations.save(conversation)

    def _suggest(self, capability: Capability) -> str:
        able = [a.info.id for a in self.registry.all() if a.info.supports(capability)]
        return f"Providers with {capability.value}: {', '.join(able) or 'none yet'}."
