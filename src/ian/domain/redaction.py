"""Scrub credential-looking material from anything that may reach a log or an agent.

Pure (no I/O), so it lives in the domain: `IanError.to_dict()` uses it, which makes every
error payload safe wherever it ends up (MCP tool result, job/task record in sqlite, web
API, CLI) instead of relying on each interface remembering to call it.
"""

from __future__ import annotations

import re

_R = "[REDACTED]"

# (pattern, replacement) — each pattern keeps its non-secret prefix in group 1.
_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"((?:__Secure-[0-9A-Za-z]+|__Host-[0-9A-Za-z]+|SAPISID|APISID|SSID|HSID|"
                r"SID|OSID|SIDCC|sessionKey|session-token|cf_clearance)=)[^;\s&\"']+"), r"\1" + _R),
    (re.compile(r"(\"(?:SNlM0e|FdrFJe|accessToken)\":\s*\")[^\"]+"), r"\1" + _R),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+"), r"\1" + _R),
    (re.compile(r"((?:^|[?&\s])at=)[^&\s]+"), r"\1" + _R),
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]+"), _R),
    # A bare JWT (ChatGPT's access token is one) outside a Bearer header or known key.
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"), _R),
]


def redact(text: str) -> str:
    for pattern, repl in _RULES:
        text = pattern.sub(repl, text)
    return text
