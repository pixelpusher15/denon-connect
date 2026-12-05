"""One-shot actions: next and previous sound mode, and reading the receiver again."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DenonConfigEntry, DenonRuntimeData
from .entity import DenonEntity
from .pydenonconnect import Change, Receiver

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class DenonButtonDescription(ButtonEntityDescription):
    press: Callable[[Receiver], Awaitable[Any]]


BUTTONS = (
    # Next and previous reach every mode the receiver offers, including the
    # ones with no known command (pydenonconnect.sound_modes).
    DenonButtonDescription(
        key="next_sound_mode",
        translation_key="next_sound_mode",
        entity_category=EntityCategory.CONFIG,
        press=lambda receiver: receiver.next_sound_mode(),
    ),
    DenonButtonDescription(
        key="previous_sound_mode",
        translation_key="previous_sound_mode",
        entity_category=EntityCategory.CONFIG,
        press=lambda receiver: receiver.previous_sound_mode(),
    ),
    DenonButtonDescription(
        key="resync",
        translation_key="resync",
        entity_category=EntityCategory.DIAGNOSTIC,
        press=lambda receiver: receiver.resync(),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DenonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    data = entry.runtime_data
    async_add_entities(DenonButton(data, description) for description in BUTTONS)


class DenonButton(DenonEntity, ButtonEntity):
    entity_description: DenonButtonDescription

    def __init__(self, data: DenonRuntimeData, description: DenonButtonDescription) -> None:
        super().__init__(data, description.key)
        self.entity_description = description

    @callback
    def _handle_changes(self, changes: list[Change]) -> None:
        """A button has no state to follow; only availability changes it."""

    async def async_press(self) -> None:
        await self._command(self.entity_description.press(self._receiver))
