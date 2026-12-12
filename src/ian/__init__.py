"""IAN — web AI sessions as tools for terminal agents."""

from importlib.metadata import PackageNotFoundError, version

try:  # one source of truth: the installed distribution's metadata (pyproject.toml)
    __version__ = version("ian-mcp")
except PackageNotFoundError:  # imported from a bare source tree, never installed
    __version__ = "0+unknown"
