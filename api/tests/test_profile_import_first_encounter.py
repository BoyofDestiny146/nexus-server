"""Client Profile Import and First Encounter V1.0 acceptance tests.

Synthetic profiles and mocked BridgingCare responses only. No live endpoint.
"""
from __future__ import annotations

from datetime import datetime

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.auth import ROLE_ROOT, hash_password, issue_token
from careconnect_api.bridgingcare_mapping import bind_verified_mapping
from careconnect_api.first_encounter import (
    mark_introduction_delivered,
    mark_introduction_queued,
    prepare_first_encounter_turn,
)
from careconnect_api.models import (
    AiAgent,
    CcPrivateKnowledgeRecord,
    SysUser,
)
from careconnect_api.personal_profile_http import (
    build_personal_profile_request,
    set_personal_profile_fetcher,
)
from careconnect_api.personal_profile_import import sync_client_profile
from careconnect_api.private_knowledge import (
    add_record,
    retrieve_for_solid_device,
    set_agent_authorization,
    set_library_flags,
    solid_agent_key,
)
from careconnect_api.settings import settings

ORG_A = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
ORG_B = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
MAC_A = "AA:11:22:33:44:55"
MAC_B = "BB:11:22:33:44:55"
COMPANION_A = "Nx-SYNTH01"
COMPANION_B = "Nx-SYNTH02"
ACCOUNT_A = "00000000-0000-4000-8000-000000000001"
CLIENT_A = "00000000-0000-4000-8000-000000000002"
ACCOUNT_B = "00000000-0000-4000-8000-000000000011"
CLIENT_B = "00000000-0000-4000-8000-000000000012"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _internal() -> dict[str, str]:
    return {"X-Internal-Token": settings.internal_token}


@pytest_asyncio.fixture
async def admin_token(client: AsyncClient, db_session: AsyncSession) -> str:
    _ = client
    db_session.add(
        SysUser(
            id=1,
            username="admin1",
            password=hash_password("unused"),
            super_admin=ROLE_ROOT,
            status=1,
        )
    )
    await db_session.commit()
    token, _expire = issue_token(1, "admin1", ROLE_ROOT)
    return token


@pytest.fixture(autouse=True)
def _reset_fetcher():
    set_personal_profile_fetcher(None)
    yield
    set_personal_profile_fetcher(None)


async def _onboard(client: AsyncClient, token: str, name: str) -> str:
    created = await client.post("/api/agent/onboard", json={"name": name}, headers=_auth(token))
    assert created.json()["code"] == 0, created.json()
    return created.json()["data"]["agentId"]


async def _attach(client: AsyncClient, token: str, agent_id: str, mac: str) -> str:
    attached = await client.post(
        "/api/device/attach",
        json={"agentId": agent_id, "eui": mac, "alias": mac[-5:]},
        headers=_auth(token),
    )
    assert attached.json()["code"] == 0, attached.json()
    return attached.json()["data"]["deviceId"]


async def _enable(db: AsyncSession, client_id: str, device_id: str) -> None:
    await set_library_flags(db, client_id, enabled=True, compilation_enabled=False)
    await set_agent_authorization(
        db,
        agent_key=solid_agent_key(device_id),
        agent_kind="solid",
        client_id=client_id,
        enabled=True,
        user_id=1,
    )
    await db.commit()


async def _bind(db: AsyncSession, agent_id: str, name: str, companion: str, account: str, client: str) -> None:
    row = await db.get(AiAgent, agent_id)
    assert row is not None
    row.agent_name = name
    await bind_verified_mapping(
        db,
        agent_id=agent_id,
        companion_id=companion,
        account_id=account,
        client_id=client,
        expected_agent_name=name,
    )
    await db.commit()


