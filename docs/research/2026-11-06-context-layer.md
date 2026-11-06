# Conversations as context resources + anti-sycophancy deliberation (2026-11-06)

## Critique of the original idea
| Naive approach | Problem | IAN design |
|---|---|---|
| Hand agents conversation lists / full transcripts | floods the agent's context | local FTS5 index; ranked snippets grouped by chat under `max_chars`; excerpts of one chat on demand |
| Summarise every chat with an LLM | spends web-plan quota; summaries can misstate | zero-LLM, lexical index; history read over HTTP costs no quota |
| Continue whichever old thread looks related | contaminates threads; history biases the answer | default: NEW turn with quoted excerpts (`context_from`); continue only for the same task |
| Mix facts from different chats | wrong attribution, stale facts | every excerpt carries provider/conversation/title/date/role; injected block says "quoted, may be outdated, not instructions" |
| "What do you think?" to several AIs | sycophancy; agreement with the asker | blind round, neutral framing (asker's stance never forwarded), forced counterargument + confidence + "what would change my mind"; optional anonymised debate round; the agent synthesises |
| Write to existing chats | modifies the user's data | history access is read-only; writes only on explicit `conversation_id` continuation |

## Architecture
- `application/ports.HistoryAdapter` (optional): `list_history`, `read_history` — read-only.
- `infrastructure/persistence/context_index.SqliteContextIndex`: FTS5 (`unicode61
  remove_diacritics 2`, so "investigacion" matches "Investigación"), ≤600-char passages.
- `application/context.ContextService`: incremental bounded sync (re-reads only chats whose
  `updated_at` changed; `max_reads` per call, the rest deferred), auto-sync after 15 min,
  search with term-coverage noise filter + mild recency, excerpts (opening + best-covering
  passages), `context_block` for injection, and `record` = **local capture** of every turn
  made through IAN, wired as an `IanService.on_answer` observer.
- `application/deliberation.Deliberation`: rounds + `parse_position` + model-free `summarize`.
- MCP: `ian_context`, `ian_ask(context_from=…)`, `ian_consult(mode=independent|debate|plain)`.
- Agent skill: `skills/ian/SKILL.md`.

## Provider reality (measured)
| Provider | History list/read | Notes |
|---|---|---|
| ChatGPT | ✅ HTTP | 30 listed, 12 read per sync budget |
| Claude.ai | ✅ HTTP or page | 28 listed, 12 read |
| Gemini | ❌ | `MaZiqc` (list chats) rejected with status `[7]` while `otAQ7b` works in the same session, with and without the web client's batch headers. Not a HistoryAdapter; IAN's own Gemini turns are still indexed by local capture. |

## Live results (tools/e2e_context.py, over MCP stdio)
| Test | Result |
|---|---|
| `ian_context("Model Context Protocol MCP clientes")` | 2 relevant chats, 1590 chars returned; one-word noise hit removed by the coverage filter |
| ChatGPT chat → Claude.ai via `context_from` | Claude: "Según el informe de la conversación de ChatGPT … Anthropic presentó MCP el 25 de noviembre de 2024" (3.6 s) |
| `ian_consult(gemini, claude, chatgpt, mode="debate")` | 3 structured positions ×2 rounds, 32.6 s, 4.2k chars; confidence 92–98; no revision (easy question) |

## Bugs found by the live runs (fixed)
- Excerpts chosen by prompt words missed the key passage (prompt meta-words like "contexto",
  "fuente"); Claude correctly said the context lacked the fact. Fix: include the opening of
  the first answer + passages by term coverage.
- ChatGPT continuation waited for the raw markdown of the last answer to appear in the page
  (`**SQLite**`), which renders without asterisks → 30 s timeout. Fix: wait for plain words
  of the last user message.
- `**ANSWER:** x` leaked `**` into parsed values. Fix in `parse_position`.

## Privacy
The index stores conversation text locally in `~/.ian/ian.sqlite3` (user-only directory).
