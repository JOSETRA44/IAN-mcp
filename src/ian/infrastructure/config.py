"""User configuration: `<IAN_HOME>/config.toml`, so another machine is set up once.

Precedence: environment variable > config file > built-in default. The file only fills
environment variables that are not already set, so every component keeps reading its
setting from one place (the environment) and CI/containers can still override anything.
`IAN_HOME` itself and secrets (`IAN_VAULT_KEY`) are never read from the file.
"""

from __future__ import annotations

import contextlib
import os
import tomllib
from dataclasses import dataclass

from ian.infrastructure import paths


@dataclass(frozen=True, slots=True)
class Setting:
    key: str  # name in config.toml
    env: str  # environment variable it maps to
    kind: type
    help: str
    default: str = ""


SETTINGS: tuple[Setting, ...] = (
    Setting("chrome", "IAN_CHROME", str, "Chrome/Edge/Chromium executable for login and "
            "short-lived pages", "auto-detected"),
    Setting("timezone", "IAN_TIMEZONE", str, "IANA zone sent to Claude.ai", "system zone"),
    Setting("cache_ttl_s", "IAN_CACHE_TTL_S", int, "answer-cache lifetime for identical plain "
            "questions; 0 disables", "21600"),
    Setting("disable_mint", "IAN_DISABLE_MINT", bool, "never relaunch a browser automatically "
            "(Google Workspace accounts)", "false"),
    Setting("tasks_inprocess", "IAN_TASKS_INPROCESS", bool, "run task/job work in the calling "
            "process instead of detached workers", "false"),
    Setting("chrome_extra_flags", "IAN_CHROME_EXTRA_FLAGS", str, "extra Chrome flags (e.g. a "
            "proxy)", ""),
)
BY_KEY = {s.key: s for s in SETTINGS}


def config_path():
    return paths.home() / "config.toml"


def load_file() -> dict[str, object]:
    p = config_path()
    if not p.is_file():
        return {}
    with p.open("rb") as f:
        data = tomllib.load(f)
    return dict(data.get("ian", data))


def _as_env(value: object, kind: type) -> str:
    if kind is bool:
        return "1" if value in (True, "true", "1", 1, "yes") else ""
    return str(value)


def apply() -> list[str]:
    """Fill unset environment variables from the file. Returns the keys applied."""
    applied = []
    try:
        data = load_file()
    except (OSError, tomllib.TOMLDecodeError):
        return applied  # a broken file must not stop IAN; `ian doctor` reports it
    for key, value in data.items():
        s = BY_KEY.get(key)
        if s is None or s.env in os.environ:
            continue
        env_value = _as_env(value, s.kind)
        if env_value:
            os.environ[s.env] = env_value
            applied.append(key)
    return applied


def effective() -> list[tuple[Setting, str, str]]:
    """(setting, value, source) where source is env | file | default."""
    try:
        data = load_file()
    except (OSError, tomllib.TOMLDecodeError):
        data = {}
    out = []
    for s in SETTINGS:
        if s.key in data and _as_env(data[s.key], s.kind) == os.environ.get(s.env):
            out.append((s, str(data[s.key]), "file"))
        elif s.env in os.environ:
            out.append((s, os.environ[s.env], "env"))
        else:
            out.append((s, s.default, "default"))
    return out


def set_value(key: str, raw: str) -> None:
    """Write one key into config.toml (creating it). Values are validated by kind."""
    s = BY_KEY.get(key)
    if s is None:
        raise KeyError(f"unknown setting {key!r}; known: {', '.join(BY_KEY)}")
    if s.kind is int:
        value: object = int(raw)
    elif s.kind is bool:
        value = raw.strip().lower() in ("1", "true", "yes", "on")
    else:
        value = raw
    data = {}
    with contextlib.suppress(tomllib.TOMLDecodeError):
        data = load_file()
    data[key] = value
    lines = ["# IAN configuration — environment variables override these values.", "[ian]"]
    for k, v in data.items():
        if isinstance(v, bool):
            lines.append(f"{k} = {'true' if v else 'false'}")
        elif isinstance(v, int):
            lines.append(f"{k} = {v}")
        else:
            esc = str(v).replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'{k} = "{esc}"')
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
