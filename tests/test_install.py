"""`ian install …` must work from an installed package on any machine, not only this repo."""

import sys

from typer.testing import CliRunner

from ian.interfaces import cli


def test_mcp_command_is_durable(monkeypatch):
    which = {"ian": "/home/u/.local/bin/ian", "uvx": "/usr/bin/uvx"}
    monkeypatch.setattr(cli.shutil, "which", lambda n: which.get(n))
    monkeypatch.setattr(sys, "executable", "/home/u/.local/share/pipx/venvs/ian-mcp/bin/python")
    assert cli.mcp_command() == ["/home/u/.local/bin/ian", "mcp"]  # pipx / uv tool / pip
    monkeypatch.setattr(sys, "executable",
                        "/home/u/.cache/uv/archive-v0/abc123/bin/python")  # running via uvx
    assert cli.mcp_command() == ["uvx", "--from", "ian-mcp", "ian", "mcp"]
    win_uvx = r"C:\Users\u\AppData\Local\uv\cache\archive-v0\x\python.exe"
    monkeypatch.setattr(sys, "executable", win_uvx)
    assert cli.mcp_command()[0] == "uvx"
    which.clear()
    monkeypatch.setattr(sys, "executable", "/opt/py/bin/python")
    assert cli.mcp_command() == ["/opt/py/bin/python", "-m", "ian", "mcp"]  # separate args


def test_install_skill_uses_the_packaged_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.Path, "home", lambda: tmp_path)
    r = CliRunner().invoke(cli.app, ["install", "skill", "--apply"])
    assert r.exit_code == 0, r.output
    text = (tmp_path / ".claude" / "skills" / "ian" / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---") and "name: ian" in text


def test_install_prints_a_runnable_command(monkeypatch):
    monkeypatch.setattr(cli, "mcp_command", lambda: ["/x/ian", "mcp"])
    r = CliRunner().invoke(cli.app, ["install", "claude"])
    assert r.output.strip() == "claude mcp add -s user ian -- /x/ian mcp"
