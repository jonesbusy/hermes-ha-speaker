"""Voice turns: answers, hand-off, cancel, start over, errors."""

import asyncio
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from homeassistant.components import conversation
from homeassistant.components.assist_satellite import AssistSatelliteEntityFeature
from homeassistant.core import Context, HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.hermes_speaker import conversation as agent
from custom_components.hermes_speaker.const import (
    DEFAULTS,
    HANDOFF_MESSAGE,
    MODEL,
    SAY_AUTH,
    SAY_CANCELLED,
    SAY_EMPTY,
    SAY_FAILED,
    SAY_NOTHING_TO_CANCEL,
    SAY_RESET,
    SAY_UNREACHABLE,
)

from .conftest import AGENT, RESPONSES, SlowHermes, answer, sent

SPEAKER = "assist_satellite.voice_pe"


async def talk(
    hass: HomeAssistant, text: str, **kwargs
) -> conversation.ConversationResult:
    return await conversation.async_converse(
        hass, text, None, Context(), language="fr", agent_id=AGENT, **kwargs
    )


def spoken(result: conversation.ConversationResult) -> str:
    return result.response.speech["plain"]["speech"]


@pytest.fixture
def speaker(hass: HomeAssistant):
    """A satellite that can announce and open the mic; returns the service calls."""
    hass.states.async_set(
        SPEAKER,
        "idle",
        {
            "supported_features": AssistSatelliteEntityFeature.ANNOUNCE
            | AssistSatelliteEntityFeature.START_CONVERSATION
        },
    )
    return {
        name: async_mock_service(hass, "assist_satellite", name)
        for name in ("announce", "start_conversation")
    }