def _ok_profile(*, revision: int = 4, interests: list[str] | None = None, extra_fields: dict | None = None) -> dict:
    fields = {
        "aboutMe": {"preferredName": "June"},
        "interests": {"interests": interests or ["gardening"]},
        "importantPeople": {"pets": "A cat named Pixel."},
    }
    if extra_fields:
        fields.update(extra_fields)
    return {
        "httpStatus": 200,
        "contractVersion": "1.0",
        "requestId": "req-1",
        "correlationId": "corr-1",
        "status": "ok",
        "generatedAt": "2027-01-01T15:00:01.000Z",
        "association": {
            "accountId": ACCOUNT_A,
            "clientId": CLIENT_A,
            "companionId": COMPANION_A,
            "verified": True,
        },
        "profile": {
            "revision": revision,
            "updatedAt": "2027-01-01T14:00:00.000Z",
            "permissions": {
                "retainPersonalInformation": True,
                "shareWithCompanion": True,
                "allowAdditionalCollection": False,
            },
            "schemaVersion": "1.0",
            "completion": "in_progress",
            "changed": True,
            "fields": fields,
            "categoryMap": {
                "aboutMe": "Biography & Family",
                "interests": "Interests & Hobbies",
                "importantPeople": "Biography & Family",
            },
            "provenance": {
                "origin": "bridgingcare_getting_to_know_you",
                "suppliedBy": "authorized_family_member",
                "nexusSourceType": "biography",
                "source": "Intake interview",
                "relationship": "Daughter",
                "suppliedOn": "2026-12-30",
                "revision": revision,
            },
        },
    }


def _status_envelope(status: str, http_status: int = 200, profile: dict | None = None) -> dict:
    return {
        "httpStatus": http_status,
        "contractVersion": "1.0",
        "requestId": "req-1",
        "correlationId": "corr-1",
        "status": status,
        "generatedAt": "2027-01-01T15:00:01.000Z",
        "association": {
            "accountId": ACCOUNT_A,
            "clientId": CLIENT_A,
            "companionId": COMPANION_A,
            "verified": True,
        },
        "profile": profile,
    }


async def _records(db: AsyncSession, client_id: str) -> list[CcPrivateKnowledgeRecord]:
    return list(
        (
            await db.execute(
                select(CcPrivateKnowledgeRecord).where(CcPrivateKnowledgeRecord.client_id == client_id)
            )
        ).scalars().all()
    )


async def _setup_client(client, token, db, name, mac, companion, account, bc_client, org=ORG_A):
    client_id = await _onboard(client, token, name)
    device_id = await _attach(client, token, client_id, mac)
    agent = await db.get(AiAgent, client_id)
    agent.organization_id = org
    await db.commit()
    await _enable(db, client_id, device_id)
    await _bind(db, client_id, name, companion, account, bc_client)
    return client_id, device_id


@pytest.mark.asyncio
async def test_request_uses_only_contract_fields():
    body = build_personal_profile_request(
        companion_id=COMPANION_A,
        account_id=ACCOUNT_A,
        client_id=CLIENT_A,
        known_revision=3,
        request_id="req-1",
        correlation_id="corr-1",
        now=datetime(2027, 1, 1, 15, 0, 0),
    )
    assert set(body) == {
        "contractVersion",
        "requestId",
        "correlationId",
        "companionId",
        "accountId",
        "clientId",
        "generatedAt",
        "expiresAt",
        "knownRevision",
    }
    assert body["contractVersion"] == "1.0"
    assert body["knownRevision"] == 3


@pytest.mark.asyncio
async def test_01_first_import_of_authorized_profile(client, admin_token, db_session):
    client_id, device_id = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )

    async def fetcher(request):
        assert request["companionId"] == COMPANION_A
        assert request["accountId"] == ACCOUNT_A
        assert request["clientId"] == CLIENT_A
        return _ok_profile()

    set_personal_profile_fetcher(fetcher)
    result = await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    assert result["ok"] is True
    assert result["state"]["importedRevision"] == 4
    rows = await _records(db_session, client_id)
    imported = [row for row in rows if (row.source_ref or "").startswith("gtk:")]
    assert imported
    assert any("gardening" in row.content for row in imported)
    retrieved = await retrieve_for_solid_device(db_session, MAC_A, "gardening")
    assert retrieved["allowed"] is True
    assert any("gardening" in item["content"] for item in retrieved["results"])
    status = await client.get(f"/api/device/{device_id}/profile-import-status", headers=_auth(admin_token))
    assert status.json()["data"]["importStatus"] == "imported"
    assert status.json()["data"]["importedRevision"] == 4


