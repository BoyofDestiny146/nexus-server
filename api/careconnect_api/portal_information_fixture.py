"""Inactive Basic Portal Information library template.

Creates a Care & Wellness master library from the development fixture.
Does not bind or activate it for live Agents.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from .command_trigger_library import create_library, create_library_item, update_library

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "basic_portal_information.json"
CONVERSATIONAL_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "conversational_portal_information.json"


def load_basic_portal_information_fixture() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text())


def load_conversational_portal_information_fixture() -> dict[str, Any]:
    return json.loads(CONVERSATIONAL_FIXTURE_PATH.read_text())


async def create_inactive_basic_portal_information_library(db: AsyncSession) -> dict[str, Any]:
    fixture = load_basic_portal_information_fixture()
    created = await create_library(
        db,
        {
            "name": fixture["name"],
            "libraryType": fixture["libraryType"],
            "description": fixture.get("description"),
            "enabled": False,
        },
    )
    for item in fixture.get("triggers") or []:
        await create_library_item(db, created["id"], item)
    created = await update_library(db, created["id"], {"enabled": False})
    created["assignedAgents"] = []
    return created


async def create_inactive_conversational_portal_information_library(db: AsyncSession) -> dict[str, Any]:
    fixture = load_conversational_portal_information_fixture()
    created = await create_library(
        db,
        {
            "name": fixture["name"],
            "libraryType": fixture["libraryType"],
            "description": fixture.get("description"),
            "enabled": False,
        },
    )
    for item in fixture.get("triggers") or []:
        await create_library_item(db, created["id"], item)
    created = await update_library(db, created["id"], {"enabled": False})
    created["assignedAgents"] = []
    return created
