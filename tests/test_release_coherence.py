"""What gets published must agree with itself: PyPI package, MCP Registry entry, the server
the package runs and the lockfile. Offline: reads the repo files, never the network.

The MCP Registry checks that the PyPI README carries `mcp-name: <server.json name>`, and
clients see the version the server announces; a drift between any of these is a broken
release, so each rule is a test (the 0.2.0 prep left `ian.__version__` at 0.1.0 and the
lockfile at 0.1.0, unnoticed because `uv sync` silently re-resolved it).
"""

import json
import re
import tomllib
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
SERVER = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
PROJECT = PYPROJECT["project"]


def test_versions_agree_everywhere():
    import ian
    from ian.interfaces.mcp_server import mcp

    v = PROJECT["version"]
    assert SERVER["version"] == v
    assert [p["version"] for p in SERVER["packages"]] == [v]
    assert version("ian-mcp") == v, "stale install: run `uv sync`"
    assert ian.__version__ == v
    assert mcp.version == v  # what MCP clients see in the initialize handshake


def test_lockfile_records_the_project_version():
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    own = next(p for p in lock["package"] if p["name"] == PROJECT["name"])
    assert own["version"] == PROJECT["version"], "run `uv lock` (CI uses --locked)"


def test_registry_entry_points_at_this_package():
    (pkg,) = SERVER["packages"]
    assert pkg["registryType"] == "pypi" and pkg["identifier"] == PROJECT["name"]
    assert pkg["transport"] == {"type": "stdio"} and pkg["runtimeHint"] == "uvx"
    # `uvx ian-mcp` runs the script named like the package: it must start the MCP server.
    assert PROJECT["scripts"][PROJECT["name"]] == "ian.interfaces.mcp_server:main"
    assert SERVER["repository"]["url"] == PROJECT["urls"]["Repository"]


def test_registry_name_and_description_rules():
    # io.github.<owner>/<name> is what GitHub OIDC login on the registry authorises.
    assert re.fullmatch(r"io\.github\.JOSETRA44/[a-z0-9._-]+", SERVER["name"])
    assert 1 <= len(SERVER["description"]) <= 100


def test_readme_carries_the_mcp_name_marker():
    readme = (ROOT / PROJECT["readme"]).read_text(encoding="utf-8")
    assert f"<!-- mcp-name: {SERVER['name']} -->" in readme


def test_changelog_has_an_entry_for_this_version():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(rf"^## {re.escape(PROJECT['version'])}\b", changelog, re.M)


def test_workflows_are_pinned_and_least_privilege():
    """Supply chain: third-party actions by full commit SHA, explicit token permissions,
    the lockfile enforced, and no unpinned downloads in the publishing path."""
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = wf.read_text(encoding="utf-8")
        uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)", text, re.M)
        assert uses, wf.name
        for ref in uses:
            assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref), f"{wf.name}: {ref}"
        assert re.search(r"^permissions:", text, re.M), f"{wf.name}: top-level permissions"
        assert "persist-credentials: false" in text, wf.name
        assert "releases/latest" not in text, f"{wf.name}: unpinned download"
        for sync in re.findall(r"uv sync[^\n]*", text):
            assert "--locked" in sync, f"{wf.name}: {sync}"
