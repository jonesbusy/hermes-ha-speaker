"""The conversation agent: sends what the speaker heard to Hermes.

There is one speaker, so there is one Hermes conversation at a time. It is
replaced by a fresh one on a reset phrase, a cancel phrase, after a quiet
period, or when a new question arrives while an old one is still running.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import unicodedata

from homeassistant.components import conversation, persistent_notification
from homeassistant.components.assist_satellite import AssistSatelliteEntityFeature
from homeassistant.const import ATTR_SUPPORTED_FEATURES, MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util
from homeassistant.util.ulid import ulid_now

from . import HermesEntry
from .api import HermesAuthError, HermesError, HermesUnavailable
from .const import (
    CANCEL_PHRASES,
    DEFAULTS,
    HANDOFF_MESSAGE,
    HANDOFF_SECONDS,
    IDLE_MINUTES,
    MODEL,
    PROMPT,
    RESET_PHRASES,
    SAY_AUTH,
    SAY_CANCELLED,
    SAY_EMPTY,
    SAY_FAILED,
    SAY_NOTHING_TO_CANCEL,
    SAY_RESET,
    SAY_UNREACHABLE,
    SESSION_KEY,
    TIMEOUT_SECONDS,
)

_LOGGER = logging.getLogger(__name__)

WEEKDAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HermesEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([HermesSpeakerAgent(entry)])


class HermesSpeakerAgent(conversation.ConversationEntity):
    @property
    def supported_languages(self) -> str:
        return MATCH_ALL

    def __init__(self, entry: HermesEntry) -> None:
        self.entry = entry
        self._attr_name = entry.title
        self._attr_unique_id = entry.entry_id
        self._conversation = _new_name()
        self._last_turn = 0.0
        self._running: asyncio.Task[str] | None = None

    def _option(self, key: str):
        return self.entry.options.get(key, DEFAULTS[key])

    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        heard = _plain(user_input.text)
        _LOGGER.debug("Heard %r", user_input.text)

        if heard in _phrases(self._option(CANCEL_PHRASES)):
            cancelled = self._running is not None and self._running.cancel()
            self._restart()
            return _say(
                user_input,
                chat_log,
                SAY_CANCELLED if cancelled else SAY_NOTHING_TO_CANCEL,
            )
        if heard in _phrases(self._option(RESET_PHRASES)):
            self._restart()
            return _say(user_input, chat_log, SAY_RESET)

        idle = float(self._option(IDLE_MINUTES)) * 60
        # Hermes runs one turn per conversation; don't queue behind a slow one.
        if self._running or (idle and time.monotonic() - self._last_turn > idle):
            self._restart()
        self._last_turn = time.monotonic()

        request = self.hass.async_create_background_task(
            self.entry.runtime_data.ask(
                user_input.text,
                conversation=self._conversation,
                instructions=self._instructions(user_input),
                model=self._option(MODEL),
                session_key=self._option(SESSION_KEY),
                timeout=float(self._option(TIMEOUT_SECONDS)),
            ),
            name=f"hermes {self._conversation}",
        )
        handoff = float(self._option(HANDOFF_SECONDS)) or None
        try:
            # asyncio.wait never cancels the request, even if Assist cancels us.
            await asyncio.wait({request}, timeout=handoff)
        except asyncio.CancelledError:
            self._finish_later(request, user_input.satellite_id)
            raise
        if not request.done():
            _LOGGER.debug("No answer after %s s, handing off", handoff)
            self._finish_later(request, user_input.satellite_id)
            message = self._option(HANDOFF_MESSAGE) or DEFAULTS[HANDOFF_MESSAGE]
            return _say(user_input, chat_log, message)

        try:
            answer = request.result() or SAY_EMPTY
        except HermesError as err:
            answer = self._explain(err)
        return _say(user_input, chat_log, answer)

    def _restart(self) -> None:
        self._conversation = _new_name()
        self._running = None

    def _instructions(self, user_input: conversation.ConversationInput) -> str:
        now = dt_util.now()
        parts = [
            self._option(PROMPT) or DEFAULTS[PROMPT],
            f"Nous sommes {WEEKDAYS[now.weekday()]} {now:%d.%m.%Y}, "
            f"il est {now:%H:%M} ({now:%Z}).",
            user_input.extra_system_prompt,
        ]
        return "\n\n".join(p for p in parts if p)

    def _explain(self, err: HermesError) -> str:
        _LOGGER.warning("Hermes request failed: %r", err)
        if isinstance(err, HermesAuthError):
            return SAY_AUTH
        if isinstance(err, HermesUnavailable):
            return SAY_UNREACHABLE
        return SAY_FAILED

    def _finish_later(self, request: asyncio.Task[str], satellite: str | None) -> None:
        self._running = request
        self.hass.async_create_background_task(
            self._announce(request, satellite), name="hermes late answer"
        )

    async def _announce(
        self, request: asyncio.Task[str], satellite: str | None
    ) -> None:
        """Speak a late answer, unless it was cancelled meanwhile."""
        try:
            text = _speakable(await request) or SAY_EMPTY
        except asyncio.CancelledError:
            if request.cancelled():
                _LOGGER.debug("Request cancelled, nothing to announce")
                return
            raise
        except HermesError as err:
            text = self._explain(err)
        finally:
            if self._running is request:
                self._running = None

        state = self.hass.states.get(satellite) if satellite else None
        features = state.attributes.get(ATTR_SUPPORTED_FEATURES, 0) if state else 0
        # A question reopens the mic; the reply continues the same conversation.
        if (
            _is_question(text)
            and features & AssistSatelliteEntityFeature.START_CONVERSATION
        ):
            service, data = "start_conversation", {"start_message": text}
        elif features & AssistSatelliteEntityFeature.ANNOUNCE:
            service, data = "announce", {"message": text}
        else:
            persistent_notification.async_create(self.hass, text, title="Hermes")
            return
        try:
            await self.hass.services.async_call(
                "assist_satellite",
                service,
                {"entity_id": satellite, **data},
                blocking=True,
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Could not speak the late answer: %s", err)
            persistent_notification.async_create(self.hass, text, title="Hermes")


def _say(
    user_input: conversation.ConversationInput,
    chat_log: conversation.ChatLog,
    text: str,
) -> conversation.ConversationResult:
    text = _speakable(text) or SAY_EMPTY
    chat_log.async_add_assistant_content_without_tools(
        conversation.AssistantContent(agent_id=user_input.agent_id, content=text)
    )
    result = conversation.async_get_result_from_chat_log(user_input, chat_log)
    result.continue_conversation = _is_question(text)
    return result


def _new_name() -> str:
    return f"homeassistant-speaker-{ulid_now()}"


def _is_question(text: str) -> bool:
    return text.rstrip().endswith("?")


def _speakable(text: str) -> str:
    """Remove markdown that text-to-speech would read out."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # [label](url)
    text = re.sub(r"[*_`#>]+", "", text)
    text = re.sub(r"^\s*[-+]\s+", "", text, flags=re.MULTILINE)  # bullets
    return re.sub(r"\s*\n\s*", " ", text).strip()


def _plain(text: str) -> str:
    """Lowercase, no accents, no punctuation: "Annule !" -> "annule"."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    letters = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w]+", " ", letters).split())


def _phrases(option: str) -> set[str]:
    return {_plain(p) for p in option.split(",")} - {""}
