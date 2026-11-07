"""Does IAN make a terminal agent better or cheaper? A/B harness over real agent runs.

For each task in evals/agent_tasks.json it runs the same agent CLI twice:
  baseline: no MCP servers at all (--strict-mcp-config with an empty config);
  ian:      only the IAN MCP server.
Everything else (model, prompt, the agent's own tools) is identical.

Measured per run, from the agent's own stream-json events (never estimated):
  wall time, agent turns, input/output/cache tokens, cost reported by the CLI,
  tool calls by name, IAN calls, characters of IAN tool results (context cost),
  and from IAN's turn log during the run: web-AI turns sent, cache hits, failures.
Quality: a blind pairwise judge (answers shuffled as A/B, rubric from the task file)
decides per rubric item and overall. Control tasks score "waste" = any IAN call.

Usage:
  uv run python tools/eval_agents.py --tasks control-fact,context-cache [--model sonnet]
  uv run python tools/eval_agents.py --all --repeat 2
Output: evals/results/<timestamp>/runs.jsonl, judgements.jsonl, summary.md
Costs: every run spends the agent's plan; IAN runs spend web-AI quota too.
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "evals" / "agent_tasks.json"
sys.path.insert(0, str(ROOT / "src"))


# Both conditions get the same restrictions: no shell, and IAN's state folder is unreadable,
# so the baseline is "an agent without IAN" rather than "an agent reading IAN's database"
# (the first pilot's baseline grepped ~/.ian/ian.sqlite3 directly).
ISOLATION = ["--disallowedTools", "Bash", "PowerShell", "Read(~/.ian/**)", "Edit(~/.ian/**)"]


def mcp_config(path: Path, with_ian: bool, cache: bool = False) -> Path:
    # Answer cache off by default: repeats of the same prompt must not be served from cache,
    # or later repeats would measure the cache instead of the agent.
    env = {} if cache else {"IAN_CACHE_TTL_S": "0"}
    ian = {"command": sys.executable, "args": ["-m", "ian", "mcp"], "env": env}
    servers = {"ian": ian} if with_ian else {}
    path.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
    return path


def run_agent(prompt: str, config: Path, model: str | None, max_turns: int,
              timeout: int, workdir: Path, isolate: bool = True) -> dict:
    cmd = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose",
           "--strict-mcp-config", "--mcp-config", str(config), "--no-session-persistence",
           "--max-turns", str(max_turns), "--permission-mode", "bypassPermissions"]
    if isolate:
        cmd += ISOLATION
    if model:
        cmd += ["--model", model]
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              timeout=timeout, cwd=str(workdir))
        out, err = proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = "timeout"
    run: dict = {"wall_s": round(time.time() - t0, 1), "tool_calls": {}, "ian_calls": 0,
                 "ian_result_chars": 0, "answer": None, "error": None}
    ian_ids: set[str] = set()
    for line in out.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "assistant":
            for block in ev.get("message", {}).get("content", []):
                if block.get("type") == "tool_use":
                    name = block.get("name", "?")
                    run["tool_calls"][name] = run["tool_calls"].get(name, 0) + 1
                    if name.startswith("mcp__ian__"):
                        run["ian_calls"] += 1
                        ian_ids.add(block.get("id"))
        elif ev.get("type") == "user":
            for block in ev.get("message", {}).get("content", []):
                if block.get("type") == "tool_result" and block.get("tool_use_id") in ian_ids:
                    run["ian_result_chars"] += len(json.dumps(block.get("content"),
                                                              ensure_ascii=False))
        elif ev.get("type") == "result":
            u = ev.get("usage") or {}
            run |= {"answer": ev.get("result"), "num_turns": ev.get("num_turns"),
                    "duration_ms": ev.get("duration_ms"), "cost_usd": ev.get("total_cost_usd"),
                    "input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
                    "cache_read_tokens": u.get("cache_read_input_tokens"),
                    "cache_creation_tokens": u.get("cache_creation_input_tokens"),
                    "is_error": ev.get("is_error")}
    if run["answer"] is None:
        run["error"] = (err or "no result event")[-400:]
    elif run.get("is_error") or "usage_limit_reached" in out:
        # the AGENT failed (e.g. its own usage limit): not a measurement of IAN
        run["error"], run["invalid"] = f"agent error: {run['answer'][:160]}", True
    return run


def ian_turns_between(t0: float, t1: float) -> dict:
    from ian.container import workspace_repo

    rows = [t for t in workspace_repo().turns_since(t0) if t.started_at <= t1
            and t.origin == "mcp"]
    return {"web_turns": sum(1 for t in rows if not t.cached),
            "cache_hits": sum(1 for t in rows if t.cached),
            "failed": sum(1 for t in rows if t.status == "failed"),
            "providers": sorted({t.provider for t in rows})}


JUDGE = """You are grading two answers to the same task, blind. Judge only against the rubric.
Answer "A" and answer "B" were produced by different systems; you do not know which.

TASK:
{prompt}

RUBRIC (decide each item for each answer: true/false):
{rubric}

ANSWER A:
<<<
{a}
>>>

ANSWER B:
<<<
{b}
>>>

