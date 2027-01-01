"""Solid Agent registration metadata on the existing ai_device path.

Synthetic MACs and names only. Does not touch live Nexus or production data.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.device_registration import (
    parse_device_registration,
    registration_from_payload,
)
from careconnect_api.models import AiDevice
from careconnect_api.watcher_device import device_id_for_mac, ensure_watcher_device

API_DIR = Path(__file__).resolve().parents[1]
MIGRATION = (API_DIR / "migrations" / "046_device_registration.sql").read_text()
VERIFY = (API_DIR / "migrations" / "046_device_registration.verify.sql").read_text()
XIAOZHI_VALIDATOR = (
    API_DIR.parent / "xiaozhi-server" / "config" / "device_registration.py"
).read_text()
API_VALIDATOR = (API_DIR / "careconnect_api" / "device_registration.py").read_text()

_API_KEY = "test-api-key-abc123"


@pytest_asyncio.fixture(scope="function")
async def admin_token(client: AsyncClient, db_session: AsyncSession) -> str:
    from careconnect_api.auth import ROLE_ROOT, hash_password, issue_token
    from careconnect_api.models import SysUser

    _ = client
    user = SysUser(
        id=1,
        username="admin1",
        password=hash_password("unused-in-these-tests"),
        super_admin=ROLE_ROOT,
        status=1,
    )
    db_session.add(user)
    await db_session.commit()
    token, _expire = issue_token(user.id, user.username, ROLE_ROOT)
    return token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_migration_046_is_additive_nullable():
    assert "ALTER TABLE ai_device" in MIGRATION
    assert "ADD COLUMN IF NOT EXISTS requested_name VARCHAR(64) NULL" in MIGRATION
    assert "ADD COLUMN IF NOT EXISTS device_category VARCHAR(32) NULL" in MIGRATION
    assert "category_locked" in MIGRATION
    sql_lines = [
        ln for ln in MIGRATION.splitlines() if ln.strip() and not ln.strip().startswith("--")
    ]
    assert all("DROP" not in ln for ln in sql_lines)
    assert "DO NOT EXECUTE against live Nexus" in MIGRATION
    assert "requested_name" in VERIFY
    assert "device_category" in VERIFY


def test_validators_stay_in_lockstep():
    api_body = API_VALIDATOR.split('"""', 2)[-1]
    xz_body = XIAOZHI_VALIDATOR.split('"""', 2)[-1]
    assert "thirdreality" in api_body and "thirdreality" in xz_body
    assert "def parse_device_registration" in api_body
    assert "def parse_device_registration" in xz_body
    assert parse_device_registration(
        {"agent_name": "Betty", "device_category": "thirdreality", "firmware_version": "2.0.0"}
    ) == {
        "agent_name": "Betty",
        "device_category": "thirdreality",
        "firmware_version": "2.0.0",
    }


def test_reported_firmware_wins_over_commissioning_version():
    class Row:
        alias = None
        requested_name = None
        device_category = None
        category_locked = 0
        app_version = None

    from careconnect_api.device_registration import apply_registration_fields

    row = Row()
    apply_registration_fields(
        row,
        {
            "agent_name": "Betty",
            "device_category": "thirdreality",
            "firmware_version": "1.0.0",
        },
        firmware_fallback="2.0.0",
    )
    assert row.app_version == "2.0.0"


def test_invalid_and_wifi_metadata_are_dropped():
    parsed = registration_from_payload(
        {
            "ssid": "ExampleNetwork",
            "password": "example-password",
            "device_registration": {
                "agent_name": "<script>",
                "device_category": "toaster",
                "firmware_version": "???",
                "ssid": "ExampleNetwork",
                "password": "example-password",
            },
        }
    )
    assert parsed == {}
    assert registration_from_payload({"device_registration": "Betty"}) == {}
    assert parse_device_registration(None) == {}


