"""Shared fixtures: a loaded entry and a fake Hermes server."""

import asyncio
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.hermes_speaker.const import API_KEY, DOMAIN, URL

HERMES = "http://hermes.lan:8642"
MODELS = f"{HERMES}/v1/models"
RESPONSES = f"{HERMES}/v1/responses"
AGENT = "conversation.hermes"


def answer(text: str) -> dict[str, Any]:
    """A Responses payload: a replayed tool call, then the final message."""
    return {
        "output": [
            {"type": "function_call", "name": "ha_get_state"},
            {"type": "function_call_output", "output": "on"},
            {"type": "message", "content": [{"type": "output_text", "text": text}]},
        ]
    }


def sent(aioclient_mock: AiohttpClientMocker) -> list[dict[str, Any]]:
    """Bodies POSTed to Hermes so far."""
    return [call[2] for call in aioclient_mock.mock_calls if call[0] == "POST"]


class SlowHermes:
    """Answers /v1/responses only once `release` is set."""

    def __init__(self, text: str = "Trois nouveaux mails.") -> None:
        self.release = asyncio.Event()
        self.text = text

    async def __call__(self, method, url, data):
        await self.release.wait()
        return AiohttpClientMockResponse(method, url, json=answer(self.text))


@pytest.fixture(autouse=True)
async def _ha(hass: HomeAssistant, enable_custom_integrations) -> None:
    assert await async_setup_component(hass, "homeassistant", {})


@pytest.fixture
async def entry(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, title="Hermes", data={URL: HERMES, API_KEY: "secret"}
    )
    entry.add_to_hass(hass)
    aioclient_mock.get(MODELS, json={"data": []})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
def quick_handoff(hass: HomeAssistant, entry: MockConfigEntry) -> MockConfigEntry:
    """Hand off after 50 ms instead of seconds."""
    hass.config_entries.async_update_entry(entry, options={"handoff_seconds": 0.05})
    return entry
