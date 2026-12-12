"""The conversation agent: sends what the speaker heard to Hermes.

There is one speaker, so there is one Hermes conversation and at most one
active turn. A new question replaces the active turn: its Hermes run is
stopped and its answer is never spoken. The conversation itself is replaced
only on a reset phrase or after a quiet period.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
import logging
import random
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
from .api import (
    POLL_SECONDS,
    TERMINAL,
    HermesApi,
    HermesAuthError,
    HermesCancelled,
    HermesError,
    HermesUnavailable,
)
from .const import (
    CANCEL_PHRASES,
    DEFAULTS,
    HANDOFF_MESSAGE,
    HANDOFF_SECONDS,
    IDLE_MINUTES,
    MODEL,
    PROMPT,
    RESET_PHRASES,
    SAY_ASK_CANCEL,
    SAY_AUTH,
    SAY_BUSY,
    SAY_CANCEL_UNCONFIRMED,
    SAY_CANCELLED,
    SAY_EMPTY,
    SAY_FAILED,
    SAY_KEEP_GOING,
    SAY_LATE_ANSWER,
    SAY_NOT_UNDERSTOOD,
    SAY_NOTHING_TO_CANCEL,
    SAY_PROGRESS,
    SAY_RESET,
    SAY_TOO_LONG,
    SAY_UNREACHABLE,
    SESSION_KEY,
    TIMEOUT_SECONDS,
)

_LOGGER = logging.getLogger(__name__)

WEEKDAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")

# How long Hermes may take to show a stopped run as ended.
STOP_WAIT_SECONDS = 5
# How often a handed-off answer that is still running says so.
PROGRESS_SECONDS = 15
# How long a "do you want me to cancel?" question waits for yes or no.
ASK_SECONDS = 30
# How long a late answer waits for the speaker to finish talking or listening.
IDLE_WAIT_SECONDS = 30
IDLE_POLL_SECONDS = 0.2
YES_PHRASES = (
    "oui, ouais, ouai, ui, wi, yes, yep, ok, okay, d'accord, vas-y, allez, "
    "allez-y, bien sûr, volontiers, exactement, absolument, carrément, "
    "c'est ça, fais-le, go, je veux bien, oui bien sûr, ok bien sûr, "
    "d'accord vas-y, oui vas-y, ok vas-y, oui oui, bien entendu, évidemment, "
    "tout à fait, mais oui, bah oui, c'est parti, ça marche, parfait, super, "
    "c'est bon, avec plaisir, on y va, oui c'est ça, ok parfait, "
    "d'accord ça marche, oui je veux bien"
)
# Cancel words added to the configured ones, including speech-to-text spellings.
EXTRA_CANCEL_PHRASES = (
    "annulez, annulons, annule tout, annule-le, annule-la, un nul, à nul, "
    "arrêtez, arrête ça, arrête tout, stoppe, stop stop, cancel, "
    "ça suffit, tais-toi, taisez-vous, chut, laisse, oublie, "
    "oublie ça, pas besoin, plus besoin, abandonne, laisse béton"
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HermesEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([HermesSpeakerAgent(entry)])


@dataclass
class Turn:
    """One spoken question and the Hermes run answering it."""

    id: str
    generation: int
    run_id: str | None = None
    stale: bool = False
    task: asyncio.Task[str] | None = None

    def log(self, stage: str, *args) -> None:
        # Never log what was said or answered, only where the turn is.
        _LOGGER.debug(
            "turn %s #%d run %s: " + stage, self.id, self.generation, self.run_id, *args
        )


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
        self._generation = 0
        self._turn: Turn | None = None
        # The turn we asked to cancel, and when we asked.
        # The turn we asked to cancel, when we asked, and the new question.
        self._asked: tuple[Turn, float, str] | None = None

    def _option(self, key: str):
        return self.entry.options.get(key, DEFAULTS[key])

    async def async_will_remove_from_hass(self) -> None:
        self._drop()

    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        text = user_input.text
        if _garbled(text):
            # Never sent to Hermes, so it stays out of the conversation.
            _LOGGER.debug("transcript looks garbled, not sent to Hermes")
            return _say(user_input, chat_log, SAY_NOT_UNDERSTOOD)
        asked, self._asked = self._asked, None
        replacing = False
        if asked is not None and time.monotonic() - asked[1] > ASK_SECONDS:
            # Too late to answer the cancel question. A bare yes or no is not a request.
            cancel = self._cancel_phrases()
            if _is_answer(text, cancel) and not _command(text, cancel):
                asked[0].log("answer came after the cancel question expired")
                return _say(user_input, chat_log, SAY_LATE_ANSWER)
        elif asked is not None:
            old, _, pending = asked
            if _says_yes(text, self._cancel_phrases()):
                # Yes: drop the old answer and ask the waiting question.
                old.log("answered yes, replacing it with the waiting question")
                if self._turn is old:
                    self._drop()
                user_input = replace(user_input, text=pending)
                replacing = True
            elif self._still_asked(old) and _plain(text) not in _phrases(
                self._option(RESET_PHRASES)
            ):
                old.log("answered no to the cancel question")
                return _say(user_input, chat_log, SAY_KEEP_GOING)

        if not replacing:
            if _command(text, self._cancel_phrases()):
                _LOGGER.debug("cancel phrase heard")
                return _say(user_input, chat_log, await self._cancel())
            if _plain(text) in _phrases(self._option(RESET_PHRASES)):
                self._drop()
                self._conversation = _new_name()
                return _say(user_input, chat_log, SAY_RESET)

        if self._turn is not None and not self._turn.task.done():
            if not self._cancel_phrases():
                # Cancel is off, so don't offer to cancel.
                self._turn.log("still running, cancel is off")
                return _say(user_input, chat_log, SAY_BUSY)
            # Keep the running answer unless the user says so.
            self._asked = (self._turn, time.monotonic(), text)
            self._turn.log("still running, asking whether to cancel")
            return _say(user_input, chat_log, SAY_ASK_CANCEL)
        self._drop()
        idle = float(self._option(IDLE_MINUTES)) * 60
        if idle and time.monotonic() - self._last_turn > idle:
            self._conversation = _new_name()
        self._last_turn = time.monotonic()

        self._generation += 1
        turn = self._turn = Turn(ulid_now(), self._generation)
        turn.log("received")
        turn.task = self.hass.async_create_background_task(
            self._run(turn, user_input), name=f"hermes turn {turn.id}"
        )
        handoff = max(1.0, float(self._option(HANDOFF_SECONDS)))
        try:
            # asyncio.wait never cancels the turn, even if Assist cancels us.
            await asyncio.wait({turn.task}, timeout=handoff)
        except asyncio.CancelledError:
            self._finish_later(turn, user_input.satellite_id)
            raise
        if not turn.task.done():
            turn.log("handing off after %s s", handoff)
            self._finish_later(turn, user_input.satellite_id)
            message = self._option(HANDOFF_MESSAGE) or DEFAULTS[HANDOFF_MESSAGE]
            return _say(user_input, chat_log, message)

        self._release(turn)
        if turn.stale:
            return _say(user_input, chat_log, SAY_CANCELLED)
        try:
            answer = turn.task.result() or SAY_EMPTY
        except (HermesError, TimeoutError) as err:
            answer = self._explain(err)
        return _say(user_input, chat_log, answer)

    async def _run(self, turn: Turn, user_input: conversation.ConversationInput) -> str:
        api = self.entry.runtime_data
        turn.run_id = await api.start(
            user_input.text,
            session_id=self._conversation,
            instructions=self._instructions(user_input),
            turn_id=turn.id,
            model=self._option(MODEL),
            session_key=self._option(SESSION_KEY),
        )
        turn.log("run accepted")
        if turn.stale:
            # Dropped while the run was being submitted.
            await self._stop(turn)
            raise HermesCancelled("dropped before the run started")
        try:
            async with asyncio.timeout(float(self._option(TIMEOUT_SECONDS))):
                return await api.result(turn.run_id)
        except TimeoutError:
            turn.log("timed out")
            await self._stop(turn)
            raise

    def _cancel_phrases(self) -> str:
        # Empty turns cancel off. Otherwise the speech-to-text variants always apply.
        option = self._option(CANCEL_PHRASES)
        return f"{option}, {EXTRA_CANCEL_PHRASES}" if option else ""

    def _still_asked(self, turn: Turn) -> bool:
        return self._turn is turn and not turn.task.done()

    def _detach(self) -> Turn | None:
        """Forget the active turn, if any; its answer will not be spoken."""
        turn, self._turn = self._turn, None
        if turn is not None:
            # Stale first, so an answer arriving during the stop is never spoken.
            turn.stale = True
            turn.log("dropped")
        return turn

    def _drop(self) -> None:
        turn = self._detach()
        if turn is not None and turn.run_id is not None:
            # Otherwise _run stops it as soon as Hermes returns the run ID.
            self.hass.async_create_background_task(
                self._stop(turn), name=f"hermes stop {turn.id}"
            )

    async def _cancel(self) -> str:
        """Stop the active turn and return what to say about it."""
        turn = self._detach()
        if turn is None:
            return SAY_NOTHING_TO_CANCEL
        if turn.run_id is None:
            # _run stops the run as soon as Hermes accepts it.
            return SAY_CANCELLED
        return SAY_CANCELLED if await self._stop(turn) else SAY_CANCEL_UNCONFIRMED

    async def _stop(self, turn: Turn) -> bool:
        """Ask Hermes to stop the run. True once Hermes reports it has ended."""
        api = self.entry.runtime_data
        confirmed = False
        for attempt in (1, 2):
            try:
                status = await api.stop(turn.run_id)
            except HermesError as err:
                turn.log("stop attempt %d failed: %r", attempt, err)
                continue
            turn.log("stop requested, server status %s", status)
            confirmed = await _wait_for_end(api, turn.run_id)
            if confirmed:
                break
        if not confirmed:
            turn.log("stop not confirmed")
        if turn.task is not None and turn.task is not asyncio.current_task():
            turn.task.cancel()
        return confirmed

    def _release(self, turn: Turn) -> None:
        if self._turn is turn:
            self._turn = None

    def _instructions(self, user_input: conversation.ConversationInput) -> str:
        now = dt_util.now()
        parts = [
            self._option(PROMPT) or DEFAULTS[PROMPT],
            f"Nous sommes {WEEKDAYS[now.weekday()]} {now:%d.%m.%Y}, "
            f"il est {now:%H:%M} ({now:%Z}).",
            user_input.extra_system_prompt,
        ]
        return "\n\n".join(p for p in parts if p)

    def _explain(self, err: Exception) -> str:
        if isinstance(err, HermesCancelled):
            return SAY_CANCELLED
        _LOGGER.warning("Hermes request failed: %r", err)
        if isinstance(err, HermesAuthError):
            return SAY_AUTH
        if isinstance(err, TimeoutError):
            return SAY_TOO_LONG
        if isinstance(err, HermesUnavailable):
            return SAY_UNREACHABLE
        return SAY_FAILED

    def _finish_later(self, turn: Turn, satellite: str | None) -> None:
        self.hass.async_create_background_task(
            self._announce(turn, satellite), name=f"hermes late answer {turn.id}"
        )

    async def _report_progress(self, turn: Turn, satellite: str | None) -> None:
        """Say a short "still working" line every PROGRESS_SECONDS until done."""
        last = None
        while True:
            done, _ = await asyncio.wait({turn.task}, timeout=PROGRESS_SECONDS)
            if done or turn.stale or self._turn is not turn:
                return
            if self._asked is not None or not satellite:
                continue  # the mic waits for yes or no; don't talk over it
            state = self.hass.states.get(satellite)
            features = state.attributes.get(ATTR_SUPPORTED_FEATURES, 0) if state else 0
            if not features & AssistSatelliteEntityFeature.ANNOUNCE:
                return
            if state.state != "idle":
                # An announce would cut off the user while they speak.
                turn.log("satellite %s, skipping progress", state.state)
                continue
            last = random.choice([s for s in SAY_PROGRESS if s != last])
            turn.log("still running, saying so")
            try:
                await self.hass.services.async_call(
                    "assist_satellite",
                    "announce",
                    {"entity_id": satellite, "message": last},
                    blocking=True,
                )
            except HomeAssistantError as err:
                turn.log("progress announce failed: %r", err)

    async def _announce(self, turn: Turn, satellite: str | None) -> None:
        """Speak a late answer, unless the turn was dropped meanwhile."""
        await self._report_progress(turn, satellite)
        try:
            text = _speakable(await turn.task) or SAY_EMPTY
        except asyncio.CancelledError:
            if not turn.task.cancelled():
                raise
            text = ""
        except (HermesError, TimeoutError) as err:
            text = "" if turn.stale else self._explain(err)
        # Checked after every await: the turn may have been replaced meanwhile.
        if turn.stale or self._turn is not turn or not text:
            turn.log("late answer suppressed")
            return
        if satellite:
            # Opening the mic while the hand-off message still plays made the
            # speaker hear its own answer as the next question.
            await self._wait_idle(turn, satellite)
            if turn.stale or self._turn is not turn:
                turn.log("late answer suppressed")
                return
        self._release(turn)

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
            turn.log("no speaker for %s, using a notification", satellite)
            persistent_notification.async_create(self.hass, text, title="Hermes")
            return
        turn.log("calling assist_satellite.%s on %s", service, satellite)
        try:
            await self.hass.services.async_call(
                "assist_satellite",
                service,
                {"entity_id": satellite, **data},
                blocking=True,
            )
        except HomeAssistantError as err:
            _LOGGER.warning(
                "Could not speak the late answer of turn %s (run %s): "
                "assist_satellite.%s on %s (state %s, features %s, %d chars) "
                "raised %r",
                turn.id,
                turn.run_id,
                service,
                satellite,
                state.state if state else None,
                features,
                len(text),
                err,
            )
            persistent_notification.async_create(self.hass, text, title="Hermes")
        else:
            turn.log("late answer delivered")

    async def _wait_idle(self, turn: Turn, satellite: str) -> None:
        """Wait, bounded, until the speaker neither talks nor listens."""
        try:
            async with asyncio.timeout(IDLE_WAIT_SECONDS):
                while (state := self.hass.states.get(satellite)) is not None and (
                    state.state not in ("idle", "unavailable", "unknown")
                ):
                    await asyncio.sleep(IDLE_POLL_SECONDS)
        except TimeoutError:
            turn.log(
                "satellite still busy after %s s, speaking anyway", IDLE_WAIT_SECONDS
            )


async def _wait_for_end(api: HermesApi, run_id: str) -> bool:
    try:
        async with asyncio.timeout(STOP_WAIT_SECONDS):
            while await api.status(run_id) not in TERMINAL:
                await asyncio.sleep(POLL_SECONDS)
    except (TimeoutError, HermesError):
        return False
    return True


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
    """Remove markdown syntax that text-to-speech would read out.

    Only markup is removed: "snake_case", "C#" and "3 > 2" are kept.
    """
    text = re.sub(r"^\s*(```|~~~)[^\n]*$", "", text, flags=re.MULTILINE)  # fences
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # [label](url)
    text = re.sub(r"`([^`]*)`", r"\1", text)  # `code`
    text = re.sub(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", r"\2", text)  # **bold**
    text = re.sub(r"(?<!\w)\*(?=\S)(.+?)(?<=\S)\*(?!\w)", r"\1", text)  # *it*
    text = re.sub(r"^\s*#{1,6}\s+", "", text, flags=re.MULTILINE)  # headings
    text = re.sub(r"^\s*>\s?", "", text, flags=re.MULTILINE)  # quotes
    text = re.sub(r"^\s*[-+*]\s+", "", text, flags=re.MULTILINE)  # bullets
    return re.sub(r"\s*\n\s*", " ", text).strip()


def _plain(text: str) -> str:
    """How a phrase sounds, roughly, so speech-to-text spellings match.

    "Annule !", "a nul" and "A nulle" -> "anul".
    """
    return "".join(_words(text))


def _words(text: str) -> list[str]:
    """Each word as it sounds: see _plain."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    spaced = "".join(
        c if c.isalnum() else " " for c in decomposed if not unicodedata.combining(c)
    )
    words = (re.sub(r"(.)\1+", r"\1", w).rstrip("es") for w in spaced.split())
    return [w for w in words if w]


