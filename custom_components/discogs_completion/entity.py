"""Shared base entity for Discogs Completion."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, NAME
from .coordinator import DiscogsCompletionCoordinator


class DiscogsCompletionEntity(CoordinatorEntity[DiscogsCompletionCoordinator]):
    """Base entity tied to one Discogs account."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: DiscogsCompletionCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.username.lower())},
            name=f"Discogs: {coordinator.username}",
            manufacturer="Discogs",
            model=NAME,
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=(
                f"https://www.discogs.com/user/{coordinator.username}/collection"
            ),
        )