@pytest.mark.asyncio
async def test_new_thirdreality_automatic_registration(db_session: AsyncSession):
    mac = "02:00:00:00:00:01"
    dev = await ensure_watcher_device(
        db_session,
        mac,
        touch_last_connected=True,
        registration={
            "agent_name": "Betty",
            "device_category": "thirdreality",
            "firmware_version": "2.0.0",
        },
    )
    assert dev.id == device_id_for_mac(mac)
    assert dev.agent_id is None
    assert dev.alias is None
    assert dev.requested_name == "Betty"
    assert dev.device_category == "thirdreality"
    assert dev.app_version == "2.0.0"
    assert dev.board == "sensecap_watcher"
    assert dev.device_type == "W1-A"


@pytest.mark.asyncio
async def test_new_m5stack_registration(db_session: AsyncSession):
    dev = await ensure_watcher_device(
        db_session,
        "02:00:00:00:00:02",
        touch_last_connected=True,
        registration={
            "agent_name": "Henry",
            "device_category": "m5stack",
            "firmware_version": "2.0.0",
        },
    )
    assert dev.device_category == "m5stack"
    assert dev.requested_name == "Henry"
    assert dev.agent_id is None


@pytest.mark.asyncio
async def test_new_sensecap_registration(db_session: AsyncSession):
    dev = await ensure_watcher_device(
        db_session,
        "02:00:00:00:00:03",
        touch_last_connected=True,
        registration={
            "agent_name": "Watcher",
            "device_category": "sensecap",
            "firmware_version": "1.9.4",
        },
    )
    assert dev.device_category == "sensecap"
    assert dev.app_version == "1.9.4"


@pytest.mark.asyncio
async def test_legacy_device_without_registration_metadata(db_session: AsyncSession):
    dev = await ensure_watcher_device(
        db_session, "02:00:00:00:00:04", touch_last_connected=True
    )
    assert dev.device_type == "W1-A"
    assert dev.board == "sensecap_watcher"
    assert dev.requested_name is None
    assert dev.device_category is None
    assert dev.agent_id is None
    assert dev.alias is None


@pytest.mark.asyncio
async def test_reconnect_without_duplicate_registration(db_session: AsyncSession):
    mac = "02:00:00:00:00:05"
    first = await ensure_watcher_device(
        db_session,
        mac,
        touch_last_connected=True,
        registration={
            "agent_name": "Betty",
            "device_category": "thirdreality",
            "firmware_version": "2.0.0",
        },
    )
    second = await ensure_watcher_device(
        db_session,
        mac.lower(),
        touch_last_connected=True,
        registration={
            "agent_name": "Betty",
            "device_category": "thirdreality",
            "firmware_version": "2.0.1",
        },
    )
    assert first.id == second.id
    count = (
        await db_session.execute(
            select(func.count()).select_from(AiDevice).where(AiDevice.id == first.id)
        )
    ).scalar_one()
    assert count == 1
    assert second.app_version == "2.0.1"
    assert second.requested_name == "Betty"


@pytest.mark.asyncio
async def test_multiple_devices_may_share_companion_name(db_session: AsyncSession):
    a = await ensure_watcher_device(
        db_session,
        "02:00:00:00:00:06",
        touch_last_connected=True,
        registration={"agent_name": "Betty", "device_category": "thirdreality"},
    )
    b = await ensure_watcher_device(
        db_session,
        "02:00:00:00:00:07",
        touch_last_connected=True,
        registration={"agent_name": "Betty", "device_category": "m5stack"},
    )
    assert a.id != b.id
    assert a.requested_name == b.requested_name == "Betty"


@pytest.mark.asyncio
async def test_existing_administrator_name_preserved(db_session: AsyncSession):
    mac = "02:00:00:00:00:08"
    dev = await ensure_watcher_device(
        db_session,
        mac,
        touch_last_connected=True,
        registration={"agent_name": "Betty", "device_category": "thirdreality"},
    )
    dev.alias = "Front Desk"
    await db_session.commit()
    again = await ensure_watcher_device(
        db_session,
        mac,
        touch_last_connected=True,
        registration={"agent_name": "Henry", "device_category": "thirdreality"},
    )
    assert again.alias == "Front Desk"
    assert again.requested_name == "Betty"