Reply with ONLY a JSON object:
{{"items": [{{"item": "...", "A": true|false, "B": true|false}}...],
  "overall": "A"|"B"|"tie", "reason": "<one sentence>"}}"""


def judge(task: dict, base: str, ian: str, model: str | None, config: Path) -> dict:
    flip = random.random() < 0.5
    a, b = (ian, base) if flip else (base, ian)
    prompt = JUDGE.format(prompt=task["prompt"], rubric="\n".join(f"- {r}" for r in task["rubric"]),
                          a=a or "(no answer)", b=b or "(no answer)")
    cmd = ["claude", "-p", prompt, "--output-format", "json", "--strict-mcp-config",
           "--mcp-config", str(config), "--no-session-persistence", "--max-turns", "1"]
    if model:
        cmd += ["--model", model]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=300)
    try:
        text = json.loads(proc.stdout)["result"]
        verdict = json.loads(text[text.index("{"): text.rindex("}") + 1])
    except (ValueError, KeyError):
        return {"error": (proc.stdout or proc.stderr)[-300:]}
    unflip = {"A": "ian" if flip else "baseline", "B": "baseline" if flip else "ian",
              "tie": "tie"}
    items = [{"item": it.get("item"), "baseline": it.get("B" if flip else "A"),
              "ian": it.get("A" if flip else "B")} for it in verdict.get("items", [])]
    return {"overall": unflip.get(verdict.get("overall"), "?"), "items": items,
            "reason": verdict.get("reason"), "ian_was": "A" if flip else "B"}


def summarize(tasks: dict, runs: list[dict], verdicts: list[dict]) -> str:
    lines = ["# IAN agent A/B — results", "",
             "| task | kind | cond | wall s | turns | out tok | cost $ | tools | IAN calls | "
             "IAN result chars | web turns | cache hits |", "|" + "---|" * 12]
    for r in runs:
        lines.append(
            f"| {r['task']} | {tasks[r['task']]['kind']} | {r['condition']} | {r['wall_s']} | "
            f"{r.get('num_turns', '-')} | {r.get('output_tokens', '-')} | "
            f"{r.get('cost_usd') or '-'} | {sum(r['tool_calls'].values())} | {r['ian_calls']} | "
            f"{r['ian_result_chars']} | {r.get('ian', {}).get('web_turns', 0)} | "
            f"{r.get('ian', {}).get('cache_hits', 0)} |")
    lines += ["", "## Blind judge", "", "| task | winner | rubric baseline | rubric ian | reason |",
              "|---|---|---|---|---|"]
    for v in verdicts:
        items = v.get("items") or []
        lines.append(f"| {v['task']} | {v.get('overall', v.get('error', '?'))} | "
                     f"{sum(bool(i['baseline']) for i in items)}/{len(items)} | "
                     f"{sum(bool(i['ian']) for i in items)}/{len(items)} | "
                     f"{(v.get('reason') or '').replace('|', '/')} |")
    waste = [r for r in runs if r["condition"] == "ian" and tasks[r["task"]]["kind"] == "control"
             and r["ian_calls"]]
    lines += ["", f"Unnecessary IAN use on control tasks: {len(waste)} run(s).",
              "", "n is small: treat this as a pilot, not a conclusion."]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", default="")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--model", default=None)
    ap.add_argument("--max-turns", type=int, default=12)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--no-judge", action="store_true")
    ap.add_argument("--no-isolate", action="store_true",
                    help="Let agents use the shell and read ~/.ian (not a clean baseline).")
    ap.add_argument("--cache", action="store_true", help="Keep IAN's answer cache on.")
    args = ap.parse_args()
    spec = json.loads(TASKS.read_text(encoding="utf-8"))["tasks"]
    tasks = {t["id"]: t for t in spec}
    chosen = list(tasks) if args.all else [x for x in args.tasks.split(",") if x]
    if not chosen or any(c not in tasks for c in chosen):
        raise SystemExit(f"Pick --tasks from: {', '.join(tasks)} (or --all)")
    out = ROOT / "evals" / "results" / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    empty = mcp_config(out / "mcp-none.json", False)
    with_ian = mcp_config(out / "mcp-ian.json", True, cache=args.cache)
    # Agents run from an empty folder: run inside this repo, the baseline found IAN's
    # database by reading the code (pilot 2026-11-06), which is not "an agent without IAN".
    work = out / "work"
    work.mkdir()
    runs, verdicts = [], []
    for rep in range(args.repeat):
        for tid in chosen:
            pair = {}
            order = ["baseline", "ian"] if rep % 2 == 0 else ["ian", "baseline"]
            for cond in order:
                print(f"[{rep + 1}/{args.repeat}] {tid} · {cond} …", flush=True)
                t0 = time.time()
                r = run_agent(tasks[tid]["prompt"], with_ian if cond == "ian" else empty,
                              args.model, args.max_turns, args.timeout, work,
                              isolate=not args.no_isolate)
                r |= {"task": tid, "condition": cond, "repeat": rep, "started": t0}
                if cond == "ian":
                    r["ian"] = ian_turns_between(t0, time.time())
                runs.append(r)
                pair[cond] = r
                with (out / "runs.jsonl").open("a", encoding="utf-8") as f:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
                print(f"    {r['wall_s']} s, ian_calls={r['ian_calls']}, "
                      f"error={r['error'] and r['error'][:80]}", flush=True)
            if any(pair[c].get("invalid") or pair[c].get("error") for c in pair):
                print("    pair skipped: a run failed for reasons outside IAN", flush=True)
                continue
            if not args.no_judge:
                v = judge(tasks[tid], pair["baseline"].get("answer") or "",
                          pair["ian"].get("answer") or "", args.model, empty)
                v |= {"task": tid, "repeat": rep}
                verdicts.append(v)
                with (out / "judgements.jsonl").open("a", encoding="utf-8") as f:
                    f.write(json.dumps(v, ensure_ascii=False) + "\n")
    (out / "summary.md").write_text(summarize(tasks, runs, verdicts), encoding="utf-8")
    print(f"\n→ {out / 'summary.md'}")


if __name__ == "__main__":
    main()
