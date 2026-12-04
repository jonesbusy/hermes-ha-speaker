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
- "Annule" or "laisse tomber" cancels a request that is still running.
- "On recommence" or "nouvelle conversation" starts a fresh Hermes conversation.
- Phrase matching ignores case, accents and punctuation.

## How it works

```
Voice PE ──ESPHome──▶ HA Assist pipeline
                      ├─ STT (fr)
                      ├─ Conversation agent: Hermes ──POST /v1/responses──▶ Hermes gateway
                      └─ TTS (fr) ──▶ Voice PE
```

Home Assistant still handles the wake word, speech-to-text and text-to-speech. There is one speaker,
so there is one Hermes conversation at a time (`homeassistant-speaker-<id>`). It is replaced
by a fresh one on a start-over or cancel phrase, after **New conversation after** minutes
of silence, or when you ask something new while an older request is still running. When Hermes ends its reply with a question, the speaker keeps
listening.

### Hand-off

If Hermes has not answered after the hand-off time, the speaker says the hand-off message
and goes back to idle. The request keeps running. When it finishes, the answer is announced
on the speaker (`assist_satellite.announce`), or with `assist_satellite.start_conversation`
when it is a question, so you can answer without the wake word. Typed requests get a
persistent notification.

Assist cancels a turn after about 30 s, so the hand-off can't be set above 29 s. `0` waits
for the answer instead.

### Cancel

After a hand-off, say one of the cancel phrases (default: "annule", "annuler", "annule ça",
"laisse tomber", "oublie ça"). The running request is cancelled (the HTTP request to Hermes
is closed), the next question starts a fresh conversation, and the speaker says
"D'accord, j'annule." (or "Il n'y a rien à annuler.").

Limits:

- Only the whole utterance counts. "Annule mon rendez-vous de demain" goes to Hermes.
- Hermes may keep working on its side after the connection closes; its answer is just never
  spoken. A real server-side cancel needs a Hermes API change.
- Before the hand-off the speaker is busy and can't hear you. Lower the hand-off time if you
  want to be able to cancel sooner.
- With **Prefer handling commands locally** on, Home Assistant may answer some short words
  itself before they reach this integration. That's why "stop" is not a default phrase.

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
| Hand-off after | 8 s (max 29) | `0` waits for the answer |
| Hand-off message | "Je travaille dessus, un instant." | |
| Start-over phrases | French, see above | Empty turns it off |
| Cancel phrases | French, see above | Empty turns it off |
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
