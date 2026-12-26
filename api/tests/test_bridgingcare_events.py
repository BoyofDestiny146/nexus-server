"""Escalation and trigger-report JSON. No live BridgingCare POST."""
from __future__ import annotations

import json
from datetime import datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.bridgingcare_delivery import bridgingcare_execute_enabled
from careconnect_api.bridgingcare_events import (
    KIND_ESCALATION,
    KIND_TRIGGER,
    bridgingcare_event_execute_enabled,
    display_text_for_report,
    escalation_payload,
    event_url,
    request_trigger_report,
    send_escalation_event,
    spoken_report,
    trigger_payload,
)
from careconnect_api.bridgingcare_mapping import (
    BETTY_ACCOUNT_ID,
    BETTY_CLIENT_ID,
    BETTY_COMPANION_ID,
    BILL_BOB_AGENT_ID,
)
from careconnect_api.command_trigger import _LAST_FIRE, evaluate_utterance
from careconnect_api.models import AiAgent, AiDevice, CcBridgingcareCompanionMap, CcBridgingcareEvent
from careconnect_api.settings import settings

MAC = "80:45:6B:4D:5D:74"


def test_event_execute_stays_off_and_does_not_enable_scheduled_delivery():
    assert bridgingcare_event_execute_enabled() is False
    assert bridgingcare_execute_enabled() is False


def test_event_urls_are_siblings_of_assessment_ingest(monkeypatch):
    monkeypatch.setattr(
        settings,
        "bridgingcare_ingest_url",
        "https://example.test/staging/registration/integrations/nexus/assessments",
    )
    assert event_url(KIND_ESCALATION).endswith("/registration/integrations/nexus/escalations")
    assert event_url(KIND_TRIGGER).endswith("/registration/integrations/nexus/trigger-reports")


def test_escalation_payload_never_asks_for_calls_or_sms():
    payload = escalation_payload(
        event_id="esc:1",
        companion_id=BETTY_COMPANION_ID,
        account_id=BETTY_ACCOUNT_ID,
        client_id=BETTY_CLIENT_ID,
        phrase="Chest pain",
        utterance="Chest pain",
    )
    assert payload["callTree"] == {"notify": True, "placeCalls": False, "placeSms": False}
    assert payload["kind"] == KIND_ESCALATION


def test_spoken_report_prefers_message_and_display_text_is_screen_safe():
    assert spoken_report({"message": "Heart rate is steady.", "report": "longer"}) == "Heart rate is steady."
    assert display_text_for_report("Heart rate is steady.") == "Heart rate is steady."
    assert display_text_for_report("See https://example.test") is None


async def _seed_mapped_client(db: AsyncSession) -> None:
    db.add(AiAgent(id=BILL_BOB_AGENT_ID, agent_name="Bill Bob", organization_id="org-a"))
    db.add(AiDevice(id="dev-betty", mac_address=MAC, agent_id=BILL_BOB_AGENT_ID))
    db.add(
        CcBridgingcareCompanionMap(
            agent_id=BILL_BOB_AGENT_ID,
            companion_id=BETTY_COMPANION_ID,
            account_id=BETTY_ACCOUNT_ID,
            client_id=BETTY_CLIENT_ID,
            expected_agent_name="Bill Bob",
            verified_at=datetime.now(),
        )
    )
    await db.commit()


@pytest.mark.asyncio
async def test_escalation_holds_json_when_event_execute_is_off(db_session: AsyncSession, monkeypatch):
    await _seed_mapped_client(db_session)
    posted = {"count": 0}

    async def boom(*_args, **_kwargs):
        posted["count"] += 1
        raise AssertionError("must not POST while event execute is off")

    monkeypatch.setattr("careconnect_api.bridgingcare_events._post_event", boom)
    result = await send_escalation_event(
        db_session,
        agent_id=BILL_BOB_AGENT_ID,
        message_id=12,
        phrase="Chest pain",
        utterance="Chest pain",
    )
    assert result["posted"] is False
    assert result["reason"] == "event_execute_disabled"
    assert result["callsPlaced"] is False
    assert posted["count"] == 0
    from sqlalchemy import select

    row = (
        await db_session.execute(select(CcBridgingcareEvent).where(CcBridgingcareEvent.event_key.startswith("esc")))
    ).scalar_one()
    payload = json.loads(row.payload_json)
    assert payload["callTree"]["placeCalls"] is False
    assert payload["callTree"]["placeSms"] is False
    assert "x-api-key" not in row.payload_json


@pytest.mark.asyncio
async def test_escalation_posts_record_only_json_when_event_execute_is_on(
    db_session: AsyncSession, monkeypatch
):
    await _seed_mapped_client(db_session)
    monkeypatch.setenv("BRIDGINGCARE_EVENT_EXECUTE_ENABLED", "true")
    captured: dict = {}

    async def fake_post(kind, payload):
        captured["kind"] = kind
        captured["payload"] = payload
        return 201, {"recorded": True, "incidentId": "inc-1", "notificationsSent": False, "callsPlaced": False, "smsPlaced": False}, None

    monkeypatch.setattr("careconnect_api.bridgingcare_events._post_event", fake_post)
    result = await send_escalation_event(
        db_session,
        agent_id=BILL_BOB_AGENT_ID,
        message_id=13,
        phrase="I cannot breathe",
        utterance="I cannot breathe",
    )
    assert result["posted"] is True
    assert result["incidentId"] == "inc-1"
    assert captured["kind"] == KIND_ESCALATION
    assert captured["payload"]["callTree"]["placeCalls"] is False
    assert bridgingcare_execute_enabled() is False


