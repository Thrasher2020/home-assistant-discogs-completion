"""Button platform for Discogs Completion."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import DiscogsCompletionCoordinator
from .entity import DiscogsCompletionEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[DiscogsCompletionCoordinator],
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the maintenance buttons."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            DiscogsRefreshButton(coordinator),
            DiscogsResetDismissedButton(coordinator),
        ]
    )


class DiscogsRefreshButton(DiscogsCompletionEntity, ButtonEntity):
    """Run another crawl cycle now."""

    _attr_translation_key = "refresh"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: DiscogsCompletionCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_refresh"

    async def async_press(self) -> None:
        """Request a refresh."""
        await self.coordinator.async_request_refresh()


class DiscogsResetDismissedButton(DiscogsCompletionEntity, ButtonEntity):
    """Bring back every dismissed recommendation."""

    _attr_translation_key = "reset_dismissed"
    _attr_icon = "mdi:restore"

    def __init__(self, coordinator: DiscogsCompletionCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_reset_dismissed"

    async def async_press(self) -> None:
        """Clear the dismissal list."""
        await self.coordinator.async_reset_dismissed()
