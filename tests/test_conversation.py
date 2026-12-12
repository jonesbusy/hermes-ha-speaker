"""Voice turns: answers, hand-off, cancel, replacement, start over, errors."""

import asyncio
from datetime import datetime
import logging
from unittest.mock import patch
from zoneinfo import ZoneInfo

from homeassistant.components import conversation
from homeassistant.components.assist_satellite import AssistSatelliteEntityFeature
from homeassistant.core import Context, HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.hermes_speaker import conversation as agent
from custom_components.hermes_speaker.const import (
    CANCEL_PHRASES,
    DEFAULTS,
    HANDOFF_MESSAGE,
    MODEL,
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
)

from .conftest import AGENT, RUNS, FakeHermes, sent, started

SPEAKER = "assist_satellite.voice_pe"


async def talk(
    hass: HomeAssistant, text: str, **kwargs
) -> conversation.ConversationResult:
    return await conversation.async_converse(
        hass, text, None, Context(), language="fr", agent_id=AGENT, **kwargs
    )


def spoken(result: conversation.ConversationResult) -> str:
    return result.response.speech["plain"]["speech"]


async def settle(hass: HomeAssistant) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)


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
    FakeHermes(aioclient_mock, "**C'est fait.** La [lampe](http://x) est `éteinte`.")
    result = await talk(hass, "éteins la lampe")

    assert spoken(result) == "C'est fait. La lampe est éteinte."
    assert result.continue_conversation is False
    ((body, headers),) = started(aioclient_mock)
    assert body["input"] == "éteins la lampe"
    assert body["session_id"].startswith("homeassistant-speaker-")
    assert "model" not in body
    assert body["instructions"].startswith(DEFAULTS["prompt"])
    assert headers["X-Hermes-Session-Key"] == "homeassistant:speaker"
    assert headers["Idempotency-Key"]


@pytest.mark.parametrize(
    ("markdown", "spoken_text"),
    [
        ("**gras** et *penché*", "gras et penché"),
        ("## Titre\n- un\n- deux", "Titre un deux"),
        ("snake_case_var vaut 3 > 2, voir C#", "snake_case_var vaut 3 > 2, voir C#"),
        ("2 * 3 * 4", "2 * 3 * 4"),
        ("Voici :\n```python\nx = 1\n```\nFini.", "Voici : x = 1 Fini."),
    ],
)
def test_speakable_removes_markup_only(markdown, spoken_text) -> None:
    assert agent._speakable(markdown) == spoken_text


@pytest.mark.parametrize(
    "text",
    [
        " ou space, ou whatever,  and get money,  or selling,  or so...",
        " ...  ...  ...  ...  ...  ...  ...",
        "",
        "Merci d'avoir regardé cette vidéo !",
        "Sous-titres réalisés par la communauté d'Amara.org",
    ],
)
async def test_garbled_transcript_is_not_sent(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    text: str,
) -> None:
    FakeHermes(aioclient_mock)
    result = await talk(hass, text)
    assert spoken(result) == SAY_NOT_UNDERSTOOD
    assert result.continue_conversation is False
    assert started(aioclient_mock) == []


@pytest.mark.parametrize(
    "text",
    [
        "météo ?",
        "Merci de répéter les deux derniers messages.",
        "Tu peux répéter encore une fois s'il te plaît pour moi.",
        "C'est parti, c'est parti.",
        "ok",
        "joue Thank You for the Music",
        "c'est quoi le meilleur film de Spielberg",
    ],
)
def test_french_requests_are_not_garbled(text: str) -> None:
    assert not agent._garbled(text)


