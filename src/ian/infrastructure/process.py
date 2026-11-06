"""Detached worker processes for task work.

The UI server and each agent's `ian mcp` are short-lived; work they start must survive
them. `spawn_worker` starts `python -m ian worker <order ids>` in its own process group
(Windows: detached, breaking away from the parent's job object when allowed — Claude Code
and terminals kill their process tree on exit), with output appended to a log file.
"""

from __future__ import annotations

import os
import subprocess
import sys

from ian.infrastructure import paths

_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def spawn_worker(order_ids: list[str]) -> int:
    log_dir = paths.home() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "ian", "worker", *order_ids]
    with (log_dir / "worker.log").open("ab") as log:
        kw: dict = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log,
                    "close_fds": True, "env": dict(os.environ)}
        if os.name == "nt":
            base = _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP
            try:
                proc = subprocess.Popen(cmd, creationflags=base | _CREATE_BREAKAWAY_FROM_JOB,
                                        **kw)
            except OSError:  # the parent's job object forbids breakaway
                proc = subprocess.Popen(cmd, creationflags=base, **kw)
        else:
            proc = subprocess.Popen(cmd, start_new_session=True, **kw)
    return proc.pid
