"""Where IAN keeps its state. Override the root with IAN_HOME (tests, portable installs)."""

from __future__ import annotations

import os
from pathlib import Path

from platformdirs import user_data_dir


def home() -> Path:
    root = Path(os.environ.get("IAN_HOME") or user_data_dir("ian", appauthor=False))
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
