"""Authorized mocked Portal transport for tests that need spoken facts.

Live conversation tests must enable global execution and Agent authorization,
then mock the HTTP adapter. Isolated mock adapter tests call the mock module
directly and do not use this helper.
"""
from __future__ import annotations

from httpx import AsyncClient

UNAVAILABLE_SPEECH = "The portal information is unavailable right now."
UNAUTHORIZED_SPEECH = "I cannot retrieve that portal information."


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def enable_authorized_mock_portal(
    client: AsyncClient,
    token: str,
    monkeypatch,
    agent_ids: list[str] | tuple[str, ...],
) -> None:
    monkeypatch.setenv("BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    monkeypatch.setenv("CC_BRIDGINGCARE_PORTAL_INFORMATION_EXECUTE_ENABLED", "true")
    enabled = await client.put(
        "/api/settings/bridgingcare-portal-execution",
        json={"enabled": True},
        headers=_auth(token),
    )
    assert enabled.json()["code"] == 0, enabled.json()
    for agent_id in agent_ids:
        authorized = await client.put(
            f"/api/agent/{agent_id}/portal-authorization",
            json={"enabled": True},
            headers=_auth(token),
        )
        assert authorized.json()["code"] == 0, authorized.json()

    async def _post(payload, transport=None, timeout_s=None):
        from careconnect_api.portal_information_mock import mock_portal_information

        return await mock_portal_information(payload)

    monkeypatch.setattr(
        "careconnect_api.portal_information_request.post_portal_information",
        _post,
    )
