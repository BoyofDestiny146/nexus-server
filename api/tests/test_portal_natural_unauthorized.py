"""Natural Portal wording still obeys Agent authorization."""
from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from careconnect_api.command_trigger import _LAST_FIRE
from careconnect_api.conversation_triggers import evaluate_conversation_turn
from careconnect_api.portal_information_mock import reset_mock
pytest_plugins = ["tests.test_portal_authorization"]

MAC_B = "44:1B:F6:81:A6:84"
SOLID_B = "ab08904bba964185b3c31c93dab0dc34"


@pytest.fixture(autouse=True)
def _reset():
    _LAST_FIRE.clear()
    reset_mock()
    yield
    _LAST_FIRE.clear()
    reset_mock()


@pytest.mark.asyncio
async def test_natural_oxygen_phrase_still_requires_authorization(
    client: AsyncClient, admin_token: str, db_session: AsyncSession, monkeypatch
):
    posted = {"count": 0}

    async def _no_post(payload, transport=None, timeout_s=None):
        posted["count"] += 1
        return 200, {}, None

    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    monkeypatch.setattr(
        "careconnect_api.portal_information_request.post_portal_information", _no_post
    )
    from tests.test_portal_authorization import _enable_admin_global

    await _enable_admin_global(client, admin_token)
    created = await client.post(
        "/api/trigger-libraries",
        json={"name": "Oxygen facts", "libraryType": "care_wellness"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    library_id = created.json()["data"]["id"]
    added = await client.post(
        f"/api/trigger-libraries/{library_id}/triggers",
        json={
            "name": "Blood oxygen",
            "phrases": ["What is my blood oxygen?"],
            "matchingMethod": "keyword",
            "actions": [
                {
                    "type": "portal_information_request",
                    "order": 20,
                    "informationType": "latest_sensor_measurement",
                    "sensorType": "j_style",
                    "metric": "spo2",
                }
            ],
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert added.json()["code"] == 0, added.json()
    assigned = await client.post(
        f"/api/trigger-libraries/{library_id}/assign",
        json={"agentId": SOLID_B},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert assigned.json()["code"] == 0, assigned.json()
    other = await evaluate_conversation_turn(
        db_session,
        utterance="What's my oxygen level?",
        agent_id=SOLID_B,
        session_id="s-natural-unauth",
        device_mac=MAC_B,
    )
    assert other["handled"] is True
    assert other["portalInformation"]["reason"] == "individual_disabled"
    assert posted["count"] == 0