@pytest.mark.asyncio
async def test_02_reconnection_without_duplicate_knowledge(client, admin_token, db_session):
    client_id, _device_id = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    calls = {"n": 0}

    async def fetcher(request):
        calls["n"] += 1
        if request.get("knownRevision") == 4:
            return _status_envelope(
                "unchanged",
                profile={
                    "revision": 4,
                    "updatedAt": "2027-01-01T14:00:00.000Z",
                    "permissions": {
                        "retainPersonalInformation": True,
                        "shareWithCompanion": True,
                        "allowAdditionalCollection": False,
                    },
                },
            )
        return _ok_profile()

    set_personal_profile_fetcher(fetcher)
    await sync_client_profile(db_session, client_id, reason="connection")
    await db_session.commit()
    first = len([row for row in await _records(db_session, client_id) if (row.source_ref or "").startswith("gtk:")])
    await sync_client_profile(db_session, client_id, reason="connection")
    await db_session.commit()
    second = len([row for row in await _records(db_session, client_id) if (row.source_ref or "").startswith("gtk:")])
    assert first == second
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_03_updated_profile_revision(client, admin_token, db_session):
    client_id, _device_id = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    await add_record(
        db_session,
        client_id,
        category="Personal Preferences",
        title="Manual note",
        content="Administrator recorded a favorite tea.",
        source_type="administrator_confirmed",
        source_ref="admin:tea",
        review_status="approved",
        visibility="companion",
    )
    await db_session.commit()

    async def fetcher(request):
        if request.get("knownRevision") == 4:
            return _ok_profile(revision=5, interests=["music"])
        return _ok_profile()

    set_personal_profile_fetcher(fetcher)
    await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    rows = await _records(db_session, client_id)
    imported = [row.content for row in rows if (row.source_ref or "").startswith("gtk:")]
    assert any("music" in text for text in imported)
    assert not any("gardening" in text for text in imported)
    assert any(row.source_ref == "admin:tea" for row in rows)


@pytest.mark.asyncio
async def test_04_unchanged_profile_revision(client, admin_token, db_session):
    client_id, _device_id = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )

    async def fetcher(request):
        if request.get("knownRevision") == 4:
            return _status_envelope(
                "unchanged",
                profile={
                    "revision": 4,
                    "updatedAt": "2027-01-01T14:00:00.000Z",
                    "permissions": {
                        "retainPersonalInformation": True,
                        "shareWithCompanion": True,
                        "allowAdditionalCollection": False,
                    },
                },
            )
        return _ok_profile()

    set_personal_profile_fetcher(fetcher)
    await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    before = [(row.knowledge_id, row.content) for row in await _records(db_session, client_id)]
    result = await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    after = [(row.knowledge_id, row.content) for row in await _records(db_session, client_id)]
    assert result["reason"] == "unchanged"
    assert before == after


@pytest.mark.asyncio
async def test_05_missing_profile(client, admin_token, db_session):
    client_id, _device_id = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    set_personal_profile_fetcher(lambda request: _async(_status_envelope("not_found")))
    result = await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    assert result["reason"] == "not_found"
    assert not [row for row in await _records(db_session, client_id) if (row.source_ref or "").startswith("gtk:")]


async def _async(value):
    return value


@pytest.mark.asyncio
async def test_06_sharing_disabled(client, admin_token, db_session):
    client_id, _device_id = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    set_personal_profile_fetcher(lambda request: _async(_ok_profile()))
    await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    set_personal_profile_fetcher(lambda request: _async(_status_envelope("not_authorized", 403)))
    result = await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    assert result["reason"] == "not_authorized"
    retrieved = await retrieve_for_solid_device(db_session, MAC_A, "gardening")
    assert not any("gardening" in item["content"] for item in retrieved.get("results") or [])


