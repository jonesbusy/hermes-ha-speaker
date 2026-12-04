# AGENTS.md

Guidance for coding agents working in this repository.

## What this is

A Home Assistant custom integration (`custom_components/hermes_speaker`) that makes a
Hermes Agent gateway the Assist conversation agent of **one** French-speaking speaker.
It is an independent, small implementation; keep it simple and don't copy code from
`ericgla/hermes-agent-home-assistant-voice`.

Scope is deliberately small. Don't add back multi-speaker, room, music player, health
sensor or automation-action features unless the owner asks.

## Layout

| Path | Role |
|---|---|
| `custom_components/hermes_speaker/__init__.py` | Setup |
| `.../api.py` | HTTP client for the Hermes runs API (start, poll, stop) |
| `.../conversation.py` | Agent: instructions, hand-off, cancel, start over |
| `.../config_flow.py` | Setup and options forms |
| `.../const.py` | Option keys, `DEFAULTS`, spoken French text |
| `.../strings.json`, `translations/en.json`, `translations/fr.json` | UI text. Keep the three in sync (`strings.json` == `en.json`) |
| `tests/` | pytest with `pytest-homeassistant-custom-component` |

## Rules

- Everything spoken on the speaker is French. Put spoken text in `const.py`.
- New options go in `DEFAULTS` (`const.py`), `OPTIONS_SCHEMA`, and all three string files.
- Renaming or removing a stored option needs a config entry migration and a test.
- Never log or commit API keys, tokens or personal transcripts.
- One logical change per commit, so each can be reverted.
- Git author: `Valentin Delaye <jonesbusy@users.noreply.github.com>`. Don't push unless asked.

## Checks

```bash
uv venv -p 3.14 .venv && uv pip install -p .venv -r requirements_test.txt
.venv/bin/pytest
uvx ruff check . && uvx ruff format --check .
```

CI runs the same plus `hassfest` and the HACS action (`.github/workflows/`).

## Pull requests

Use the repository's pull request template if one exists. Describe the behavior change on
the speaker and how it was tested (unit tests, and a live voice turn when relevant).
