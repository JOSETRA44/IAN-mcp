import contextlib
import json
import time

import pytest

from ian.domain.errors import Challenge
from ian.domain.models import Credentials, ProviderInfo
from ian.providers._sdk import transport as tr
from ian.providers._sdk.transport import PageTransport, with_page_fallback
from ian.providers._sdk.web import PROTECTION_COOKIES, WebSession

INFO = ProviderInfo(id="x", name="X", home_url="https://x.test/", login_url="", capabilities=())


def test_clearance_cookies_are_never_loaded_into_http_client():
    cookies = [{"name": n, "value": "v", "domain": ".x.test"} for n in PROTECTION_COOKIES]
    cookies.append({"name": "sessionKey", "value": "s", "domain": ".x.test"})
    ws = WebSession(Credentials("x", "a", cookies=cookies), "X", ("x.test",))
    names = {c.name for c in ws.http.cookies.jar}
    assert names == {"sessionKey"}


class _FakePage:
    def __init__(self):
        self.last_arg = None

    async def eval(self, expression, *, await_promise=False):
        self.last_arg = json.loads(expression[expression.rindex("})(") + 3:-1])
        return {"status": 200, "headers": {"Content-Type": "application/json"},
                "text": '{"ok": true}', "b64": None, "url": self.last_arg["url"]}


async def test_page_transport_builds_fetch_without_browser_owned_headers():
    page = _FakePage()
    t = PageTransport(Credentials("x", "a"), page)  # type: ignore[arg-type]
    r = await t.request("POST", "https://x.test/api", json={"a": 1}, params={"q": "1"},
                        headers={"Origin": "evil", "Cookie": "c", "Accept": "text/event-stream"})
    sent = page.last_arg
    assert sent["url"] == "https://x.test/api?q=1" and sent["method"] == "POST"
    assert json.loads(sent["body"]) == {"a": 1}
    assert "Origin" not in sent["headers"] and "Cookie" not in sent["headers"]
    assert sent["headers"]["Accept"] == "text/event-stream"
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert r.headers["content-type"] == "application/json"


class _Http:
    def __init__(self, creds):
        self.creds = creds

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return None


@pytest.fixture
def fake_page(monkeypatch):
    @contextlib.asynccontextmanager
    async def fake_ephemeral(provider, account, url, host):
        yield "PAGE"

    async def ready(page, host, js):
        return None

    class _PT:
        def __init__(self, creds, page):
            self.creds, self.page = creds, page

    monkeypatch.setattr(tr, "ephemeral_page", fake_ephemeral)
    monkeypatch.setattr(tr, "_wait_page_ready", ready)
    monkeypatch.setattr(tr, "PageTransport", _PT)


async def test_fallback_to_page_on_challenge_and_cooldown(fake_page):
    creds = Credentials("x", "a")
    seen = []

    async def step(t):
        seen.append(type(t).__name__)
        if isinstance(t, _Http):
            raise Challenge("cf")
        return "ok"

    assert await with_page_fallback(INFO, creds, _Http, step, host="x.test") == "ok"
    assert seen == ["_Http", "_PT"]
    assert float(creds.tokens["http_blocked_until"]) > time.time()
    seen.clear()  # during the cool-down HTTP is not even attempted
    assert await with_page_fallback(INFO, creds, _Http, step, host="x.test") == "ok"
    assert seen == ["_PT"]


async def test_http_success_does_not_open_a_browser(fake_page):
    async def step(t):
        return type(t).__name__

    assert await with_page_fallback(INFO, Credentials("x", "a"), _Http, step,
                                    host="x.test") == "_Http"
