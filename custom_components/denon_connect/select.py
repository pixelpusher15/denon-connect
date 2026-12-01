"""Named-choice settings, such as MultEQ, the dimmer and picture mode."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DenonConfigEntry, DenonRuntimeData
from .entity import DenonSettingEntity, setup_settings
from .pydenonconnect import SelectSetting

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DenonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    setup_settings(hass, entry, async_add_entities, SelectSetting, DenonSelect)


class DenonSelect(DenonSettingEntity, SelectEntity):
    """A setting with named options.

    Options are stable keys translated in strings.json, except quick select,
    whose options are the names set on the receiver.
    """

    setting: SelectSetting

    def __init__(self, data: DenonRuntimeData, setting: SelectSetting) -> None:
        super().__init__(data, setting)

    @property
    def options(self) -> list[str]:
        return list(self.setting.options_for(self._receiver.state).values())

    @property
    def current_option(self) -> str | None:
        return self.setting.read(self._receiver.state)

    async def async_select_option(self, option: str) -> None:
        await self._set(option)
