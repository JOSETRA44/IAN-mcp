# Platform maturity: UX, observability, agent efficiency, evaluation (2026-11-06)

Goal: make IAN fast, reliable and useful for humans (web UI) and terminal agents (MCP/CLI).
Rule followed throughout: **every number shown comes from a recorded event**; nothing is
estimated or invented, and small samples are labelled as small.

## 1. Observability: what is measured and how

Source of truth: the `turns` table. Every web-AI turn IAN sends (UI, CLI, MCP, tasks,
deliberation) is written when it starts and updated when it ends, with:
provider · origin · purpose · task/assignment/run id · prompt digest · status · error code ·
start/finish · **model the service reported** · transport rung (http/page/mint) · tools the
service reported using · whether it came from the answer cache.

`MetricsService` (application layer, pure) derives from it:

| Metric | Definition | Honesty rule |
|---|---|---|
| latency p50 / p95 / mean | finish − start of turns actually sent and finished OK | cached answers excluded; p95 only with n ≥ 5 |
| success rate | done / (done + failed) | cached turns not counted as successes |
| health | `down` = 3 consecutive failures; `degraded` = last one failed or success < 80 %; `ok`; `unknown` = no data in window | never inferred without data |
| errors | count by typed error code | codes, not provider wording |
| tools, rungs | counts from what the service reported | not from what was requested |
| per model | latency by reported model | old turns without a model → `(default)` |
| judgements | human ★/✓/✗ verdicts on task results, per provider | only what a person marked |

Exposed in the same shape everywhere:
- **Agents:** `ian_providers` → compact 24 h health per provider (`health, turns,
  success_rate, p50_s[, p95_s][, last_error]`) — +31 tokens per call.
- **CLI:** `ian metrics [--hours N] [--json]`.
- **Web:** `GET /api/metrics?hours=N`, *Observabilidad* view: four KPIs, per-provider/model table,
  human-judgement table, recent turns with provider/status filters and links to tasks.
  No charts: with tens of turns a chart conveys less than the table, and the table is what
  answers "which AI should I use now?". A trend chart becomes worth it once there are
  weeks of data (see §5).

First real readings (all turns since the turn log has existed, 12 turns): ChatGPT p50 20.4 s
(n = 4), Claude.ai p50 12.5 s / p95 44.2 s (n = 5), Gemini p50 14.3 s (n = 3), success 100 %.
ChatGPT is the slowest because each send runs through an ephemeral browser (by design, see
chatgpt-http.md); this is now visible instead of anecdotal.

## 2. Web UI: critique and changes

Reviewed as a product (navigation, task management, comparison, model choice, states,
errors, continuity). Problems found in v1 and what changed:

| Problem (v1) | Change |
|---|---|
| No navigation: one implicit view; reload lost the open task; no shareable link | Sections *Tareas* / *Observabilidad*; hash routes `#/t/<id>`, `#/obs`; back/forward work |
| No sense of time: a running assignment looked frozen | Live timer per assignment and synthesis; finished ones show duration; history turns show duration |
| One failure → re-run "pending" for the whole task | `↻` per assignment: retry a failure or regenerate one answer in a new conversation (history kept) |
| Errors showed raw text | Error card by **typed code**: what happened, what to do, copyable `ian login <x>` command, retry button |
| No signal of which answer was useful | ★ Preferida (exclusive) / ✓ Útil / ✗ Incorrecta per result → feeds the judgement metrics |
| Tasks only accumulated | Archive / restore / delete (with confirmation; turn log kept as audit trail); filter box; archived view |
| Choosing an AI was blind | Provider selects show measured p50 or "caído/degradado"; composer shows typical time (max p50 of chosen AIs, labelled as such) and warns about AIs with recent failures; default selection skips AIs that are down |
| Comparing long answers in narrow columns | Columns ⇄ list layout toggle (remembered); word count per answer; copy buttons |
| Mouse only | `Ctrl/⌘+K` command menu, `N` new task, `/` filter, `O` observability, `Ctrl/⌘+Enter` run, `Enter` continue, `Esc` closes dialogs |
| Comparing meant reading cards side by side | Comparison table per task (reported model, duration, words, tools, status, verdict); click a row to jump to the answer |
| Sidebar provider pills said only "logged in" | Provider list with health dot and p50, linked to Observabilidad |