# Words that may surround a command: "annule ça, s'il te plaît".
FILLERS = frozenset(
    _words(
        "ça s'il te plaît vous merci stp la le de tout suite maintenant vraiment "
        "bien cela ce oui ma ta mon ton cette demande question recherche "
        "précédente requête hermes ok okay nabu hé hey euh bon alors en fait "
        "non svp plait sil vou"
    )
)
# These keep the running answer; "non" alone also does, as it is no yes.
NO_WORDS = frozenset(
    _words("pas nan no continue continuez attends attendez garde garde-le finis")
)


def _is_answer(text: str, cancel_option: str) -> bool:
    """True for a bare yes or no, which answers a question rather than asks one."""
    return _says_yes(text, cancel_option) or _says_no(text)


def _says_no(text: str) -> bool:
    """True when the words are only no words and fillers, like "non merci"."""
    words = _words(text)
    no = NO_WORDS | {"non"}
    return any(w in no for w in words) and all(w in no or w in FILLERS for w in words)


def _says_yes(text: str, cancel_option: str) -> bool:
    """Answer to "tu veux que j'annule ?": a whole yes sentence, and no "pas".

    A yes sentence is made of yes or cancel phrases, with fillers allowed between.
    "ok et la météo" is not one: "et" is neither a phrase nor a filler.
    """
    words = tuple(_words(text))
    if set(words) & NO_WORDS:
        return False
    phrases = _phrase_words(f"{YES_PHRASES},{cancel_option}")
    return _made_of_phrases(words, phrases)


