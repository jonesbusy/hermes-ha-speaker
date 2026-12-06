# Hermes Speaker

A small Home Assistant integration that makes a [Hermes Agent](https://github.com/NousResearch/hermes-agent)
gateway the conversation agent of a single French-speaking Assist speaker, such as a Home
Assistant Voice Preview Edition.

It was inspired by [hermes-agent-home-assistant-voice](https://github.com/ericgla/hermes-agent-home-assistant-voice)
by Eric Glanz (MIT), but is a separate, much smaller implementation for one setup: one
speaker, French, and no other connected devices.

## Features

- Everything spoken on the speaker is French.
- Hermes gets the local date and time on every turn.
- If Hermes hasn't answered after 8 s, the speaker says "Je travaille dessus, un instant."
  and announces the answer when it's ready.
- "Annule" or "laisse tomber" stops a request that is still running, on the Hermes side too.
- A new question while an earlier one still runs asks whether to cancel it. "Oui" cancels it and
  asks the new question; "non" keeps the earlier answer, which is then spoken as usual. With
  cancel off, the speaker only says it is still busy.
- "On recommence" or "nouvelle conversation" starts a fresh Hermes conversation.
- Phrase matching ignores case, accents, punctuation, spaces, doubled letters and a final
  "e" or "s", so speech-to-text spellings like "A nul !" still match "annule".

## How it works

```
Voice PE ──ESPHome──▶ HA Assist pipeline
                      ├─ STT (fr)
                      ├─ Conversation agent: Hermes ──/v1/runs──▶ Hermes gateway
                      └─ TTS (fr) ──▶ Voice PE
```

Home Assistant still handles the wake word, speech-to-text and text-to-speech. There is one speaker,
so there is one Hermes conversation (the run's `session_id`, `homeassistant-speaker-<id>`)
and at most one running request at a time. Each question starts a Hermes run
(`POST /v1/runs`), which is polled until it ends. The conversation is replaced by a fresh one
on a start-over phrase or after **New conversation after** minutes of silence. Asking
something new while an older request is still running stops the older run
(`POST /v1/runs/{id}/stop`) and keeps the conversation. When Hermes ends its reply with a
question, the speaker keeps listening.

### Conversation flow

The [conversation state machine](docs/conversation-state-machine.excalidraw.svg) shows how a turn moves between idle, running, asking to cancel and hand-off.

![Conversation state machine](docs/conversation-state-machine.svg)

### Hand-off

If Hermes has not answered after the hand-off time, the speaker says the hand-off message
and goes back to idle. The request keeps running. When it finishes, the answer is announced
on the speaker (`assist_satellite.announce`), or with `assist_satellite.start_conversation`
when it is a question, so you can answer without the wake word. Typed requests get a
persistent notification.

Assist cancels a turn after about 30 s, so the hand-off is between 1 and 29 s. Hermes keeps
working after a hand-off; the answer is announced when it is ready.

### Cancel

After a hand-off, say one of the cancel phrases (default: "annule", "annuler", "annule ça",
"laisse tomber", "oublie ça", "stop", "arrête"). The running Hermes run is stopped on the server
(`POST /v1/runs/{id}/stop`, which interrupts the agent and its background processes), and
the speaker says "D'accord, j'annule." (or "Il n'y a rien à annuler."). The conversation
goes on. The turn is marked stale before the stop is sent, so its answer is never spoken,
even if the stop fails or Hermes finishes at the same moment.

Limits:

- Only whole sentences count. "Annule mon rendez-vous de demain" goes to Hermes. A yes is a
  sentence made only of yes or cancel phrases ("ok bien sûr", "d'accord vas-y"); "ok et la météo"
  does not count.
- Before the hand-off the speaker is busy and can't hear you. Lower the hand-off time if you
  want to be able to cancel sooner.
- With **Prefer handling commands locally** on, Home Assistant may answer some short words
  such as "stop" itself before they reach this integration.

### Start over

Saying exactly one of the start-over phrases starts a fresh Hermes conversation without
asking Hermes, and the speaker says "D'accord, on recommence."

## Setup

1. Turn on the Hermes API server in `~/.hermes/.env` (`API_SERVER_ENABLED=true`,
   `API_SERVER_KEY=<long random string>`, `API_SERVER_HOST=0.0.0.0`), restart the gateway,
   and check `curl -H "Authorization: Bearer $API_SERVER_KEY" http://<hermes-host>:8642/v1/models`
   from the Home Assistant host. Don't expose port 8642 to the internet.
2. Remove the upstream **Hermes Agent Conversation** integration if you had it. Copy
   `custom_components/hermes_speaker` into your Home Assistant config directory
   (or let your Nix configuration fetch this repository at a pinned commit), then restart
   Home Assistant.
3. **Settings → Devices & services → Add integration → Hermes Speaker**, and enter the
   gateway URL and key.
4. **Settings → Voice assistants**: create or edit a French assistant, set the conversation
   agent to **Hermes**, and pick French speech-to-text and text-to-speech. Assign it to
   the speaker in the ESPHome device page.

## Options

| Option | Default | What it does |
|---|---|---|
| Voice instructions | short spoken French | Sent to Hermes on every turn, with the local time |
| Model | *(empty)* | Empty uses the gateway's default model |
| Memory session key | `homeassistant:speaker` | Sent as `X-Hermes-Session-Key`. Empty turns it off |
| Hand-off after | 8 s (1 to 29 s) | Say the hand-off message after this long; the answer is announced later |
| Hand-off message | "Je travaille dessus, un instant." | |
| Start-over phrases | French, see above | Empty turns it off |
| Cancel phrases | French, see above | Empty turns cancel off, speech-to-text variants included |
| New conversation after | 20 min | `0` turns it off |
| Maximum response time | 600 s | Give up on a Hermes request after this long |

## Troubleshooting

Debug logging shows what the speaker heard and when a request is handed off:

```yaml
logger:
  logs:
    custom_components.hermes_speaker: debug
```

## Development

```bash
uv venv -p 3.14 .venv
uv pip install -p .venv -r requirements_test.txt
.venv/bin/pytest
uvx ruff check . && uvx ruff format --check .
```

See [AGENTS.md](AGENTS.md) for the conventions used in this repository.

## License

[MIT](LICENSE).
