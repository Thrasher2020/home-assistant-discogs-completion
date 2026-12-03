"""Sensor platform for Discogs Completion."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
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
    """Set up the recommendations sensor."""
    async_add_entities([DiscogsRecommendationsSensor(entry.runtime_data)])


class DiscogsRecommendationsSensor(DiscogsCompletionEntity, SensorEntity):
    """Number of suggested additions, with the list in the attributes."""

    _attr_translation_key = "recommendations"
    _attr_icon = "mdi:disc-box-multiple"

    def __init__(self, coordinator: DiscogsCompletionCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_recommendations"

    @property
    def native_value(self) -> int | None:
        """Return the number of recommendations."""
        data = self.coordinator.data
        return len(data.recommendations) if data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the recommendation list and collection profile."""
        data = self.coordinator.data
        if data is None:
            return {}
        return {
            "recommendations": [item.as_dict() for item in data.recommendations],
            "collection_size": data.collection_size,
            "wantlist_size": data.wantlist_size,
            "artists_tracked": data.artists_tracked,
            "artists_pending": data.artists_pending,
            "decade_distribution": data.decade_distribution,
            "style_distribution": data.style_distribution,
            "last_collection_sync": data.last_collection_sync,
        }
