"""The Discogs Completion integration."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import DiscogsCompletionCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BUTTON,
    Platform.TODO,
    Platform.AI_TASK,
]

DiscogsCompletionConfigEntry = ConfigEntry[DiscogsCompletionCoordinator]


async def async_setup_entry(
    hass: HomeAssistant, entry: DiscogsCompletionConfigEntry
) -> bool:
    """Set up Discogs Completion from a config entry."""
    coordinator = DiscogsCompletionCoordinator(hass, entry)
    await coordinator.async_load()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # The first crawl runs after Home Assistant has started so a slow Discogs
    # response can never delay bootstrap.
    coordinator.async_start()
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: DiscogsCompletionConfigEntry
) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.async_shutdown()
    return unload_ok


async def _async_update_listener(
    hass: HomeAssistant, entry: DiscogsCompletionConfigEntry
) -> None:
    """Reload when the options change."""
    await hass.config_entries.async_reload(entry.entry_id)
