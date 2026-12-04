"""Config flow for Discogs Completion."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_AI_TASK_ENTITY,
    CONF_ALLOWED_GENRES,
    CONF_ARTIST_TTL_HOURS,
    CONF_ARTISTS_PER_CYCLE,
    CONF_COLLECTION_TTL_HOURS,
    CONF_EXCLUDE_FORMATS,
    CONF_EXCLUDE_SINGLES,
    CONF_SINGLE_MAX_TRACKS,
    CONF_MAX_ARTISTS,
    DISCOGS_GENRES,
    CONF_MIN_OWNED,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_TOKEN,
    CONF_TOP_N,
    CONF_USERNAME,
    CONF_VINYL_ONLY,
    DEFAULT_ARTIST_TTL_HOURS,
    DEFAULT_ARTISTS_PER_CYCLE,
    DEFAULT_COLLECTION_TTL_HOURS,
    DEFAULT_ALLOWED_GENRES,
    DEFAULT_EXCLUDE_FORMATS,
    DEFAULT_EXCLUDE_SINGLES,
    DEFAULT_SINGLE_MAX_TRACKS,
    DEFAULT_MAX_ARTISTS,
    DEFAULT_MIN_OWNED,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_TOP_N,
    DEFAULT_VINYL_ONLY,
    DOMAIN,
)
from .coordinator import DiscogsAuthError, DiscogsClient, DiscogsError, DiscogsNotFound

_LOGGER = logging.getLogger(__name__)


async def _validate(hass: HomeAssistant, username: str, token: str) -> str | None:
    """Return an error key, or None when the credentials work."""
    client = DiscogsClient(hass, token)
    try:
        await client.async_validate(username)
    except DiscogsAuthError:
        return "invalid_auth"
    except DiscogsNotFound:
        return "invalid_username"
    except (DiscogsError, aiohttp.ClientError, TimeoutError):
        return "cannot_connect"
    return None


class DiscogsCompletionConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the initial setup."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the Discogs username and token."""
        errors: dict[str, str] = {}

        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            token = user_input[CONF_TOKEN].strip()
            error = await _validate(self.hass, username, token)
            if error:
                errors["base"] = error
            else:
                await self.async_set_unique_id(username.lower())
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Discogs: {username}",
                    data={CONF_USERNAME: username, CONF_TOKEN: token},
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME): cv.string,
                    vol.Required(CONF_TOKEN): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        """Return the options flow."""
        return DiscogsCompletionOptionsFlow()


class DiscogsCompletionOptionsFlow(OptionsFlow):
    """Tune the crawler and recommendation output."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options form."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        options = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_SCAN_INTERVAL_MINUTES,
                    default=options.get(
                        CONF_SCAN_INTERVAL_MINUTES, DEFAULT_SCAN_INTERVAL_MINUTES
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=5, max=1440)),
                vol.Optional(
                    CONF_COLLECTION_TTL_HOURS,
                    default=options.get(
                        CONF_COLLECTION_TTL_HOURS, DEFAULT_COLLECTION_TTL_HOURS
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=72)),
                vol.Optional(
                    CONF_ARTIST_TTL_HOURS,
                    default=options.get(
                        CONF_ARTIST_TTL_HOURS, DEFAULT_ARTIST_TTL_HOURS
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=24, max=720)),
                vol.Optional(
                    CONF_MIN_OWNED,
                    default=options.get(CONF_MIN_OWNED, DEFAULT_MIN_OWNED),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=10)),
                vol.Optional(
                    CONF_MAX_ARTISTS,
                    default=options.get(CONF_MAX_ARTISTS, DEFAULT_MAX_ARTISTS),
                ): vol.All(vol.Coerce(int), vol.Range(min=5, max=500)),
                vol.Optional(
                    CONF_ARTISTS_PER_CYCLE,
                    default=options.get(
                        CONF_ARTISTS_PER_CYCLE, DEFAULT_ARTISTS_PER_CYCLE
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=20)),
                vol.Optional(
                    CONF_TOP_N,
                    default=options.get(CONF_TOP_N, DEFAULT_TOP_N),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=500)),
                vol.Optional(
                    CONF_VINYL_ONLY,
                    default=options.get(CONF_VINYL_ONLY, DEFAULT_VINYL_ONLY),
                ): cv.boolean,
                vol.Optional(
                    CONF_EXCLUDE_FORMATS,
                    default=options.get(
                        CONF_EXCLUDE_FORMATS, DEFAULT_EXCLUDE_FORMATS
                    ),
                ): cv.string,
                vol.Optional(
                    CONF_EXCLUDE_SINGLES,
                    default=options.get(
                        CONF_EXCLUDE_SINGLES, DEFAULT_EXCLUDE_SINGLES
                    ),
                ): cv.boolean,
                vol.Optional(
                    CONF_SINGLE_MAX_TRACKS,
                    default=options.get(
                        CONF_SINGLE_MAX_TRACKS, DEFAULT_SINGLE_MAX_TRACKS
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=10)),
                vol.Optional(
                    CONF_ALLOWED_GENRES,
                    default=options.get(
                        CONF_ALLOWED_GENRES, DEFAULT_ALLOWED_GENRES
                    ),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value=genre, label=genre)
                            for genre in DISCOGS_GENRES
                        ],
                        multiple=True,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CONF_AI_TASK_ENTITY,
                    description={
                        "suggested_value": options.get(CONF_AI_TASK_ENTITY)
                    },
                ): EntitySelector(EntitySelectorConfig(domain="ai_task")),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
