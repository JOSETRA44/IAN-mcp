"""Configuration file and `ian doctor`, as on a fresh machine (isolated IAN_HOME)."""

import os

from typer.testing import CliRunner

from ian import container
from ian.infrastructure import config
from ian.interfaces import cli


def test_env_beats_file_beats_default(monkeypatch):
    monkeypatch.delenv("IAN_CACHE_TTL_S", raising=False)
    monkeypatch.delenv("IAN_CHROME", raising=False)
    monkeypatch.delenv("IAN_DISABLE_MINT", raising=False)
    config.set_value("cache_ttl_s", "60")
    config.set_value("chrome", r"C:\Apps\Chrome Beta\chrome.exe")
    config.set_value("disable_mint", "true")
    monkeypatch.setenv("IAN_CHROME", "/from/env")  # env must win
    applied = config.apply()
    assert sorted(applied) == ["cache_ttl_s", "disable_mint"]
    assert os.environ["IAN_CACHE_TTL_S"] == "60" and os.environ["IAN_DISABLE_MINT"] == "1"
    assert os.environ["IAN_CHROME"] == "/from/env"
    src = {s.key: source for s, _, source in config.effective()}
    assert src["cache_ttl_s"] == "file" and src["chrome"] == "env" and src["timezone"] == "default"
    assert config.load_file()["chrome"] == r"C:\Apps\Chrome Beta\chrome.exe"  # escaped ok
    for k in ("IAN_CACHE_TTL_S", "IAN_DISABLE_MINT"):
        monkeypatch.delenv(k)


def test_unknown_or_invalid_settings_are_rejected():
    r = CliRunner().invoke(cli.app, ["config", "set", "nope", "1"])
    assert r.exit_code != 0 and "unknown setting" in r.output
    r = CliRunner().invoke(cli.app, ["config", "set", "cache_ttl_s", "soon"])
    assert r.exit_code != 0


def test_broken_config_does_not_stop_ian():
    config.config_path().parent.mkdir(parents=True, exist_ok=True)
    config.config_path().write_text("[ian\nchrome = ", encoding="utf-8")
    assert config.apply() == []


def test_doctor_on_a_fresh_machine_explains_what_to_do(monkeypatch):
    for f in (container.service,):
        f.cache_clear()
    monkeypatch.setattr("ian.infrastructure.browser.cdp._CANDIDATES", [])
    monkeypatch.delenv("IAN_CHROME", raising=False)
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    r = CliRunner().invoke(cli.app, ["doctor"])
    container.service.cache_clear()
    assert r.exit_code == 1
    assert "ian login gemini" in r.output  # no sessions → how to sign in
    assert "ian config set chrome" in r.output  # no browser → how to point at one
    assert "2 problem(s)" in r.output