async def test_question_keeps_mic_open_and_conversation(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    FakeHermes(aioclient_mock, "Quelle pièce ?")
    assert (await talk(hass, "allume la lumière")).continue_conversation is True
    await talk(hass, "le salon")
    (first, h1), (second, h2) = started(aioclient_mock)
    assert first["session_id"] == second["session_id"]
    assert h1["Idempotency-Key"] != h2["Idempotency-Key"]


async def test_model_option(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config_entries.async_update_entry(entry, options={MODEL: "fast"})
    FakeHermes(aioclient_mock, "Oui.")
    await talk(hass, "salut")
    assert sent(aioclient_mock)[0]["model"] == "fast"


async def test_instructions_give_local_time(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    FakeHermes(aioclient_mock, "Il est 16 h 05.")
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
        ({"status": 202, "json": {"status": "started"}}, SAY_FAILED),
    ],
)
async def test_start_failures_are_spoken_in_french(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    reply,
    said,
) -> None:
    aioclient_mock.post(RUNS, **reply)
    assert spoken(await talk(hass, "bonjour")) == said


@pytest.mark.parametrize(
    ("final", "said"),
    [
        ({"status": "failed", "error": "boom"}, SAY_FAILED),
        ({"status": "completed", "output": ""}, SAY_EMPTY),
        ({"status": "completed", "output": None}, SAY_EMPTY),
        ({"status": "interrupted"}, SAY_CANCELLED),
    ],
)
async def test_run_outcomes_are_spoken_in_french(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    final,
    said,
) -> None:
    FakeHermes(aioclient_mock, final=final)
    assert spoken(await talk(hass, "bonjour")) == said


async def test_timeout_stops_the_run(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config_entries.async_update_entry(
        entry, options={"handoff_seconds": 0, "timeout_seconds": 0.05}
    )
    hermes = FakeHermes(aioclient_mock, slow=True)
    assert spoken(await talk(hass, "mes mails")) == SAY_TOO_LONG
    assert hermes.stopped == ["run_1"]


async def test_slow_answer_is_handed_off_then_announced(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    hermes = FakeHermes(aioclient_mock, "Vous avez **trois** mails.", slow=True)
    result = await talk(hass, "résume mes mails", satellite_id=SPEAKER)
    assert spoken(result) == DEFAULTS[HANDOFF_MESSAGE]

    hermes.release.set()
    await settle(hass)
    assert speaker["announce"][0].data["message"] == "Vous avez trois mails."


async def test_long_answer_says_it_is_still_working(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    hermes = FakeHermes(aioclient_mock, "Demain, dentiste.", slow=True)
    with patch.object(agent, "PROGRESS_SECONDS", 0.05):
        await talk(hass, "mon agenda", satellite_id=SPEAKER)
        await asyncio.sleep(0.3)
        hermes.release.set()
        await settle(hass)

    *progress, answer = [c.data["message"] for c in speaker["announce"]]
    assert len(progress) >= 2
    assert set(progress) <= set(SAY_PROGRESS)
    assert all(a != b for a, b in zip(progress, progress[1:], strict=False))
    assert answer == "Demain, dentiste."


async def test_no_progress_while_the_user_speaks(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    hermes = FakeHermes(aioclient_mock, "Fini.", slow=True)
    state = hass.states.get(SPEAKER)
    hass.states.async_set(SPEAKER, "listening", state.attributes)
    with (
        patch.object(agent, "PROGRESS_SECONDS", 0.05),
        patch.object(agent, "IDLE_WAIT_SECONDS", 0.1),
    ):
        await talk(hass, "mon agenda", satellite_id=SPEAKER)
        await asyncio.sleep(0.3)
        hermes.release.set()
        await settle(hass)
    # The answer itself is still announced, once the wait for idle gives up.
    assert [c.data["message"] for c in speaker["announce"]] == ["Fini."]


async def test_cancelled_answer_stops_progress(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    hermes = FakeHermes(aioclient_mock, slow=True)
    with patch.object(agent, "PROGRESS_SECONDS", 0.05):
        await talk(hass, "mon agenda", satellite_id=SPEAKER)
        await talk(hass, "annule", satellite_id=SPEAKER)
        await asyncio.sleep(0.2)
        hermes.release.set()
        await settle(hass)
    assert speaker["announce"] == []


async def test_late_question_opens_the_mic(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    hermes = FakeHermes(aioclient_mock, "Je vous les lis ?", slow=True)
    await talk(hass, "mes mails", satellite_id=SPEAKER)
    hermes.release.set()
    await settle(hass)
    assert speaker["start_conversation"][0].data["start_message"] == "Je vous les lis ?"
    assert speaker["announce"] == []


async def test_late_question_waits_for_the_speaker_to_stop_talking(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    # The hand-off message is still playing: opening the mic now records the answer.
    attributes = hass.states.get(SPEAKER).attributes
    hass.states.async_set(SPEAKER, "responding", attributes)
    hermes = FakeHermes(aioclient_mock, "Je vous les lis ?", slow=True)
    with patch.object(agent, "IDLE_POLL_SECONDS", 0.01):
        await talk(hass, "mes mails", satellite_id=SPEAKER)
        hermes.release.set()
        await asyncio.sleep(0.1)
        assert speaker["start_conversation"] == []

        hass.states.async_set(SPEAKER, "idle", attributes)
        await settle(hass)
    assert speaker["start_conversation"][0].data["start_message"] == "Je vous les lis ?"


async def test_late_answer_without_speaker_is_a_notification(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker
) -> None:
    hermes = FakeHermes(aioclient_mock, slow=True)
    await talk(hass, "mes mails")
    with patch.object(agent.persistent_notification, "async_create") as notify:
        hermes.release.set()
        await settle(hass)
    assert notify.call_args.args[1] == "Trois nouveaux mails."


async def test_failed_late_delivery_is_logged_without_the_answer(
    hass: HomeAssistant,
    quick_handoff,
    aioclient_mock: AiohttpClientMocker,
    speaker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def broken(call: ServiceCall) -> None:
        raise HomeAssistantError("satellite busy")

    hass.services.async_register("assist_satellite", "announce", broken)
    hermes = FakeHermes(aioclient_mock, "Secret de famille.", slow=True)
    await talk(hass, "mes mails", satellite_id=SPEAKER)
    with patch.object(agent.persistent_notification, "async_create") as notify:
        hermes.release.set()
        await settle(hass)

    assert notify.call_args.args[1] == "Secret de famille."
    warning = next(r for r in caplog.records if r.levelno == logging.WARNING)
    message = warning.getMessage()
    assert f"assist_satellite.announce on {SPEAKER}" in message
    assert "run run_1" in message
    assert "satellite busy" in message
    ours = " ".join(r.getMessage() for r in caplog.records if r.name == agent.__name__)
    assert "turn" in ours
    assert "Secret" not in ours
    assert "mes mails" not in ours


async def test_new_question_asks_before_replacing_the_running_one(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    hermes = FakeHermes(aioclient_mock, "Il fait beau.", slow=True)
    await talk(hass, "mes mails", satellite_id=SPEAKER)

    asked = await talk(hass, "et la météo ?", satellite_id=SPEAKER)
    assert spoken(asked) == SAY_ASK_CANCEL
    assert asked.continue_conversation is True
    assert hermes.stopped == []

    # Yes: the old answer is dropped and the waiting question is asked.
    said = await talk(hass, "oui", satellite_id=SPEAKER)
    assert spoken(said) == DEFAULTS[HANDOFF_MESSAGE]
    hermes.release.set()
    await settle(hass)
    assert hermes.stopped == ["run_1"]
    assert [c.data["message"] for c in speaker["announce"]] == ["Il fait beau."]
    first, second = sent(aioclient_mock)
    assert second["input"] == "et la météo ?"
    # The conversation goes on, only the old run is dropped.
    assert first["session_id"] == second["session_id"]


@pytest.mark.parametrize(
    "text",
    [
        "Ok bien sûr",
        "D'accord vas-y",
        "Oui, bien sûr.",
        "Ça marche",
        "Parfait, annule",
        "Tout à fait",
        "Bah oui",
        "Oui je veux bien",
        "Ok, d'accord, vas-y",
    ],
)
def test_says_yes_to_yes_sentences(text) -> None:
    assert agent._says_yes(text, DEFAULTS[CANCEL_PHRASES])


@pytest.mark.parametrize(
    "text",
    [
        "ok et la météo à Paris",
        "allez me chercher la météo",
        "il fait bien froid dehors",
        "Non merci",
        "Oui mais pas maintenant",
    ],
)
def test_says_no_to_sentences_that_are_not_yes(text) -> None:
    assert not agent._says_yes(text, DEFAULTS[CANCEL_PHRASES])


@pytest.mark.parametrize(
    "yes",
    [
        "Oui, merci.",
        "D'accord",
        "vas-y",
        "Oui, annule.",
        "Oui oui",
        "ok annule-la",
        "Yes",
        "Ouais ouais",
        "Bien sûr.",
        "Vas-y, annule.",
        "Non, annule.",
        "Oui, laisse tomber.",
        "Exactement",
    ],
)
async def test_yes_cancels_the_asked_answer(
    hass: HomeAssistant,
    quick_handoff,
    aioclient_mock: AiohttpClientMocker,
    speaker,
    yes,
) -> None:
    hermes = FakeHermes(aioclient_mock, slow=True)
    await talk(hass, "mes mails", satellite_id=SPEAKER)
    await talk(hass, "et la météo ?", satellite_id=SPEAKER)
    await talk(hass, yes, satellite_id=SPEAKER)
    hermes.release.set()
    await settle(hass)
    assert hermes.stopped == ["run_1"]
    assert sent(aioclient_mock)[1]["input"] == "et la météo ?"


@pytest.mark.parametrize(
    "no", ["Non.", "Nan, continue.", "Non merci", "Attends", "N'annule pas", "Garde-le"]
)
async def test_no_answers_keep_the_running_answer(
    hass: HomeAssistant,
    quick_handoff,
    aioclient_mock: AiohttpClientMocker,
    speaker,
    no,
) -> None:
    hermes = FakeHermes(aioclient_mock, slow=True)
    await talk(hass, "mes mails", satellite_id=SPEAKER)
    await talk(hass, "et la météo ?", satellite_id=SPEAKER)
    assert spoken(await talk(hass, no, satellite_id=SPEAKER)) == SAY_KEEP_GOING
    hermes.release.set()
    await settle(hass)
    assert hermes.stopped == []


async def test_no_keeps_the_running_answer(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    hermes = FakeHermes(aioclient_mock, "Trois nouveaux mails.", slow=True)
    await talk(hass, "mes mails", satellite_id=SPEAKER)
    await talk(hass, "et la météo ?", satellite_id=SPEAKER)

    kept = await talk(hass, "Non, n'annule pas", satellite_id=SPEAKER)
    assert spoken(kept) == SAY_KEEP_GOING
    assert kept.continue_conversation is False
    hermes.release.set()
    await settle(hass)
    assert hermes.stopped == []
    assert speaker["announce"][0].data["message"] == "Trois nouveaux mails."
    assert len(sent(aioclient_mock)) == 1


async def test_unanswered_question_expires(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    hermes = FakeHermes(aioclient_mock, slow=True)
    await talk(hass, "mes mails", satellite_id=SPEAKER)
    with patch.object(agent, "ASK_SECONDS", 0):
        await talk(hass, "et la météo ?", satellite_id=SPEAKER)
        # Too late to answer yes: the answer is not sent to Hermes as a request.
        late = await talk(hass, "oui", satellite_id=SPEAKER)
    assert spoken(late) == SAY_LATE_ANSWER
    assert hermes.stopped == []
    assert len(sent(aioclient_mock)) == 1
    hermes.release.set()
    await settle(hass)


async def test_start_over_while_asked_starts_over(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    hermes = FakeHermes(aioclient_mock, slow=True)
    await talk(hass, "mes mails", satellite_id=SPEAKER)
    await talk(hass, "et la météo ?", satellite_id=SPEAKER)
    assert spoken(await talk(hass, "on recommence", satellite_id=SPEAKER)) == SAY_RESET
    await settle(hass)
    assert hermes.stopped == ["run_1"]


async def test_stored_handoff_zero_counts_as_one_second(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config_entries.async_update_entry(entry, options={"handoff_seconds": 0})
    hermes = FakeHermes(aioclient_mock, "Enfin.", slow=True)
    said = await asyncio.wait_for(talk(hass, "mes mails"), timeout=5)
    assert spoken(said) == DEFAULTS[HANDOFF_MESSAGE]
    hermes.release.set()
    await settle(hass)


async def test_cancel_stops_the_run_on_hermes(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    hermes = FakeHermes(aioclient_mock, slow=True)
    await talk(hass, "résume mes mails", satellite_id=SPEAKER)

    assert spoken(await talk(hass, "Annule !", satellite_id=SPEAKER)) == SAY_CANCELLED
    await settle(hass)
    assert hermes.stopped == ["run_1"]
    hermes.release.set()
    await settle(hass)
    assert speaker["announce"] == []
    assert spoken(await talk(hass, "annule")) == SAY_NOTHING_TO_CANCEL
    assert len(sent(aioclient_mock)) == 1


async def test_cancel_before_hermes_accepted_the_run(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    hermes = FakeHermes(aioclient_mock, slow=True)
    hermes.accept.clear()
    await talk(hass, "résume mes mails", satellite_id=SPEAKER)
    assert spoken(await talk(hass, "annule", satellite_id=SPEAKER)) == SAY_CANCELLED

    hermes.accept.set()
    await settle(hass)
    assert hermes.stopped == ["run_1"]
    hermes.release.set()
    await settle(hass)
    assert speaker["announce"] == []


async def test_answer_after_a_failed_stop_is_not_spoken(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    hermes = FakeHermes(aioclient_mock, slow=True, stop_status=500)
    await talk(hass, "résume mes mails", satellite_id=SPEAKER)
    said = await talk(hass, "annule", satellite_id=SPEAKER)
    assert spoken(said) == SAY_CANCEL_UNCONFIRMED
    await settle(hass)

    hermes.release.set()  # Hermes finishes anyway.
    await settle(hass)
    assert speaker["announce"] == []
    assert speaker["start_conversation"] == []


async def test_cancel_says_so_when_hermes_keeps_running(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    hermes = FakeHermes(aioclient_mock, slow=True, ignore_stop=True)
    await talk(hass, "résume mes mails", satellite_id=SPEAKER)
    with patch.object(agent, "STOP_WAIT_SECONDS", 0.05):
        said = await talk(hass, "annule", satellite_id=SPEAKER)
    assert spoken(said) == SAY_CANCEL_UNCONFIRMED
    await settle(hass)
    hermes.release.set()
    await settle(hass)
    assert speaker["announce"] == []


@pytest.mark.parametrize(
    "text",
    [
        "A NUL !",
        "a nulle",
        "Annuler.",
        "Stop !",
        "Arrête !",
        "arrete",
        "Laisse-tomber",
        "annule ça s'il te plaît",
        "Stop, merci.",
        "Laisse tomber tout de suite",
        "Annule ma demande.",
        "Annule la recherche précédente",
        "Hermes, stop.",
        "Ok Nabu, annule.",
        "Euh, annule.",
        "Annulez !",
        "Un nul.",
        "Arrête tout.",
        "Ça suffit.",
        "Tais-toi.",
        "Oublie.",
        "Non, annule.",
        "Cancel",
        "Pas besoin, merci.",
    ],
)
async def test_cancel_phrases_as_speech_to_text_writes_them(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, text
) -> None:
    hermes = FakeHermes(aioclient_mock, slow=True)
    await talk(hass, "mes mails")
    assert spoken(await talk(hass, text)) == SAY_CANCELLED
    await settle(hass)
    assert hermes.stopped == ["run_1"]


@pytest.mark.parametrize(
    "text",
    [
        "Anouk",
        "Stoppe le minuteur",
        "T'es non !",
        "stop la musique",
        "annulation",
        "Oublie pas le pain",
        "C'est bon pour demain ?",
    ],
)
async def test_close_words_are_not_cancel(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    text,
) -> None:
    FakeHermes(aioclient_mock, "Oui.")
    await talk(hass, text)
    assert len(sent(aioclient_mock)) == 1


async def test_empty_cancel_phrases_turn_cancel_off(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    quick_handoff,
    aioclient_mock: AiohttpClientMocker,
    speaker,
) -> None:
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CANCEL_PHRASES: ""}
    )
    hermes = FakeHermes(aioclient_mock, slow=True)
    await talk(hass, "mes mails", satellite_id=SPEAKER)
    assert spoken(await talk(hass, "stop", satellite_id=SPEAKER)) == SAY_BUSY
    # No cancel question was asked, so a yes can't cancel either.
    assert spoken(await talk(hass, "oui", satellite_id=SPEAKER)) == SAY_BUSY
    assert hermes.stopped == []
    assert len(sent(aioclient_mock)) == 1
    hermes.release.set()
    await settle(hass)


async def test_cancel_word_inside_a_sentence_goes_to_hermes(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    FakeHermes(aioclient_mock, "C'est annulé.")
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
    FakeHermes(aioclient_mock, "D'accord.")
    await talk(hass, "retiens le chiffre 7")
    assert spoken(await talk(hass, text)) == SAY_RESET
    await talk(hass, "quel chiffre ?")
    first, second = sent(aioclient_mock)
    assert first["session_id"] != second["session_id"]


async def test_start_over_stops_the_running_one(
    hass: HomeAssistant, quick_handoff, aioclient_mock: AiohttpClientMocker, speaker
) -> None:
    hermes = FakeHermes(aioclient_mock, slow=True)
    await talk(hass, "mes mails", satellite_id=SPEAKER)
    assert spoken(await talk(hass, "on recommence")) == SAY_RESET
    hermes.release.set()
    await settle(hass)
    assert hermes.stopped == ["run_1"]
    assert speaker["announce"] == []


async def test_idle_starts_fresh_conversation(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    FakeHermes(aioclient_mock, "Oui.")
    clock = [1000.0]
    with patch.object(agent.time, "monotonic", side_effect=lambda: clock[0]):
        for minutes in (0, 19, 21):
            clock[0] += minutes * 60
            await talk(hass, "salut")
    names = [body["session_id"] for body in sent(aioclient_mock)]
    assert names[0] == names[1] != names[2]
