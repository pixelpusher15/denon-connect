"""Numeric settings, such as bass, audio delay and channel levels."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DenonConfigEntry, DenonRuntimeData
from .entity import DenonSettingEntity, settings_for_entry
from .pydenonconnect import NumberSetting

PARALLEL_UPDATES = 1

# Durations get a device class so Home Assistant can convert their units.
DURATIONS = {"ms": UnitOfTime.MILLISECONDS, "min": UnitOfTime.MINUTES}
# Wide ranges are easier to type than to slide.
BOX_MODE = frozenset({"audio_delay", "delay_time"})


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DenonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        DenonNumber(entry.runtime_data, setting)
        for setting in settings_for_entry(hass, entry)
        if isinstance(setting, NumberSetting)
    )


class DenonNumber(DenonSettingEntity, NumberEntity):
    setting: NumberSetting

    def __init__(self, data: DenonRuntimeData, setting: NumberSetting) -> None:
        super().__init__(data, setting)
        self._attr_native_min_value = setting.minimum
        self._attr_native_max_value = setting.maximum
        self._attr_native_step = setting.step
        if setting.unit in DURATIONS:
            self._attr_device_class = NumberDeviceClass.DURATION
            self._attr_native_unit_of_measurement = DURATIONS[setting.unit]
        elif setting.unit:
            self._attr_native_unit_of_measurement = setting.unit
        self._attr_mode = NumberMode.BOX if setting.key in BOX_MODE else NumberMode.AUTO

    @property
    def native_value(self) -> float | None:
        return self.setting.read(self._receiver.state)

    async def async_set_native_value(self, value: float) -> None:
        await self._set(value)