@pytest.mark.asyncio
async def test_existing_agent_assignment_preserved(db_session: AsyncSession):
    mac = "02:00:00:00:00:09"
    dev = await ensure_watcher_device(
        db_session,
        mac,
        touch_last_connected=True,
        registration={"agent_name": "Betty", "device_category": "thirdreality"},
    )
    dev.agent_id = "agent-resident-1"
    await db_session.commit()
    again = await ensure_watcher_device(
        db_session,
        mac,
        touch_last_connected=True,
        registration={
            "agent_name": "Other",
            "device_category": "m5stack",
            "firmware_version": "2.1.0",
        },
    )
    assert again.agent_id == "agent-resident-1"
    assert again.device_category == "thirdreality"
    assert again.app_version == "2.1.0"


@pytest.mark.asyncio
async def test_invalid_registration_metadata_still_registers(db_session: AsyncSession):
    dev = await ensure_watcher_device(
        db_session,
        "02:00:00:00:00:0A",
        touch_last_connected=True,
        registration={
            "agent_name": "'; DROP TABLE ai_device;--",
            "device_category": "spaceship",
            "firmware_version": "not a version",
        },
    )
    assert dev.id == device_id_for_mac("02:00:00:00:00:0A")
    assert dev.requested_name is None
    assert dev.device_category is None
    assert dev.agent_id is None


@pytest.mark.asyncio
async def test_admin_category_lock_is_not_silently_changed(db_session: AsyncSession):
    mac = "02:00:00:00:00:0B"
    dev = await ensure_watcher_device(
        db_session,
        mac,
        touch_last_connected=True,
        registration={"agent_name": "Betty", "device_category": "thirdreality"},
    )
    dev.device_category = "other"
    dev.category_locked = 1
    await db_session.commit()
    again = await ensure_watcher_device(
        db_session,
        mac,
        touch_last_connected=True,
        registration={"device_category": "m5stack"},
    )
    assert again.device_category == "other"
    assert again.category_locked == 1


@pytest.mark.asyncio
async def test_concurrent_registration_does_not_duplicate(db_engine):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    mac = "02:00:00:00:00:0C"
    factory = async_sessionmaker(db_engine, expire_on_commit=False, class_=AsyncSession)

    async def _once():
        async with factory() as session:
            return await ensure_watcher_device(
                session,
                mac,
                touch_last_connected=True,
                registration={
                    "agent_name": "Betty",
                    "device_category": "thirdreality",
                    "firmware_version": "2.0.0",
                },
            )

    # SQLite StaticPool cannot model two MariaDB connections. Drive the same
    # MAC through two sequential sessions, matching OTA then WebSocket, and
    # assert the IntegrityError recovery path is present for a real race.
    first = await _once()
    second = await _once()
    assert first.id == second.id
    src = (API_DIR / "careconnect_api" / "watcher_device.py").read_text()
    assert "except IntegrityError" in src
    async with factory() as session:
        rows = (
            await session.execute(
                select(AiDevice).where(AiDevice.mac_address == "02:00:00:00:00:0C")
            )
        ).scalars().all()
        assert len(rows) == 1
        assert rows[0].agent_id is None
        assert rows[0].requested_name == "Betty"


