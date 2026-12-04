"""Setup form, options form and translations."""

import json
from pathlib import Path

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.hermes_speaker.const import (
    API_KEY,
    CANCEL_PHRASES,
    DOMAIN,
    HANDOFF_SECONDS,
    IDLE_MINUTES,
    TIMEOUT_SECONDS,
    URL,
)

from .conftest import HERMES, MODELS

COMPONENT = Path(__file__).parents[1] / "custom_components" / DOMAIN


async def test_setup_form_creates_entry(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(MODELS, json={"data": []})
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {URL: f"{HERMES}/v1/", API_KEY: "secret"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert aioclient_mock.mock_calls[0][3]["Authorization"] == "Bearer secret"
    assert str(aioclient_mock.mock_calls[0][1]) == MODELS


@pytest.mark.parametrize(
    ("reply", "error"),
    [({"status": 401}, "invalid_auth"), ({"exc": TimeoutError()}, "cannot_connect")],
)
async def test_setup_form_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, reply, error
) -> None:
    aioclient_mock.get(MODELS, **reply)
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {URL: HERMES, API_KEY: "secret"}
    )
    assert result["errors"] == {"base": error}


async def test_only_one_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT


@pytest.mark.parametrize(
    ("reply", "state"),
    [
        ({"status": 401}, ConfigEntryState.SETUP_ERROR),
        ({"exc": TimeoutError()}, ConfigEntryState.SETUP_RETRY),
    ],
)
async def test_setup_failures(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, reply, state
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data={URL: HERMES, API_KEY: "x"})
    entry.add_to_hass(hass)
    aioclient_mock.get(MODELS, **reply)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is state


async def test_options_emptied_text_turns_feature_off(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        flow["flow_id"], {HANDOFF_SECONDS: 5, IDLE_MINUTES: 0, TIMEOUT_SECONDS: 60}
    )
    await hass.async_block_till_done()
    assert entry.options[CANCEL_PHRASES] == ""
    assert entry.options[HANDOFF_SECONDS] == 5


async def test_unload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(entry.entry_id)


def _keys(data, prefix=""):
    if not isinstance(data, dict):
        return {prefix}
    return set().union(*(_keys(v, f"{prefix}/{k}") for k, v in data.items()))


def test_translations_match_strings() -> None:
    strings = json.loads((COMPONENT / "strings.json").read_text())
    assert json.loads((COMPONENT / "translations/en.json").read_text()) == strings
    french = json.loads((COMPONENT / "translations/fr.json").read_text())
    assert _keys(french) == _keys(strings)
