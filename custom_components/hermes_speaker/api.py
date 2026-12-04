"""Small client for the Hermes gateway API server."""

from __future__ import annotations

from typing import Any

import aiohttp


class HermesError(Exception):
    """Hermes answered with an error."""


class HermesAuthError(HermesError):
    """Hermes rejected the API key."""


class HermesUnavailable(HermesError):
    """Hermes could not be reached in time."""


class HermesApi:
    """Calls GET /v1/models and POST /v1/responses."""

    def __init__(self, session: aiohttp.ClientSession, url: str, key: str) -> None:
        self._session = session
        self._url = url.rstrip("/").removesuffix("/v1")
        self._key = key

    async def check(self) -> None:
        """Raise unless the server is reachable and accepts the key."""
        await self._call("GET", "/v1/models", timeout=10)

    async def ask(
        self,
        text: str,
        *,
        conversation: str,
        instructions: str,
        model: str = "",
        session_key: str = "",
        timeout: float,
    ) -> str:
        """Run one agent turn and return the final spoken text."""
        body: dict[str, Any] = {
            "input": text,
            "conversation": conversation,
            "instructions": instructions,
            "store": True,
        }
        if model:
            body["model"] = model
        headers = {"X-Hermes-Session-Key": session_key} if session_key else {}
        data = await self._call(
            "POST", "/v1/responses", json=body, headers=headers, timeout=timeout
        )
        return last_message(data)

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


def last_message(data: Any) -> str:
    """Text of the last assistant message; earlier items are tool calls."""
    items = data.get("output") if isinstance(data, dict) else None
    for item in reversed(items if isinstance(items, list) else []):
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        content = item.get("content")
        text = "".join(
            part.get("text") or ""
            for part in (content if isinstance(content, list) else [])
            if isinstance(part, dict) and part.get("type") in ("output_text", "text")
        ).strip()
        if text:
            return text
    return ""
