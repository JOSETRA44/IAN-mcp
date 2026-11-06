"""Where IAN keeps its state. Override the root with IAN_HOME (tests, portable installs).

Default: ~/.ian — deliberately NOT %LOCALAPPDATA%. A Microsoft Store (MSIX) Python
virtualises writes under AppData\\Local into its private package folder, so files IAN wrote
there (vault, sqlite, downloaded images) were invisible to every other process — an agent
given an artifact path could not open it — while Chrome, which is not virtualised, wrote the
browser profiles to the real AppData path. A path under the user's home is the same for all
processes (measured 2026-11-05).
"""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

from platformdirs import user_data_dir

log = logging.getLogger(__name__)
_MIGRATED = False


def _legacy_home() -> Path:
    return Path(user_data_dir("ian", appauthor=False))


def _migrate(legacy: Path, target: Path) -> None:
    """One-time copy of a pre-0.2 state dir. Browser lock files are skipped."""
    shutil.copytree(legacy, target, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("Singleton*", "lockfile", "*.lock",
                                                  "DevToolsActivePort"))
    (target / "MIGRATED_FROM.txt").write_text(str(legacy), encoding="utf-8")
    log.warning("IAN state migrated from %s to %s", legacy, target)


def home() -> Path:
    global _MIGRATED
    env = os.environ.get("IAN_HOME")
    root = Path(env) if env else Path.home() / ".ian"
    if not env and not _MIGRATED and not root.exists():
        legacy = _legacy_home()
        if legacy.exists():
            _migrate(legacy, root)
        _MIGRATED = True
    root.mkdir(parents=True, exist_ok=True)
    return root


def vault_dir() -> Path:
    p = home() / "vault"
    p.mkdir(parents=True, exist_ok=True)
    return p


def profiles_dir() -> Path:
    """Dedicated browser profiles, one per provider-account. Never the user's own."""
    p = home() / "profiles"
    p.mkdir(parents=True, exist_ok=True)
    return p


def artifacts_dir() -> Path:
    p = home() / "artifacts"
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return home() / "ian.sqlite3"
