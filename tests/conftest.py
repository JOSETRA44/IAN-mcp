import base64
import os

import pytest

from ian.application.registry import ProviderRegistry
from ian.application.service import IanService
from ian.domain.models import Credentials
from ian.infrastructure.persistence.sqlite_repo import SqliteConversationRepo
from ian.infrastructure.security.vault import EncryptedFileVault
from ian.providers.fake import FakeAdapter


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("IAN_HOME", str(tmp_path / "ianhome"))
    monkeypatch.setenv("IAN_VAULT_KEY", base64.b64encode(os.urandom(32)).decode())
    yield tmp_path / "ianhome"


@pytest.fixture
def vault(tmp_path):
    return EncryptedFileVault(tmp_path / "vault", key=os.urandom(32))


@pytest.fixture
def fake():
    return FakeAdapter()


@pytest.fixture
def svc(vault, fake, tmp_path):
    vault.save(Credentials("fake", "default", cookies=[{"name": "s", "value": "v"}]))
    return IanService(ProviderRegistry({"fake": fake}), vault,
                      SqliteConversationRepo(tmp_path / "db.sqlite3"))
