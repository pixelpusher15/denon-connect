"""On/off settings, such as Dynamic EQ and Cinema EQ."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DenonConfigEntry, DenonRuntimeData
from .entity import DenonSettingEntity, settings_for_entry
from .pydenonconnect import SwitchSetting

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DenonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        DenonSwitch(entry.runtime_data, setting)
        for setting in settings_for_entry(hass, entry)
        if isinstance(setting, SwitchSetting)
    )


class DenonSwitch(DenonSettingEntity, SwitchEntity):
    setting: SwitchSetting

    def __init__(self, data: DenonRuntimeData, setting: SwitchSetting) -> None:
        super().__init__(data, setting)

    @property
    def is_on(self) -> bool | None:
        return self.setting.read(self._receiver.state)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)