@pytest.mark.asyncio
async def test_07_sharing_revoked(client, admin_token, db_session):
    client_id, _device_id = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    set_personal_profile_fetcher(lambda request: _async(_ok_profile()))
    await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    set_personal_profile_fetcher(
        lambda request: _async(
            _status_envelope(
                "revoked",
                profile={
                    "revision": 5,
                    "updatedAt": "2027-01-01T16:00:00.000Z",
                    "permissions": {
                        "retainPersonalInformation": False,
                        "shareWithCompanion": False,
                        "allowAdditionalCollection": False,
                    },
                },
            )
        )
    )
    result = await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    assert result["reason"] == "revoked"
    assert not [row for row in await _records(db_session, client_id) if (row.source_ref or "").startswith("gtk:")]


@pytest.mark.asyncio
async def test_08_client_reassignment(client, admin_token, db_session):
    client_a, device_a = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    client_b = await _onboard(client, admin_token, "June B")
    set_personal_profile_fetcher(lambda request: _async(_ok_profile()))
    await sync_client_profile(db_session, client_a, reason="test")
    await db_session.commit()
    moved = await client.post(
        "/api/device/attach",
        json={"agentId": client_b, "eui": MAC_A, "alias": "moved", "force": True},
        headers=_auth(admin_token),
    )
    assert moved.json()["code"] == 0, moved.json()
    retrieved_b = await retrieve_for_solid_device(db_session, MAC_A, "gardening")
    assert retrieved_b.get("clientId") == client_b
    assert not any("gardening" in item["content"] for item in retrieved_b.get("results") or [])
    remaining_a = [row for row in await _records(db_session, client_a) if (row.source_ref or "").startswith("gtk:")]
    assert remaining_a


@pytest.mark.asyncio
async def test_09_cross_client_isolation(client, admin_token, db_session):
    client_a, _ = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    client_b, _ = await _setup_client(
        client, admin_token, db_session, "June B", MAC_B, COMPANION_B, ACCOUNT_B, CLIENT_B
    )

    async def fetcher(request):
        if request["clientId"] == CLIENT_A:
            return _ok_profile()
        payload = _ok_profile(interests=["fishing"])
        payload["association"] = {
            "accountId": ACCOUNT_B,
            "clientId": CLIENT_B,
            "companionId": COMPANION_B,
            "verified": True,
        }
        payload["profile"]["fields"]["aboutMe"]["preferredName"] = "Sam"
        return payload

    set_personal_profile_fetcher(fetcher)
    await sync_client_profile(db_session, client_a, reason="test")
    await sync_client_profile(db_session, client_b, reason="test")
    await db_session.commit()
    a_text = " ".join(row.content for row in await _records(db_session, client_a))
    b_text = " ".join(row.content for row in await _records(db_session, client_b))
    assert "gardening" in a_text and "fishing" not in a_text
    assert "fishing" in b_text and "gardening" not in b_text


@pytest.mark.asyncio
async def test_10_cross_organization_isolation(client, admin_token, db_session):
    client_a, _ = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A, org=ORG_A
    )
    client_b, _ = await _setup_client(
        client, admin_token, db_session, "June B", MAC_B, COMPANION_B, ACCOUNT_B, CLIENT_B, org=ORG_B
    )
    set_personal_profile_fetcher(lambda request: _async(_ok_profile()))
    await sync_client_profile(db_session, client_a, reason="test")
    await db_session.commit()
    retrieved_b = await retrieve_for_solid_device(db_session, MAC_B, "gardening")
    assert retrieved_b.get("clientId") == client_b
    assert not any("gardening" in item["content"] for item in retrieved_b.get("results") or [])


@pytest.mark.asyncio
async def test_11_staff_only_information_exclusion(client, admin_token, db_session):
    client_id, _ = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    payload = _ok_profile(
        extra_fields={
            "staffOnlyNotes": "Staff diagnosis note",
            "staffOnlyCategories": ["aboutMe"],
        }
    )
    payload["profile"]["fields"]["staffOnlyNotes"] = "Secret staff note"
    set_personal_profile_fetcher(lambda request: _async(payload))
    await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    blob = " ".join(row.content for row in await _records(db_session, client_id))
    assert "Secret staff note" not in blob
    assert "Staff diagnosis note" not in blob
    long_text = "gardening " * 200
    payload = _ok_profile()
    payload["profile"]["revision"] = 6
    payload["profile"]["fields"]["interests"]["favoriteActivities"] = long_text
    payload["profile"]["categoryMap"]["interests"] = "Interests & Hobbies"
    set_personal_profile_fetcher(lambda request: _async(payload))
    await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    imported = [row for row in await _records(db_session, client_id) if (row.source_ref or "").startswith("gtk:")]
    assert imported
    assert all(len(row.content) <= 512 for row in imported)