async def test_answer_is_spoken_without_markdown(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(
        RESPONSES, json=answer("**C'est fait.** La [lampe](http://x) est `éteinte`.")
    )
    result = await talk(hass, "éteins la lampe")

    assert spoken(result) == "C'est fait. La lampe est éteinte."
    assert result.continue_conversation is False
    body = sent(aioclient_mock)[0]
    assert body["input"] == "éteins la lampe"
    assert body["store"] is True
    assert "model" not in body
    assert body["instructions"].startswith(DEFAULTS["prompt"])
    headers = aioclient_mock.mock_calls[-1][3]
    assert headers["X-Hermes-Session-Key"] == "homeassistant:speaker"


async def test_question_keeps_mic_open_and_conversation(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(RESPONSES, json=answer("Quelle pièce ?"))
    assert (await talk(hass, "allume la lumière")).continue_conversation is True
    await talk(hass, "le salon")
    first, second = sent(aioclient_mock)
    assert first["conversation"] == second["conversation"]


async def test_model_option(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config_entries.async_update_entry(entry, options={MODEL: "fast"})
    aioclient_mock.post(RESPONSES, json=answer("Oui."))
    await talk(hass, "salut")
    assert sent(aioclient_mock)[0]["model"] == "fast"


async def test_instructions_give_local_time(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(RESPONSES, json=answer("Il est 16 h 05."))
    now = datetime(2026, 12, 4, 16, 5, tzinfo=ZoneInfo("Europe/Zurich"))
    with patch.object(agent.dt_util, "now", return_value=now):
        await talk(hass, "Quelle heure est-il ?")
    assert (
        "Nous sommes vendredi 04.12.2026, il est 16:05 (CET)."
        in (sent(aioclient_mock)[0]["instructions"])
    )


@pytest.mark.parametrize(
    ("reply", "said"),
    [
        ({"exc": TimeoutError()}, SAY_UNREACHABLE),
        ({"status": 401}, SAY_AUTH),
        ({"status": 500, "json": {"error": "boom"}}, SAY_FAILED),
        ({"status": 502, "text": "<html>"}, SAY_FAILED),
        ({"json": {"output": []}}, SAY_EMPTY),
    ],
)
async def test_failures_are_spoken_in_french(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    reply,
    said,
) -> None:
    aioclient_mock.post(RESPONSES, **reply)
    assert spoken(await talk(hass, "bonjour")) == said


async def test_slow_answer_is_handed_off_then_announced(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    slow = SlowHermes("Vous avez **trois** mails.")
    aioclient_mock.post(RESPONSES, side_effect=slow)
    result = await talk(hass, "résume mes mails", satellite_id=SPEAKER)
    assert spoken(result) == DEFAULTS[HANDOFF_MESSAGE]

    slow.release.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker["announce"][0].data["message"] == "Vous avez trois mails."


async def test_late_question_opens_the_mic(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    slow = SlowHermes("Je vous les lis ?")
    aioclient_mock.post(RESPONSES, side_effect=slow)
    await talk(hass, "mes mails", satellite_id=SPEAKER)
    slow.release.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker["start_conversation"][0].data["start_message"] == "Je vous les lis ?"


async def test_late_answer_without_speaker_is_a_notification(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker
) -> None:
    slow = SlowHermes()
    aioclient_mock.post(RESPONSES, side_effect=slow)
    await talk(hass, "mes mails")
    with patch.object(agent.persistent_notification, "async_create") as notify:
        slow.release.set()
        await hass.async_block_till_done(wait_background_tasks=True)
    assert notify.call_args.args[1] == "Trois nouveaux mails."


async def test_new_question_while_busy_uses_fresh_conversation(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    slow = SlowHermes()
    aioclient_mock.post(RESPONSES, side_effect=slow)
    await talk(hass, "mes mails", satellite_id=SPEAKER)
    await talk(hass, "et la météo ?", satellite_id=SPEAKER)
    slow.release.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    first, second = sent(aioclient_mock)
    assert first["conversation"] != second["conversation"]


async def test_handoff_zero_waits(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config_entries.async_update_entry(entry, options={"handoff_seconds": 0})
    slow = SlowHermes("Enfin.")
    aioclient_mock.post(RESPONSES, side_effect=slow)
    turn = hass.async_create_task(talk(hass, "mes mails"))
    await asyncio.sleep(0.1)
    assert not turn.done()
    slow.release.set()
    assert spoken(await turn) == "Enfin."


async def test_cancel_stops_the_running_request(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    slow = SlowHermes()
    aioclient_mock.post(RESPONSES, side_effect=slow)
    await talk(hass, "résume mes mails", satellite_id=SPEAKER)

    assert spoken(await talk(hass, "Annule !", satellite_id=SPEAKER)) == SAY_CANCELLED
    slow.release.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker["announce"] == []
    assert spoken(await talk(hass, "annule")) == SAY_NOTHING_TO_CANCEL
    assert len(sent(aioclient_mock)) == 1


async def test_cancel_word_inside_a_sentence_goes_to_hermes(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(RESPONSES, json=answer("C'est annulé."))
    await talk(hass, "annule mon rendez-vous de demain")
    assert len(sent(aioclient_mock)) == 1


@pytest.mark.parametrize(
    "text",
    ["Recommencer.", "nouvelle conversation", "Repartons a zero !", "On recommence"],
)
async def test_start_over(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    text,
) -> None:
    aioclient_mock.post(RESPONSES, json=answer("D'accord."))
    await talk(hass, "retiens le chiffre 7")
    assert spoken(await talk(hass, text)) == SAY_RESET
    await talk(hass, "quel chiffre ?")
    first, second = sent(aioclient_mock)
    assert first["conversation"] != second["conversation"]


async def test_idle_starts_fresh_conversation(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(RESPONSES, json=answer("Oui."))
    clock = [1000.0]
    with patch.object(agent.time, "monotonic", side_effect=lambda: clock[0]):
        for minutes in (0, 19, 21):
            clock[0] += minutes * 60
            await talk(hass, "salut")
    names = [body["conversation"] for body in sent(aioclient_mock)]
    assert names[0] == names[1] != names[2]