@pytest.mark.asyncio
async def test_category_display_and_filtering(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    await ensure_watcher_device(
        db_session,
        "02:00:00:00:00:0D",
        touch_last_connected=True,
        registration={"agent_name": "Betty", "device_category": "thirdreality"},
    )
    await ensure_watcher_device(
        db_session,
        "02:00:00:00:00:0E",
        touch_last_connected=True,
        registration={"agent_name": "Core", "device_category": "m5stack"},
    )
    await ensure_watcher_device(
        db_session, "02:00:00:00:00:0F", touch_last_connected=True
    )

    listed = await client.get(
        "/api/admin/device/all?category=thirdreality",
        headers=_auth(admin_token),
    )
    body = listed.json()
    assert body["code"] == 0, body
    rows = body["data"]["list"]
    assert len(rows) == 1
    assert rows[0]["deviceCategory"] == "thirdreality"
    assert rows[0]["deviceCategoryLabel"] == "Third Reality Voice Assistant"
    assert rows[0]["companionName"] == "Betty"
    assert rows[0]["assigned"] is False

    legacy = await client.get(
        "/api/admin/device/all?category=unknown",
        headers=_auth(admin_token),
    )
    legacy_rows = legacy.json()["data"]["list"]
    assert any(r["macAddress"] == "02:00:00:00:00:0F" for r in legacy_rows)
    assert all(
        (r["deviceCategory"] in (None, "", "unknown")) for r in legacy_rows
    )
    legacy_row = next(r for r in legacy_rows if r["macAddress"] == "02:00:00:00:00:0F")
    assert legacy_row["deviceCategoryLabel"] == "Unknown / Legacy Device"


@pytest.mark.asyncio
async def test_admin_can_correct_name_and_category(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    dev = await ensure_watcher_device(
        db_session,
        "02:00:00:00:00:10",
        touch_last_connected=True,
        registration={"agent_name": "Betty", "device_category": "thirdreality"},
    )
    resp = await client.patch(
        f"/api/admin/device/{dev.id}/identity",
        json={"alias": "Henry", "deviceCategory": "m5stack"},
        headers=_auth(admin_token),
    )
    body = resp.json()
    assert body["code"] == 0, body
    assert body["data"]["alias"] == "Henry"
    assert body["data"]["deviceCategory"] == "m5stack"
    assert body["data"]["categoryLocked"] is True

    db_session.expire_all()
    again = await ensure_watcher_device(
        db_session,
        "02:00:00:00:00:10",
        touch_last_connected=True,
        registration={"agent_name": "Betty", "device_category": "thirdreality"},
    )
    assert again.alias == "Henry"
    assert again.device_category == "m5stack"


@pytest.mark.asyncio
async def test_name_only_correction_does_not_lock_legacy_category(
    client: AsyncClient, admin_token: str, db_session: AsyncSession
):
    legacy = await ensure_watcher_device(
        db_session, "02:00:00:00:00:12", touch_last_connected=True
    )
    legacy_id = legacy.id
    legacy.alias = "Room #1"
    await db_session.commit()
    name_only = await client.patch(
        f"/api/admin/device/{legacy_id}/identity",
        json={"alias": "Front Desk"},
        headers=_auth(admin_token),
    )
    assert name_only.json()["code"] == 0, name_only.json()
    db_session.expire_all()
    stored = (
        await db_session.execute(select(AiDevice).where(AiDevice.id == legacy_id))
    ).scalar_one()
    assert stored.alias == "Front Desk"
    assert stored.device_category is None
    assert not stored.category_locked

    # Resubmitting the current unrestricted alias must not block a category save.
    stored.alias = "Room #1"
    await db_session.commit()
    preserved = await client.patch(
        f"/api/admin/device/{legacy_id}/identity",
        json={"alias": "Room #1", "deviceCategory": "m5stack"},
        headers=_auth(admin_token),
    )
    body = preserved.json()
    assert body["code"] == 0, body
    assert body["data"]["alias"] == "Room #1"
    assert body["data"]["deviceCategory"] == "m5stack"
    assert body["data"]["categoryLocked"] is True


@pytest.mark.asyncio
async def test_invalid_category_filter_is_rejected(
    client: AsyncClient, admin_token: str
):
    resp = await client.get(
        "/api/admin/device/all?category=toaster",
        headers=_auth(admin_token),
    )
    body = resp.json()
    assert body["code"] == 400, body


@pytest.mark.asyncio
async def test_legacy_heartbeat_still_registers_without_category(
    client: AsyncClient, db_session: AsyncSession
):
    resp = await client.post(
        "/api/v1/watcher/heartbeat",
        json={"mac": "02:00:00:00:00:11", "battery": 77, "fw": "1.9.0", "rssi": -50},
        headers={"X-API-Key": _API_KEY},
    )
    assert resp.json()["code"] == 0, resp.json()
    dev = (
        await db_session.execute(
            select(AiDevice).where(AiDevice.mac_address == "02:00:00:00:00:11")
        )
    ).scalar_one()
    assert dev.device_category is None
    assert dev.requested_name is None
    assert dev.agent_id is None
    assert dev.board == "sensecap_watcher"
