"""运行时系统配置：仅读写支持的字段，旧蜜柑账号行保留但不读取/不暴露。"""

import pytest

from app.core import system_config
from app.core.system_config import SystemConfig
from app.models.models import SystemSetting
from app.schemas.schemas import SystemSettings, SystemSettingsResponse, SystemSettingsUpdate


@pytest.fixture(autouse=True)
def _clear_system_config_cache():
    SystemConfig.invalidate()
    yield
    SystemConfig.invalidate()


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return iter(self._rows)


class _FakeSession:
    def __init__(self, rows):
        self.rows = {row.key: row for row in rows}
        self.get_keys: list[str] = []
        self.added: list[SystemSetting] = []
        self.commit_count = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def execute(self, stmt):
        return _FakeResult(list(self.rows.values()))

    async def get(self, model, key):
        self.get_keys.append(key)
        return self.rows.get(key)

    def add(self, obj):
        self.added.append(obj)
        self.rows[obj.key] = obj

    async def commit(self):
        self.commit_count += 1


def _legacy_rows() -> list[SystemSetting]:
    return [
        SystemSetting(key="mikan_url", value="https://old-mikan.example"),
        SystemSetting(key="mikan_username", value="legacy-user"),
        SystemSetting(key="mikan_password", value="legacy-secret"),
        SystemSetting(key="proxy", value="http://127.0.0.1:7890"),
        SystemSetting(key="registration_mode", value="invite_only"),
    ]


def test_system_settings_schemas_only_expose_supported_fields():
    supported = {"mikan_url", "proxy", "registration_mode"}
    assert set(SystemSettings.model_fields) == supported
    assert set(SystemSettingsResponse.model_fields) == supported
    assert set(SystemSettingsUpdate.model_fields) == supported

    # 旧客户端即使继续发送弃用字段，Pydantic 也会忽略而不是落库
    parsed = SystemSettings(mikan_url="https://mikan.example", mikan_username="x", mikan_password="y")
    assert parsed.model_dump() == {
        "mikan_url": "https://mikan.example",
        "proxy": "",
        "registration_mode": "open",
    }
    assert not hasattr(parsed, "mikan_username")
    assert not hasattr(parsed, "mikan_password")

    update = SystemSettingsUpdate(mikan_url="https://x.example", mikan_username="ignored", mikan_password="ignored")
    assert update.model_dump(exclude_unset=True) == {"mikan_url": "https://x.example"}


def test_settings_response_helper_only_exposes_supported_fields():
    from app.api.endpoints.settings import _to_response

    response = _to_response(
        SystemSettings(
            mikan_url="https://mikan.example",
            proxy="http://127.0.0.1:7890",
            registration_mode="closed",
        )
    )
    assert response.model_dump() == {
        "mikan_url": "https://mikan.example",
        "proxy": "http://127.0.0.1:7890",
        "registration_mode": "closed",
    }
    assert not hasattr(response, "mikan_username")
    assert not hasattr(response, "mikan_password")


@pytest.mark.asyncio
async def test_system_config_reads_only_supported_rows_and_ignores_legacy_credentials(monkeypatch):
    fake_session = _FakeSession(_legacy_rows())
    monkeypatch.setattr(system_config, "async_session_maker", lambda: fake_session)

    cfg = await SystemConfig.get()

    assert cfg.mikan_url == "https://old-mikan.example"
    assert cfg.proxy == "http://127.0.0.1:7890"
    assert cfg.registration_mode == "invite_only"
    assert cfg.model_dump() == {
        "mikan_url": "https://old-mikan.example",
        "proxy": "http://127.0.0.1:7890",
        "registration_mode": "invite_only",
    }
    assert not hasattr(cfg, "mikan_username")
    assert not hasattr(cfg, "mikan_password")

    # 旧数据行仍保留在数据库中（本次读取不删除/不改写）
    assert fake_session.rows["mikan_username"].value == "legacy-user"
    assert fake_session.rows["mikan_password"].value == "legacy-secret"


@pytest.mark.asyncio
async def test_system_config_update_ignores_unsupported_keys_and_preserves_old_rows(monkeypatch):
    fake_session = _FakeSession(_legacy_rows())
    monkeypatch.setattr(system_config, "async_session_maker", lambda: fake_session)

    cfg = await SystemConfig.update(
        {
            "mikan_url": "https://new-mikan.example",
            "proxy": "http://127.0.0.1:8888",
            "mikan_username": "must-not-write",
            "mikan_password": "must-not-write",
        }
    )

    assert fake_session.get_keys == ["mikan_url", "proxy"]
    assert fake_session.added == []
    assert fake_session.rows["mikan_url"].value == "https://new-mikan.example"
    assert fake_session.rows["proxy"].value == "http://127.0.0.1:8888"
    # 历史弃用行保留且不被更新
    assert fake_session.rows["mikan_username"].value == "legacy-user"
    assert fake_session.rows["mikan_password"].value == "legacy-secret"
    assert cfg.mikan_url == "https://new-mikan.example"
    assert cfg.proxy == "http://127.0.0.1:8888"
    assert not hasattr(cfg, "mikan_username")
    assert not hasattr(cfg, "mikan_password")