@pytest.mark.asyncio
async def test_escalation_accepts_bound_mac_companion_id(
    db_session: AsyncSession, monkeypatch
):
    db_session.add(AiAgent(id=BILL_BOB_AGENT_ID, agent_name="Henry Morgan", organization_id="org-a"))
    db_session.add(
        CcBridgingcareCompanionMap(
            agent_id=BILL_BOB_AGENT_ID,
            companion_id=MAC,
            account_id=BETTY_ACCOUNT_ID,
            client_id=BETTY_CLIENT_ID,
            expected_agent_name="Henry Morgan",
            verified_at=datetime.now(),
        )
    )
    await db_session.commit()
    monkeypatch.setenv("BRIDGINGCARE_EVENT_EXECUTE_ENABLED", "true")
    captured: dict = {}

    async def fake_post(kind, payload):
        captured["kind"] = kind
        captured["payload"] = payload
        return 201, {"recorded": True, "incidentId": "inc-mac", "notificationsSent": False, "callsPlaced": False, "smsPlaced": False}, None

    monkeypatch.setattr("careconnect_api.bridgingcare_events._post_event", fake_post)
    result = await send_escalation_event(
        db_session,
        agent_id=BILL_BOB_AGENT_ID,
        message_id=14,
        phrase="Chest pain",
        utterance="Chest pain",
    )
    assert result["posted"] is True
    assert captured["payload"]["companionId"] == MAC
    assert captured["payload"]["callTree"]["placeCalls"] is False
    assert captured["payload"]["callTree"]["placeSms"] is False


@pytest.mark.asyncio
async def test_trigger_report_is_spoken_when_portal_returns_a_message(
    client, admin_token, db_session: AsyncSession, monkeypatch
):
    _LAST_FIRE.clear()
    await _seed_mapped_client(db_session)
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Health Status from Portal", "libraryType": "care_wellness"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Bio-Watch",
            "phrases": ["heart"],
            "matchingMethod": "keyword",
            "spokenResponse": "I am checking on that.",
            "actions": [
                {"type": "spoken_response", "order": 10, "text": "I am checking on that."},
                {"type": "care_wellness_assessment", "order": 20},
            ],
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert added.json()["code"] == 0, added.json()
    await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": BILL_BOB_AGENT_ID},
        headers={"Authorization": f"Bearer {admin_token}"},
    )

    async def fake_assessment(db, agent_id, message_id):
        _ = (db, agent_id, message_id)
        return {"status": "completed", "assessmentId": 9, "riskLevel": "low", "reason": "assessment_completed"}

    async def fake_report(*_args, **_kwargs):
        return {
            "status": "completed",
            "reason": "reported",
            "posted": True,
            "message": "The portal report says the latest heart reading is steady.",
            "displayText": "Heart reading is steady.",
        }

    monkeypatch.setattr("careconnect_api.command_trigger_runtime._run_assessment", fake_assessment)
    monkeypatch.setattr("careconnect_api.bridgingcare_events.request_trigger_report", fake_report)
    hit = await evaluate_utterance(
        db_session,
        utterance="heart",
        agent_id=BILL_BOB_AGENT_ID,
        device_mac=MAC,
        source="voice",
        dry_run=False,
        message_id=90,
    )
    assert hit["matched"] is True
    assert hit["spokenResponse"] == "The portal report says the latest heart reading is steady."
    report = next(row for row in hit["actions"] if row["type"] == "portal_report")
    assert report["result"]["display"]["attempted"] is True
    assert report["result"]["displayText"] == "Heart reading is steady."


@pytest.mark.asyncio
async def test_device_trigger_does_not_request_a_portal_report(
    client, admin_token, db_session: AsyncSession, monkeypatch
):
    _LAST_FIRE.clear()
    called = {"count": 0}

    async def boom(*_args, **_kwargs):
        called["count"] += 1
        raise AssertionError("device triggers must not request a portal report")

    monkeypatch.setattr("careconnect_api.bridgingcare_events.request_trigger_report", boom)
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Digital Signage Triggers", "libraryType": "device_interaction"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Weather Trigger",
            "phrases": ["weather"],
            "matchingMethod": "keyword",
            "zoneName": "Weather",
            "spokenResponse": "Here is the weather.",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert added.json()["code"] == 0, added.json()
    db_session.add(AiAgent(id="agent-device", agent_name="Device Client"))
    db_session.add(AiDevice(id="dev-device", mac_address="11:22:33:44:55:66", agent_id="agent-device"))
    await db_session.commit()
    await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": "agent-device"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    hit = await evaluate_utterance(
        db_session,
        utterance="weather",
        agent_id="agent-device",
        device_mac="11:22:33:44:55:66",
        source="voice",
        dry_run=True,
    )
    assert hit["matched"] is True
    assert called["count"] == 0
    assert hit["spokenResponse"] == "Here is the weather."


@pytest.fixture
async def admin_token(client, db_session):
    from careconnect_api.auth import ROLE_ROOT, hash_password, issue_token
    from careconnect_api.models import SysUser

    user = SysUser(id=1, username="admin1", password=hash_password("unused"), super_admin=ROLE_ROOT, status=1)
    db_session.add(user)
    await db_session.commit()
    token, _expire = issue_token(user.id, user.username, ROLE_ROOT)
    return token
