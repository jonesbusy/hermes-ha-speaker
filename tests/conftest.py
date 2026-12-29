"""Shared fixtures: a loaded entry and a fake Hermes server."""

import asyncio
from collections.abc import Generator
from contextlib import ExitStack
import re
from typing import Any
from unittest.mock import AsyncMock, patch

from bleak_retry_connector import bleak_manager
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.hermes_speaker import api
from custom_components.hermes_speaker.const import API_KEY, DOMAIN, URL

HERMES = "http://hermes.lan:8642"
MODELS = f"{HERMES}/v1/models"
RUNS = f"{HERMES}/v1/runs"
AGENT = "conversation.hermes"


@pytest.fixture(autouse=True, scope="session")
def mock_bluetooth_adapters() -> Generator[None]:
    """Mock Bluetooth discovery independently of the HA test plugin API."""
    bleak_manager.get_global_bluez_manager_with_timeout._has_dbus_socket = False

    with ExitStack() as stack:
        stack.enter_context(
            patch(
                "habluetooth.channels.bluez.MGMTBluetoothCtl.setup",
                AsyncMock(side_effect=OSError),
            )
        )
        stack.enter_context(patch("habluetooth.util.recover_adapter_with_result"))
        stack.enter_context(patch("bluetooth_auto_recovery.recover_adapter"))
        stack.enter_context(
            patch("bluetooth_adapters.systems.platform.system", return_value="Linux")
        )
        stack.enter_context(
            patch("bluetooth_adapters.systems.linux.LinuxAdapters.refresh")
        )
        stack.enter_context(
            patch(
                "bluetooth_adapters.systems.linux.LinuxAdapters.adapters",
                {
                    "hci0": {
                        "address": "00:00:00:00:00:01",
                        "hw_version": "usb:v1D6Bp0246d053F",
                        "passive_scan": False,
                        "sw_version": "homeassistant",
                        "manufacturer": "ACME",
                        "product": "Bluetooth Adapter 5.0",
                        "product_id": "aa01",
                        "vendor_id": "cc01",
                    },
                },
            )
        )
        yield


def started(aioclient_mock: AiohttpClientMocker) -> list[tuple[dict, dict]]:
    """(body, headers) of every run started on Hermes so far."""
    return [
        (call[2], call[3])
        for call in aioclient_mock.mock_calls
        if call[0] == "POST" and str(call[1]) == RUNS
    ]


def sent(aioclient_mock: AiohttpClientMocker) -> list[dict[str, Any]]:
    """Bodies of every run started on Hermes so far."""
    return [body for body, _ in started(aioclient_mock)]


class FakeHermes:
    """The /v1/runs API. Runs finish once `release` is set (at once by default)."""

    def __init__(
        self,
        aioclient_mock: AiohttpClientMocker,
        text: str = "Trois nouveaux mails.",
        *,
        slow: bool = False,
        final: dict[str, Any] | None = None,
        stop_status: int = 200,
        ignore_stop: bool = False,
    ) -> None:
        self.release = asyncio.Event()
        if not slow:
            self.release.set()
        self.accept = asyncio.Event()  # clear it to hold POST /v1/runs
        self.accept.set()
        self.stop_status = stop_status
        self.ignore_stop = ignore_stop  # accept the stop, keep running
        self.final = final or {"status": "completed", "output": text}
        self.stopped: list[str] = []
        self.count = 0
        aioclient_mock.post(re.compile(r"/v1/runs$"), side_effect=self._start)
        aioclient_mock.post(re.compile(r"/v1/runs/[^/]+/stop$"), side_effect=self._stop)
        aioclient_mock.get(re.compile(r"/v1/runs/[^/]+$"), side_effect=self._status)

    async def _start(self, method, url, data):
        await self.accept.wait()
        self.count += 1
        run = {"run_id": f"run_{self.count}", "status": "started"}
        return AiohttpClientMockResponse(method, url, json=run, status=202)

    async def _stop(self, method, url, data):
        run_id = str(url).split("/")[-2]
        if self.stop_status != 200:
            return AiohttpClientMockResponse(method, url, status=self.stop_status)
        if not self.ignore_stop:
            self.stopped.append(run_id)
        return AiohttpClientMockResponse(
            method, url, json={"run_id": run_id, "status": "stopping"}
        )

    async def _status(self, method, url, data):
        run_id = str(url).rsplit("/", 1)[-1]
        if run_id in self.stopped:
            status = {"status": "cancelled"}
        elif self.release.is_set():
            status = self.final
        else:
            status = {"status": "running"}
        return AiohttpClientMockResponse(method, url, json={"run_id": run_id, **status})


@pytest.fixture(autouse=True)
async def _ha(hass: HomeAssistant, enable_custom_integrations) -> None:
    assert await async_setup_component(hass, "homeassistant", {})


@pytest.fixture(autouse=True)
def _fast_polling():
    with patch.object(api, "POLL_SECONDS", 0.01):
        yield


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