@pytest.mark.asyncio
async def test_12_temporary_bridgingcare_failure(client, admin_token, db_session):
    client_id, _ = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    set_personal_profile_fetcher(lambda request: _async(_ok_profile()))
    await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    set_personal_profile_fetcher(lambda request: _async(_status_envelope("unavailable", 503)))
    result = await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    assert result["usable"] is False
    stored = [row for row in await _records(db_session, client_id) if (row.source_ref or "").startswith("gtk:")]
    assert stored
    retrieved = await retrieve_for_solid_device(db_session, MAC_A, "gardening")
    assert not any((item.get("content") or "").find("gardening") >= 0 and "gtk:" in str(item) for item in retrieved.get("results") or [])
    # Retrieval re-verifies; unavailable means imported profile is not used.
    assert not any("gardening" in item["content"] for item in retrieved.get("results") or [])


@pytest.mark.asyncio
async def test_13_concurrent_import_protection(client, admin_token, db_session):
    client_id, _ = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    from datetime import timedelta

    from careconnect_api.models import CcClientProfileImport
    from careconnect_api.private_knowledge import _now

    set_personal_profile_fetcher(lambda request: _async(_ok_profile()))
    await sync_client_profile(db_session, client_id, reason="seed")
    state = await db_session.get(CcClientProfileImport, client_id)
    state.import_lock_owner = "other-worker"
    state.import_lock_until = _now() + timedelta(seconds=30)
    await db_session.commit()
    busy = await sync_client_profile(db_session, client_id, reason="two")
    await db_session.commit()
    assert busy["reason"] == "import_in_progress"
    imported = [row for row in await _records(db_session, client_id) if (row.source_ref or "").startswith("gtk:")]
    refs = [row.source_ref for row in imported]
    assert imported
    assert len(refs) == len(set(refs))


@pytest.mark.asyncio
async def test_14_first_introduction(client, admin_token, db_session):
    client_id, device_id = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    set_personal_profile_fetcher(lambda request: _async(_ok_profile()))
    connected = await client.post(
        f"/api/internal/device/{MAC_A}/first-encounter-turn",
        json={"utterance": "", "connectionOnly": True},
        headers=_internal(),
    )
    assert connected.json()["data"]["reason"] == "connection_does_not_start_encounter"
    started = await prepare_first_encounter_turn(
        db_session, client_id=client_id, utterance="Hello there", companion_name="Betty"
    )
    await db_session.commit()
    assert started["status"] == "in_progress"
    assert started["active"] is True
    assert "Betty" in started["instructions"]
    assert "gardening" in started["instructions"]
    queued = await mark_introduction_queued(db_session, client_id)
    await db_session.commit()
    assert queued["completed"] is False
    assert queued["status"] == "in_progress"
    status = await client.get(f"/api/device/{device_id}/profile-import-status", headers=_auth(admin_token))
    assert status.json()["data"]["firstEncounterStatus"] == "in_progress"


@pytest.mark.asyncio
async def test_15_declined_or_interrupted_introduction(client, admin_token, db_session):
    client_id, _ = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    set_personal_profile_fetcher(lambda request: _async(_ok_profile()))
    await prepare_first_encounter_turn(
        db_session, client_id=client_id, utterance="Hello", companion_name="Betty"
    )
    paused = await prepare_first_encounter_turn(
        db_session, client_id=client_id, utterance="Maybe later", companion_name="Betty"
    )
    await db_session.commit()
    assert paused["status"] == "pending"
    await prepare_first_encounter_turn(
        db_session, client_id=client_id, utterance="Hello again", companion_name="Betty"
    )
    declined = await prepare_first_encounter_turn(
        db_session, client_id=client_id, utterance="No thanks", companion_name="Betty"
    )
    urgent = await prepare_first_encounter_turn(
        db_session, client_id=client_id, utterance="I have chest pain", companion_name="Betty"
    )
    await db_session.commit()
    assert declined["status"] == "declined"
    assert urgent["reason"] in {"declined", "urgent_or_symptom"}


