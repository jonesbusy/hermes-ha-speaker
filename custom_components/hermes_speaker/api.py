"""Small client for the Hermes gateway API server (runs API)."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

# How often a running Hermes run is polled for its result.
POLL_SECONDS = 1.0

TERMINAL = {"completed", "failed", "cancelled", "interrupted"}


class HermesError(Exception):
    """Hermes answered with an error."""


class HermesAuthError(HermesError):
    """Hermes rejected the API key."""


class HermesUnavailable(HermesError):
    """Hermes could not be reached in time."""


class HermesCancelled(HermesError):
    """The run was stopped on the server."""


class HermesApi:
    """Calls /v1/models and the /v1/runs endpoints."""

    def __init__(self, session: aiohttp.ClientSession, url: str, key: str) -> None:
        self._session = session
        self._url = url.rstrip("/").removesuffix("/v1")
        self._key = key

    async def check(self) -> None:
        """Raise unless the server is reachable and accepts the key."""
        await self._call("GET", "/v1/models", timeout=10)

    async def start(
        self,
        text: str,
        *,
        session_id: str,
        instructions: str,
        turn_id: str,
        model: str = "",
        session_key: str = "",
    ) -> str:
        """Start one agent turn and return its run ID."""
        body: dict[str, Any] = {
            "input": text,
            "session_id": session_id,
            "instructions": instructions,
        }
        if model:
            body["model"] = model
        headers = {"Idempotency-Key": turn_id}
        if session_key:
            headers["X-Hermes-Session-Key"] = session_key
        data = await self._call(
            "POST", "/v1/runs", json=body, headers=headers, timeout=30
        )
        run_id = data.get("run_id") if isinstance(data, dict) else None
        if not isinstance(run_id, str) or not run_id:
            raise HermesError("Hermes accepted the run without a run_id")
        return run_id

    async def result(self, run_id: str) -> str:
        """Wait for the run to end and return its final text."""
        while True:
            data = await self._call("GET", f"/v1/runs/{run_id}", timeout=30)
            status = data.get("status") if isinstance(data, dict) else None
            if status == "completed":
                output = data.get("output")
                return output.strip() if isinstance(output, str) else ""
            if status in ("cancelled", "interrupted"):
                raise HermesCancelled(status)
            if status == "failed":
                raise HermesError(f"run failed: {data.get('error')}")
            await asyncio.sleep(POLL_SECONDS)

    async def status(self, run_id: str) -> str:
        """Return the run's current status without waiting."""
        data = await self._call("GET", f"/v1/runs/{run_id}", timeout=10)
        return str(data.get("status")) if isinstance(data, dict) else ""

    async def stop(self, run_id: str) -> str:
        """Ask the server to interrupt the run; returns its new status."""
        data = await self._call("POST", f"/v1/runs/{run_id}/stop", timeout=10)
        return str(data.get("status")) if isinstance(data, dict) else ""

    async def _call(
        self,
        method: str,
        path: str,
        *,
        timeout: float,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> Any:
        try:
            async with self._session.request(
                method,
                self._url + path,
                headers={"Authorization": f"Bearer {self._key}", **(headers or {})},
                timeout=aiohttp.ClientTimeout(total=timeout),
                **kwargs,
            ) as resp:
                if resp.status in (401, 403):
                    raise HermesAuthError
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    data = None
                if resp.status >= 400:
                    raise HermesError(f"HTTP {resp.status}: {data}")
                return data
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HermesUnavailable(repr(err)) from err
