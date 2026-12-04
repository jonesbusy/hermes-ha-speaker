"""Hermes Agent as the conversation agent of a single Assist speaker."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import HermesApi, HermesAuthError, HermesError
from .const import API_KEY, URL

type HermesEntry = ConfigEntry[HermesApi]

PLATFORMS = [Platform.CONVERSATION]


async def async_setup_entry(hass: HomeAssistant, entry: HermesEntry) -> bool:
    api = HermesApi(async_get_clientsession(hass), entry.data[URL], entry.data[API_KEY])
    try:
        await api.check()
    except HermesAuthError as err:
        raise ConfigEntryError("Hermes rejected the API key") from err
    except HermesError as err:
        raise ConfigEntryNotReady(f"Hermes not reachable: {err}") from err
    entry.runtime_data = api
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HermesEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
