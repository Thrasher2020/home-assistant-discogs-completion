"""To-do platform for Discogs Completion."""

from __future__ import annotations

import logging

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import DiscogsCompletionCoordinator
from .entity import DiscogsCompletionEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[DiscogsCompletionCoordinator],
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the to-buy list."""
    async_add_entities([DiscogsToBuyTodo(entry.runtime_data)])


class DiscogsToBuyTodo(DiscogsCompletionEntity, TodoListEntity):
    """Recommendations as a to-do list.

    Completing or deleting an item dismisses that release permanently, which is
    the natural way to say "I have it" or "not interested".
    """

    _attr_translation_key = "to_buy"
    _attr_icon = "mdi:record-player"
    _attr_supported_features = (
        TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
    )

    def __init__(self, coordinator: DiscogsCompletionCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_to_buy"

    @property
    def todo_items(self) -> list[TodoItem]:
        """Live suggestions as needed, dismissed ones as completed."""
        items: list[TodoItem] = []
        data = self.coordinator.data
        live_uids: set[str] = set()
        if data is not None:
            for recommendation in data.recommendations:
                live_uids.add(recommendation.uid)
                suffix = f" ({recommendation.year})" if recommendation.year else ""
                items.append(
                    TodoItem(
                        uid=recommendation.uid,
                        summary=(
                            f"{recommendation.artist} - {recommendation.title}{suffix}"
                        ),
                        status=TodoItemStatus.NEEDS_ACTION,
                        description=recommendation.reason,
                    )
                )
        completed = 0
        for uid, summary in self.coordinator.dismissed_items():
            if uid in live_uids or uid in self.coordinator.cleared_uids:
                continue
            completed += 1
            items.append(
                TodoItem(
                    uid=uid,
                    summary=summary,
                    status=TodoItemStatus.COMPLETED,
                    description="Dismissed. Remove it to clear it from this list.",
                )
            )
        _LOGGER.debug(
            "To-do items: live=%s completed=%s dismissed=%s cleared=%s",
            len(live_uids),
            completed,
            len(self.coordinator.dismissed_uids),
            len(self.coordinator.cleared_uids),
        )
        return items

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Tick dismisses; untick restores."""
        if not item.uid:
            return
        status = getattr(item.status, "value", item.status)
        _LOGGER.debug("To-do update uid=%s status=%r", item.uid, status)
        if status == TodoItemStatus.COMPLETED.value:
            self.coordinator.async_dismiss(item.uid)
        elif status == TodoItemStatus.NEEDS_ACTION.value:
            self.coordinator.async_restore(item.uid)

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        """Delete a live row by dismissing it; clear a completed row, keeping it dismissed."""
        for uid in uids:
            if uid in self.coordinator.dismissed_uids:
                self.coordinator.async_clear_completed(uid)
            else:
                self.coordinator.async_dismiss(uid)

