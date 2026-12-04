"""Setup form (URL and key) and options form."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .api import HermesApi, HermesAuthError, HermesError
from .const import (
    API_KEY,
    CANCEL_PHRASES,
    DEFAULTS,
    DOMAIN,
    HANDOFF_MESSAGE,
    HANDOFF_SECONDS,
    IDLE_MINUTES,
    MAX_HANDOFF_SECONDS,
    MODEL,
    PROMPT,
    RESET_PHRASES,
    SESSION_KEY,
    TIMEOUT_SECONDS,
    URL,
)

# Text options an emptied field turns off, instead of restoring the default.
TEXT_OPTIONS = (MODEL, SESSION_KEY, HANDOFF_MESSAGE, RESET_PHRASES, CANCEL_PHRASES)


def _seconds(low: int, high: int, unit: str = "s") -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=low, max=high, unit_of_measurement=unit, mode=NumberSelectorMode.BOX
        )
    )


SETUP_SCHEMA = vol.Schema(
    {
        vol.Required(URL): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
        vol.Required(API_KEY): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)

OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Optional(PROMPT): TextSelector(TextSelectorConfig(multiline=True)),
        vol.Optional(MODEL): TextSelector(),
        vol.Optional(SESSION_KEY): TextSelector(),
        vol.Required(HANDOFF_SECONDS): _seconds(0, MAX_HANDOFF_SECONDS),
        vol.Optional(HANDOFF_MESSAGE): TextSelector(),
        vol.Optional(RESET_PHRASES): TextSelector(),
        vol.Optional(CANCEL_PHRASES): TextSelector(),
        vol.Required(IDLE_MINUTES): _seconds(0, 1440, "min"),
        vol.Required(TIMEOUT_SECONDS): _seconds(5, 1800),
    }
)


class HermesSpeakerFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            api = HermesApi(
                async_get_clientsession(self.hass), user_input[URL], user_input[API_KEY]
            )
            try:
                await api.check()
            except HermesAuthError:
                errors["base"] = "invalid_auth"
            except HermesError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(title="Hermes", data=user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(SETUP_SCHEMA, user_input),
            errors=errors,
        )

    @staticmethod
    def async_get_options_flow(entry) -> OptionsFlowWithReload:
        return HermesSpeakerOptions()


class HermesSpeakerOptions(OptionsFlowWithReload):
    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={key: "" for key in TEXT_OPTIONS} | user_input
            )
        current = DEFAULTS | dict(self.config_entry.options)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(OPTIONS_SCHEMA, current),
        )
