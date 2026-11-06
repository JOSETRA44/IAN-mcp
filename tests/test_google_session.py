import pytest
from curl_cffi.requests.exceptions import DNSError

from ian.domain.errors import UpstreamError
from ian.domain.models import Credentials
from ian.providers.google.session import GoogleWebSession


class _Flaky:
    def __init__(self, failures):
        self.failures, self.calls = failures, 0

    async def __call__(self, method, url, **kw):
        self.calls += 1
        if self.calls <= self.failures:
            raise DNSError("Resolving timed out")
        return "ok"


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setattr("ian.providers.google.session.asyncio.sleep", _no_sleep)
    return GoogleWebSession(Credentials("gemini", "a"), "Gemini", "login")


async def _no_sleep(_):
    return None


async def test_transient_network_error_is_retried_once(session):
    session.http.request = _Flaky(1)
    assert await session.request("GET", "https://x") == "ok"


async def test_persistent_network_error_is_typed_not_auth(session):
    flaky = _Flaky(5)
    session.http.request = flaky
    with pytest.raises(UpstreamError) as e:
        await session.request("GET", "https://x")
    assert flaky.calls == 2 and "Network error" in e.value.message and e.value.hint