def _made_of_phrases(
    words: tuple[str, ...], phrases: tuple[tuple[str, ...], ...]
) -> bool:
    """True when the words are phrases, fillers allowed between, and at least one phrase."""
    seen: set[tuple[int, bool]] = set()

    def walk(i: int, used: bool) -> bool:
        if i == len(words):
            return used
        if (i, used) in seen:
            return False
        seen.add((i, used))
        for phrase in phrases:
            if words[i : i + len(phrase)] == phrase and walk(i + len(phrase), True):
                return True
        return words[i] in FILLERS and walk(i + 1, used)

    return walk(0, False)


def _phrase_words(option: str) -> tuple[tuple[str, ...], ...]:
    phrases = (tuple(_words(s)) for s in option.split(","))
    return tuple(p for p in phrases if p)


def _command(text: str, option: str) -> bool:
    """True when a phrase from the option is the whole request, give or take fillers."""
    words = _words(text)
    for phrase in _phrases(option):
        for cut in range(1, len(words) + 1):
            if "".join(words[:cut]) == phrase and all(
                w in FILLERS for w in words[cut:]
            ):
                return True
            if "".join(words[-cut:]) == phrase and all(
                w in FILLERS for w in words[:-cut]
            ):
                return True
    return False


# Frequent French words: a real request has more of them than English ones.
FRENCH_WORDS = frozenset(
    _words(
        "je tu il elle on nous vous ils elles me te se moi toi le la les un une "
        "des du de au aux et ou mais donc car ni que qui quoi quel quelle où "
        "est es suis sont ai as a avons avez ont fait fais faire peux peut "
        "veux veut va vais dis dit être avoir ce ça cette ces mon ma mes ton "
        "ta tes son sa ses notre votre leur dans sur sous avec pour par pas "
        "plus ne non oui merci bonjour salut comment combien pourquoi quand "
        "y en très bien aussi alors encore joue mets lance allume éteins "
        "ouvre ferme rappelle"
    )
)
# Frequent English words, which a French transcript should not be made of.
ENGLISH_WORDS = frozenset(
    _words(
        "the and or so get got what whatever this that with for of to you your "
        "it is are was were be have has will would can just like know "
        "thank thanks money selling buy my we they he she but not"
    )
)
# Whisper's well-known inventions on noise or silence.
HALLUCINATIONS = tuple(
    _plain(s)
    for s in (
        "merci d'avoir regardé",
        "sous-titres réalisés",
        "sous-titrage",
        "abonnez-vous",
        "thanks for watching",
    )
)


def _garbled(text: str) -> bool:
    """True when speech-to-text heard noise, not a French request.

    "...  ...", "Merci d'avoir regardé cette vidéo !" and
    "ou space, ou whatever, and get money" are garbled; "météo ?" is not.
    English names stay allowed: "joue Thank You for the Music" is French enough.
    """
    words = _words(text)
    if not words:
        return True
    plain = "".join(words)
    if any(h in plain for h in HALLUCINATIONS):
        return True
    french = sum(w in FRENCH_WORDS for w in words)
    english = sum(w in ENGLISH_WORDS for w in words)
    return english > 2 * french + 2


def _phrases(option: str) -> set[str]:
    return {_plain(p) for p in option.split(",")} - {""}