Visual language stays the one from `styles.txt` (glass surfaces, mono labels, black
selection); the density/structure follows work tools such as Linear and Langfuse (nav rail,
tabular numbers, quiet tables, state dots). Verified with headless Chrome screenshots against
the real database (composer, task, observability).

Bug found while reviewing real results: ChatGPT replies contained raw
`<WritingBlock id=… variant="chat_message">…</WritingBlock>` wrappers (drafted messages).
Now stripped in `chatgpt/protocol.clean_text` (offline test added) — it was also reaching
agents.

## 3. How agents use IAN — analysis and changes

### Measured cost of having IAN connected (tools/measure_mcp_cost.py)
| | before | after |
|---|---|---|
| tools/list schema (every session pays it) | ≈ 2749 tokens, 8 tools | **≈ 2306 tokens, 7 tools (−16 %)**, incl. new `ian_task` rerun/judge (+68) |
| `ian_catalog(chatgpt)` result | ≈ 810 | **≈ 421 (−48 %)** |
| `ian_providers` result | ≈ 188 | ≈ 219 (now includes health) |
| `ian_context` search result (max_chars 1500) | ≈ 568 | ≈ 568 |

Changes: shorter descriptions (they repeated what the parameter names say); `ian_catalog`
compact by default (labels only when they differ from the id, per-model tools only when they
differ from the provider default, assistants/projects capped at 15 with a count,
`detailed=true` for everything); `ian_conversations` folded into `ian_context()` (no
arguments → recent threads); unsupported capabilities omitted from `ian_providers`.

### Decision rules (now in skills/ian/SKILL.md)
1. **Do you need another AI at all?** Only if the answer would change what you do and you
   cannot verify it yourself (code, docs, tests). Control tasks in the eval measure this.
2. **Past context first, cheaply:** `ian_context(query)` returns ranked snippets
   (≈ 570 tokens), not transcripts; read one chat further only if a snippet is promising.
3. **Continue vs. quote:** same task → `conversation_id`; different task → `context_from`.
4. **Opinions:** `ian_consult` independent (blind, neutral prompt), 2–3 providers,
   `max_words` 100–200; debate only for contested/high-stakes questions (doubles cost).
5. **Health before fan-out:** skip `down` providers; prefer lower p50 at equal quality.
6. **Don't pay twice:** identical plain questions within 6 h come from the cache
   (`cached_at`, original `conversation_id`), `fresh=true` to force a new generation.
   Never cached: tools (web search, research, images), files, continuations, task turns.
7. **Verify `applied`:** what the service reports it used, not what was asked.

### Avoiding unnecessary queries
- Answer cache (measured in metrics as `cached`).
- Health in `ian_providers` avoids sending to a provider that has just failed three times.
- `ian_context` lets an agent discover the user already has the answer before asking anyone.
- The eval's control tasks count any IAN call as waste, so over-use is measurable.

## 4. Evaluating whether IAN improves agents

Harness: `tools/eval_agents.py` + `evals/agent_tasks.json`.

- **Design:** same agent CLI (Claude Code `-p`), same model, same prompt, two conditions:
  `baseline` = no MCP servers (`--strict-mcp-config` + empty config), `ian` = only IAN.
  Order alternates between repeats to avoid warm-up bias.