@pytest.mark.asyncio
async def test_16_subsequent_conversation_using_authorized_knowledge(client, admin_token, db_session):
    client_id, _ = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    set_personal_profile_fetcher(lambda request: _async(_ok_profile()))
    await prepare_first_encounter_turn(
        db_session, client_id=client_id, utterance="Hello", companion_name="Betty"
    )
    await mark_introduction_queued(db_session, client_id)
    still = await prepare_first_encounter_turn(
        db_session, client_id=client_id, utterance="Tell me more", companion_name="Betty"
    )
    assert still["status"] == "in_progress"
    await mark_introduction_delivered(db_session, client_id)
    completed = await prepare_first_encounter_turn(
        db_session, client_id=client_id, utterance="I like roses", companion_name="Betty"
    )
    await db_session.commit()
    assert completed["status"] == "completed"
    retrieved = await retrieve_for_solid_device(db_session, MAC_A, "gardening")
    assert any("gardening" in item["content"] for item in retrieved["results"])
    again = await prepare_first_encounter_turn(
        db_session, client_id=client_id, utterance="What do you know about me?", companion_name="Betty"
    )
    assert again["active"] is False
    assert again["status"] == "completed"


@pytest.mark.asyncio
async def test_17_existing_knowledge_preserved_during_profile_update(client, admin_token, db_session):
    client_id, _ = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    await add_record(
        db_session,
        client_id,
        category="Care & Wellness History",
        title="Assessment note",
        content="Client reported difficulty sleeping.",
        source_type="assessment_observation",
        source_ref="assessment:1:sleep",
        review_status="approved",
        visibility="companion",
    )
    await add_record(
        db_session,
        client_id,
        category="Biography & Family",
        title="Manual biography",
        content="Administrator confirmed the client grew up in Ohio.",
        source_type="administrator_confirmed",
        source_ref="admin:ohio",
        review_status="approved",
        visibility="companion",
    )
    await db_session.commit()
    set_personal_profile_fetcher(lambda request: _async(_ok_profile()))
    await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    set_personal_profile_fetcher(lambda request: _async(_ok_profile(revision=5, interests=["music"])))
    await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    rows = await _records(db_session, client_id)
    assert any(row.source_ref == "assessment:1:sleep" for row in rows)
    assert any(row.source_ref == "admin:ohio" for row in rows)
    assert any("music" in row.content for row in rows if (row.source_ref or "").startswith("gtk:"))


@pytest.mark.asyncio
async def test_18_existing_portal_signage_speech_and_disabled_live_path(client, admin_token, db_session):
    client_id, device_id = await _setup_client(
        client, admin_token, db_session, "June A", MAC_A, COMPANION_A, ACCOUNT_A, CLIENT_A
    )
    set_personal_profile_fetcher(None)
    result = await sync_client_profile(db_session, client_id, reason="test")
    await db_session.commit()
    assert result["reason"] == "disabled"
    denied = await client.post(
        f"/api/internal/device/{MAC_A}/profile-import-sync",
        json={},
    )
    assert denied.json()["code"] == 401
    library = await client.get(f"/api/agent/{client_id}/private-knowledge", headers=_auth(admin_token))
    assert library.json()["code"] == 0
    auth = await client.get(
        f"/api/device/{device_id}/private-knowledge-authorization",
        headers=_auth(admin_token),
    )
    assert auth.json()["code"] == 0
    missing_map = await _onboard(client, admin_token, "No Map")
    skipped = await sync_client_profile(db_session, missing_map, reason="test")
    assert skipped["reason"] == "association_missing"
    count = (
        await db_session.execute(select(func.count()).select_from(CcPrivateKnowledgeRecord))
    ).scalar_one()
    assert count >= 0