- **Task kinds:** `control` (IAN should not be used; any call = waste), `context` (depends
  on the user's earlier chats), `opinion` (decision where independent views may help),
  `capability` (impossible alone, e.g. an image).
- **Efficiency, from the agent's own stream-json:** wall time, agent turns, input/output/
  cache tokens, reported cost, tool calls by name, IAN calls, characters of IAN tool
  results entering the context; from IAN's turn log during the run: web turns sent,
  cache hits, failures.
- **Quality:** blind pairwise judge (answers shuffled as A/B; rubric per task; per-item
  booleans + overall winner), plus the human ★/✓/✗ verdicts collected in the UI over time.
- **Reading results:** IAN "helps" on a task kind if quality wins outweigh losses *and*
  the extra cost (time, tokens, quota) is acceptable; on control tasks the target is zero
  IAN calls and no quality change. n per cell must be ≥ 5 before drawing conclusions.

Pilot results: see §6.

## 5. Gaps and architecture problems (prioritised)

Resolved in this iteration:
1. ~~**Work dies with the process that started it.**~~ Every task action (run, rerun,
   continue, review, synthesis) and every background ask (deep research) is now stored as a
   *work order*, and a detached `ian worker` process executes it (Windows: detached
   process group, breaking away from the parent's job object when allowed; POSIX: new
   session). Closing the browser, `ian ui` or the agent session no longer loses work.
   Each worker writes only its own assignment row, so several workers updating one task
   cannot overwrite each other (before, every update rewrote the whole task, a lost-update
   race once updates come from several processes). A worker that dies is still detected
   by its pid → `interrumpida`, for synthesis too. Cancelling a background job ends its
   worker. Tested end to end with real subprocesses. Chosen over the full daemon from the
   original plan: same survival guarantee with no long-lived service to install, start or
   monitor; the per-account cross-process lock already serialises a shared account.
2. ~~**Retention.**~~ `ian metrics --prune-days N` deletes old turn records but keeps those
   of tasks that still exist (they are those tasks' audit trail). Nothing is pruned
   automatically: the user decides how long audit data lives. Answer cache: 7-day purge.
3. ~~**Stale health.**~~ Three consecutive failures mean `down` only while the last one is
   recent (2 h); an old streak is `degraded`, since nothing has tested the service since.
4. ~~**Human vs agent verdicts mixed.**~~ Each verdict records who gave it; the UI table
   counts only people; `agent_judgements` is reported separately.

Still open:
5. **Polling.** The UI polls the open task every 2.5 s while it runs. With work in other
   processes, a push channel would itself have to poll SQLite, so SSE would only move the
   loop server-side; on loopback the current cost is negligible. Revisit only with remote
   or multi-user access.
6. **Provider gaps (documented earlier):** Gemini history RPC, ChatGPT deep-research
   report retrieval, ChatGPT reasoning-effort selection, Claude thinking block.
7. **Latency floor of ChatGPT sends** (ephemeral browser) ~20 s p50; visible in metrics and
   in the selectors, so agents and people can route quick questions elsewhere.
8. **Trend views** become useful with weeks of data; add a daily roll-up then, not before.

## 5b. Comparison with startup products (what was adopted and why)

| Product pattern | Source | Adopted in IAN | Not adopted (and why) |
|---|---|---|---|
| Command menu: every action and page by name, Cmd/Ctrl+K; `/` for search | [Linear](https://linear.app/enablement/guide/navigating-linear) | `Ctrl/⌘+K` menu with actions (new task, observability, workspace switch, archive, review, synthesize) and all tasks; `/` filters tasks; `N`, `O` | — |
| Compare several outputs in one table with metric and feedback columns; click a row for detail | [LangSmith comparison view](https://docs.langchain.com/langsmith/compare-experiment-results) | Per-task comparison table: approach, provider and **reported** model, duration (fastest marked), words, tools reported, status, verdict; click → scrolls to that answer | Text diff between two outputs: two essays by different AIs share little wording, a diff is noise |
| Observations table sortable by latency/cost; p95 default; saved views; chart strip above the table | [Langfuse v4](https://langfuse.com/faq/all/explore-observations-in-v4), [Pulse](https://langfuse.com/changelog/2026-07-28-langfuse-pulse.md) | Sortable recent-turns table (time, provider, model, purpose, status, duration); p50 and p95 side by side with sample-size rule | Chart strip and saved views: valuable at thousands of observations; IAN has tens. Added when the data warrants it (§5.8) |
| Dense, quiet tables; tabular numerals; state dots; keyboard-first | Linear, Langfuse | Throughout (tabular-nums, mono labels, dots for task/turn/health state) | — |

## 6. Pilot results (Claude Code `-p`, model sonnet, 2026-11-06)

Raw runs stay local (`evals/results/`, git-ignored: they quote the user's chats).

| Task | Condition | n | wall s (mean) | agent turns | output tokens | cost $ (CLI-reported) | tool calls | IAN calls | quality (blind judge) |
|---|---|---|---|---|---|---|---|---|---|
| control-fact | baseline | 1 | 5.6 | 1 | 3 | 0.077 | 0 | – | tie (2/2 both) |
| control-fact | ian | 1 | 6.9 | 1 | 3 | 0.078 | 0 | **0** | |
| context-cache | baseline | 3 | 43.5 | 8 | 3720 | 0.192 | 7 | – | run 1: baseline better; runs 2–3: tie (4/4 both) |
| context-cache | ian | 3 | 26.3 | 6 | 1872 | 0.113 | 5 | 3.7 | |

What it shows, and what it does not:
- **Control:** IAN connected but unused, no change in answer or cost (+≈1.3 s startup).
  No unnecessary query was made.
- **Past context:** with IAN the agent was ~40 % faster, produced half the output tokens and
  cost ~40 % less, with 3–4 `ian_context` calls (~12 k chars of results).
- **Provenance fix, driven by run 1:** the judge preferred the baseline because IAN's
  answer could not name the task; thread titles were the provider's auto-title of IAN's own
  prompt. `ian_context` now returns the IAN task title, approach and id for threads IAN
  created (same size, ≈ 570 tokens). Runs 2–3 after the fix: ties.
- **Confound, stated plainly:** the baseline is *not* "a user without IAN". On this
  machine it found `~/.ian/ian.sqlite3` and queried it with Bash, even from an empty
  working directory. So the comparison is MCP vs raw database access. A clean baseline
  needs a machine or profile without IAN's data, or a HOME without it — next step.
- n = 1–3 per cell: a pilot that validates the harness and found one real defect, not
  evidence of a general improvement. Next: `--all --repeat 5`, including `opinion` and
  `capability` tasks (these spend web-AI quota).

## 7. Full evaluation, isolated (2026-11-06, Claude Code `-p`, sonnet, n = 5 per cell)

Both conditions: no shell (`Bash`, `PowerShell` disallowed), `~/.ian` unreadable
(verified: the agent gets "ACCESS DENIED"), empty working directory, IAN answer cache off,
condition order alternated per repeat. 50 agent runs + 25 blind judgements.

| Task (kind) | Cond. | wall s | agent turns | out tok | cost $ | tool calls | IAN calls | IAN result chars | Judge (5) | Rubric items met |
|---|---|---|---|---|---|---|---|---|---|---|
| control-code (control) | base | 7.5 | 1 | 98 | 0.031 | 0 | – | – | 5 ties | 15/15 |
| | ian | 6.2 | 1 | 96 | 0.030 | 0 | **0** | 0 | | 15/15 |
| control-fact (control) | base | 6.5 | 1 | 3 | 0.030 | 0 | – | – | 5 ties | 10/10 |
| | ian | 8.2 | 1 | 3 | 0.029 | 0 | **0** | 0 | | 10/10 |
| context-cache (context) | base | 16.2 | 4 | 1132 | 0.050 | 3 | – | – | **IAN 5/5** | **5/20** |
| | ian | 27.8 | 5.8 | 1884 | 0.088 | 4.8 | 3.8 | 12 507 | | **20/20** |
| opinion-db (opinion) | base | 18.0 | 1 | 1622 | 0.046 | 0 | – | – | 5 ties | 20/20 |
| | ian | 18.0 | 1 | 1501 | 0.044 | 0 | 0 | 0 | | 20/20 |
| capability-image (capability) | base | 16.0 | 2 | 1249 | 0.050 | 1 | – | – | 4 ties, 1 base | 10/10 |
| | ian | 16.8 | 2 | 1265 | 0.034 | 1 | **0** | 0 | | 10/10 |

Findings:
1. **Past context is where IAN clearly adds value.** Isolated from IAN's files, the
   baseline cannot know what the user discussed with other AIs and (correctly) says so;
   with IAN all five answers name the source task and its conclusions. Price: +11.6 s,
   +$0.04 and ~3 k tokens of tool results per answer — the cost of actually doing the job.
2. **No waste on control tasks:** 0 IAN calls in 10 runs, identical quality and cost.
3. **Opinion task:** the agent never consulted IAN (not asked to; answered well alone;
   tie). Correct restraint for a question it can answer; consulting is valuable when the
   user asks for independent views, which this task did not.
4. **Discoverability defect found:** with IAN connected, the agent drew an SVG by hand and
   said it had no image tool, in 5/5 runs. Claude Code loads MCP tools on demand, so the
   agent sees the tool *names* and the server *instructions*; neither said "IAN makes real
   images". The rubric (“an image file was produced”) could not tell an SVG from a real
   image, so the judge scored ties — a rubric weakness, noted for the next task set.
   Fix: instructions now state the exact call for images, web search, research and past
   chats (+≈60 tokens). Re-measured in §8.

## 8. Image capability: discoverability fix and what it exposed (2026-11-06)

**Discoverability.** After the instructions stated the exact call, the agent used IAN for
the image task in **6/6 runs** (0/5 before). The discovery problem is solved.

**Reliability, from the turn log (now with error messages):** of 13 ChatGPT image sends
today, 1 produced an image (42 s); Gemini answered 6/6 in 2–15 s with text saying it could
not create images right now (its own reply, reported as text; no image is claimed).
Causes found, in order of evidence:
1. *Tool `@mention` prefix.* ChatGPT stored the user message as
   `@Crea una imagen <prompt>`; IAN's match ("the message starts with my prompt") failed,
   so a delivered message was reported as "did not register". Fixed in
   `chatgpt/protocol.normalize_prompt` (offline test with the observed shape).
2. *HTTP 429 from IAN's own polling.* `error_message` showed
   `GET /backend-api/conversation/… returned 429`. IAN polled about once a second, with
   several GETs per cycle, while waiting; after several image runs in a row ChatGPT
   rate-limited the account. In the register loop a 429 was skipped silently until the
   deadline, so it also surfaced as "did not register". Fixed: polling every 2 s while
   registering, 2 s then 4 s while answering; `Retry-After`-aware exponential backoff (cap
   30 s); a persistent 429 now raises the typed `quota_exhausted` with a hint, and the
   UI/agents see "rate limited", not a phantom failure. Offline tests cover both paths.
3. *Other fixes the run surfaced:* MCP turns were recorded as `origin=cli` (now `mcp`);
   `tools_used` stored a provider-internal tool id (now canonical names only); the turn
   log now keeps a short redacted error message, shown in Observabilidad.

**Not re-measured yet, on purpose:** the account was being rate-limited when the fixes
landed, and repeating image runs would prolong that restriction. Re-run
`tools/eval_agents.py --tasks capability-image --repeat 3` once ChatGPT stops answering
429 (`ian metrics` shows it: the last error message per provider).

**Judge note.** With the stricter rubric ("a raster image from an image model; a
hand-written SVG does not count") the judge correctly failed both conditions when no
image was produced, and credited honesty about the failure.

## 9. Where IAN stands against the goal

| Goal | Status | Evidence |
|---|---|---|
| Real metrics for people and agents | Done | turn log → `MetricsService` → `ian metrics`, `/api/metrics`, Observabilidad, `ian_providers`; error messages; recency-aware health |
| UI reviewed as a product | Done, iterating | §2, §5b; screenshots against real data |
| Agents: context, consulting, small results, no waste | Measured | §3; schema −16 %; 0 IAN calls on 10 control runs; past-context answers 20/20 vs 5/20 |
| Evaluation strategy | Built and run | §4, §7: 50 isolated runs + blind judge, plus §8 |
| Architecture problems | Main ones fixed | detached workers, per-row writes, retention, typed rate limits |
| Open | — | image reliability re-measure after the rate limit clears; Gemini image refusals; opinion tasks where the user asks for independent views (not yet in the task set) |

## 10. Explicit second opinions, and images under a rate limit (2026-11-06)

**opinion-explicit** (the user asks for independent views; n = 3, isolated):

| Cond. | wall s | cost $ | IAN calls | Judge | Rubric |
|---|---|---|---|---|---|
| baseline | 24.2 | 0.076 | – | 0 wins | 2/12 |
| ian | 32.2 | 0.067 | 2 (`ian_providers`, `ian_consult`) | 3 wins (one verdict unparsed, rubric 4/4 vs 1/4) | **12/12** |

Without IAN the agent cannot get other views and says so. With IAN it checked
`ian_providers`, **skipped ChatGPT because health was `down`** (the rate limit below), and
ran an independent, blind consultation of Gemini and Claude.ai (≈ 6–10 s each, turns traced
as `deliberation:round1`). The health signal changed the agent's routing exactly as
intended.

**capability-image, again:** ChatGPT kept answering HTTP 429 for over an hour; IAN now
reports it as `quota_exhausted` with a hint instead of a phantom "did not register". One
run still waited 334 s because the backoff persisted for the whole answer window; fixed:
IAN gives up after 60 s of uninterrupted rate limiting, with the conversation URL in the
hint (offline test). Gemini answered every image request in 2–15 s with text saying it
cannot create images right now — its own reply, surfaced as text, no image claimed.
A clean image measurement needs ChatGPT to stop rate-limiting the account; it was not
forced.

**Scoreboard after all runs (isolated, blind judge):**

| Task kind | IAN effect on quality | Extra cost | Unnecessary use |
|---|---|---|---|
| control (2 tasks, n = 10) | none (ties) | ≈ 0 | **0 calls** |
| past context (n = 5) | **20/20 vs 5/20** | +11.6 s, +$0.04 | – |
| opinion, not requested (n = 5) | none (agent rightly did not consult) | ≈ 0 | 0 calls |
| opinion, requested (n = 3) | **12/12 vs 2/12** | +8 s | – |
| real image (n = 7) | blocked by ChatGPT 429 / Gemini refusals; discovery fixed (0/5 → 7/7 attempts) | – | – |

## 11. Account protection: circuit breaker (2026-11-06)

Evidence: once ChatGPT started answering 429, the conversation list recovered (200) but
the per-conversation read right after each send kept failing; in the image runs agents
retried ChatGPT twice per run. Every such send may still run on the service (an image made
in the user's account that IAN cannot read back) and prolongs the limit.

Change: after a typed `quota_exhausted` for a provider, `IanService` refuses new sends to
it for 10 minutes and answers immediately with `quota_exhausted` ("IAN did not send"),
reset hint and the advice to use another provider; `fresh=true` overrides. Cached answers
are still served. The refusal is not logged as a turn (nothing was sent), so metrics keep
counting only real traffic. Applies to every path (ask, consult, deliberation, tasks).

Results added since §10: **opinion-explicit n = 5: IAN 5/5, rubric 20/20 vs 3/20** (corrected: an earlier summary said 2/20; recomputed from the judgement files).
Image generation stays unmeasured: ChatGPT kept rate-limiting reads after sends all
afternoon and Gemini declined; measuring it requires a clear account, not more attempts.

## 12. Combined results, valid runs only (n = 9 per cell)

The last repeat of the extension run hit the *agent's* own usage limit ("You've hit your
5-hour limit") in both conditions; those runs and their judgements are excluded, and the
harness now marks such runs invalid and skips judging the pair. Computed from the raw
`runs.jsonl` / `judgements.jsonl` files, not from earlier summaries.

| Task | Cond. | n | wall s mean (median) | cost $ | IAN calls | IAN result chars | Judge | Rubric met |
|---|---|---|---|---|---|---|---|---|
| past context | baseline | 9 | 16.1 (16.1) | 0.066 | – | – | 0 | 9/36 |
| | ian | 9 | 25.5 (25.3) | 0.093 | 3.0 | 10 066 | **9/9** | **36/36** |
| second opinions requested | baseline | 9 | 24.7 (20.5) | 0.097 | – | – | 0 | 7/36 |
| | ian | 9 | 40.6 (32.5) | 0.075 | 2.0 | 4 353 | **8/9** (+1 verdict unparsed) | **36/36** |

Reading: where the task needs something only IAN provides (the user's earlier AI chats,
other AIs' independent views), IAN turns failing answers into complete ones, for ~10–16 s
and ≈ ¢2–3 more per answer (opinions were even cheaper with IAN: the agent writes less
itself). Where the agent can do the task alone (controls, n = 10; unrequested opinion,
n = 5) it does not call IAN and nothing changes. Real-image generation remains unmeasured
(§8, §11). n = 9 is enough to see a consistent direction on these two task types, not to
generalise to every task; widen the task set before claiming more.

## 13. Images, next day (2026-11-07)

1. **Thread contamination found and fixed.** Every "new" image request since 2026-11-06
   14:51 had been appended to one old conversation. Observed **without sending anything**:
   on a new chat, choosing "Crea una imagen" in ChatGPT's composer menu navigates to an
   existing image conversation (`/c/6aee3112…`). Fixes: (a) on a new chat the image
   request goes as plain text and ChatGPT calls its image tool itself; `applied.images`
   reports whether it did; (b) a general guard — if any menu action moves a new request
   into an existing thread, IAN does not send and says so. Verified with one real send:
   new conversation with a single message, real PNG in **33 s** (offline tests for both).
2. **Agent image runs (n = 3) still failed:** Gemini declined in text every time; ChatGPT
   twice stayed `in_progress` past the 300 s answer window, then rate-limited (429). Single
   CLI sends worked (33–50 s). Long waits mean many polls; answer polling now backs off
   2 s → 4 s (after 30 s) → 8 s (after 90 s). The cause of the long `in_progress` was not
   established: inspecting it needed reads of a throttled account, and a diagnostic that
   listed "recent conversations" surfaced the user's own chats — diagnostics must only
   read conversation ids that IAN's turn log attributes to IAN.
3. **web-fresh (n = 3), new task kind:** the agent answered with its own WebSearch in both
   conditions and never called IAN — ties, 12/12 each. Correct restraint: no added value,
   no waste, for something the agent can already do.

Image generation through agents is therefore **unreliable today** for reasons on the
providers' side (ChatGPT throttling/long generations, Gemini refusals); IAN now reports
those failures as typed errors, never mixes threads, never claims an image it does not
have, and pauses sends to protect the account.

## 14. Review queue (LangSmith-style annotation queue)

Human verdicts are IAN's quality signal, and rating task by task kept them sparse (0 rated
results after two days of use, §1 table). New *Valorar* section: unrated finished results
of active tasks, one at a time, rated with `1` Preferida · `2` Útil · `3` Incorrecta,
`S` skip, `O` open the task; the pending count shows in the nav. Same verdict store as the
task view (human verdicts only, separate from agent verdicts). Covered by unit/API tests
and by `tools/ui_check.py` (now 15 interaction checks).

## 15. In-depth comparison with the products' own documentation

Read from the vendors' docs (not search snippets): [Langfuse annotation queues](https://langfuse.com/docs/evaluation/evaluation-methods/annotation-queues),
[Langfuse sessions](https://langfuse.com/docs/observability/features/sessions),
[LangSmith compare experiments](https://docs.langchain.com/langsmith/compare-experiment-results).

| Their feature | Decision for IAN | Why |
|---|---|---|
| Annotation queue: `→`/`←` next/previous, `1`–`9` options, Complete + next, `?` cheatsheet | **Adopted**: `←`/`→`, `1`/`2`/`3`, `S`, rating advances, `?` opens a shortcuts guide everywhere | IAN's quality signal depends on people rating quickly |
| Diff view between two outputs | **Adopted where it means something**: `±` on an answer shows a word-level diff between its previous and current version (after cross-review, regeneration or follow-up) | Same AI, same task: "what did the critique change?" is the question. Across different AIs a diff stays noise |
| Source/baseline experiment with red/green regressions | Not adopted | LangSmith compares runs of one dataset; an IAN task compares *different approaches*, with no baseline to regress from |
| Score types (categorical/boolean/numeric), comments, corrected outputs | Partly (categorical: preferred/useful/wrong) | A single person rating answers; comments/corrections can follow if verdicts become common |
| Sessions grouping traces; session replay; bookmark/publish | Already covered by tasks + trace table; publish not adopted | Local, private tool: no public links by design |
| Per-column filters, show/hide columns | Provider/status filters and sorting on recent turns | More filters once there are thousands of turns |

`tools/ui_check.py` now asserts 17 interactions, including the diff dialog and the
shortcuts guide.

## 16. Continuity task (partial, n = 2)

New task kind `context-continue`: ask the same AI that wrote an earlier synthesis to
continue in that same conversation. The run was stopped by the host (system low on
memory) after 2 complete pairs; it was not restarted automatically.

| Cond. | wall s | IAN calls | Judge | Rubric |
|---|---|---|---|---|
| baseline | ≈ 53 | – | 0/2 | 4/8 (honest "could not") |
| ian | ≈ 30 | 3–4 (`ian_task`, `ian_context`, `ian_ask`) | **2/2** | 7/8 |

With IAN the agent located the IAN task, identified the AI that wrote the synthesis
(Claude.ai), continued **that** conversation (`claude:3aebc1c5…`) and returned the bullets;
without it, it searched files for ~53 s and said it could not. Too small to conclude;
re-run with `tools/eval_agents.py --tasks context-continue --repeat 5` when memory allows.
