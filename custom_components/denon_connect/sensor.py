"""Signal and sound mode sensors (tier T2 in docs/ENTITIES.md)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import SensorEntity, SensorEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DenonConfigEntry, DenonRuntimeData
from .entity import DenonEntity

PARALLEL_UPDATES = 0

# What the receiver reports with no input signal (docs/PROTOCOL.md section 6).
NO_SIGNAL = frozenset({"", "NON", "Unknown"})


def _signal(value: str | None) -> str | None:
    if value is None or value in NO_SIGNAL:
        return None
    return value


def _sample_rate(value: str | None) -> str | None:
    """Show "48K" as "48 kHz" and "441" as "44.1 kHz"."""
    value = _signal(value)
    if value is None:
        return None
    if value.endswith("K") and value[:-1].isdigit():
        return f"{value[:-1]} kHz"
    if len(value) == 3 and value.isdigit():
        return f"{value[:2]}.{value[2]} kHz"
    return value


def _audio_format(value: str | None) -> str | None:
    """Return None for the empty " / /.0" the receiver reports with no signal."""
    value = _signal(value)
    if value is None or not value.replace("/", "").replace(".0", "").strip():
        return None
    return value


@dataclass(frozen=True, kw_only=True)
class DenonSensorDescription(SensorEntityDescription):
    code: str
    value_fn: Callable[[str | None], str | None] = _signal


SENSORS: tuple[DenonSensorDescription, ...] = (
    DenonSensorDescription(key="decoder", translation_key="decoder", code="SYSDA"),
    DenonSensorDescription(key="mode_info", translation_key="mode_info", code="SYSMI"),
    DenonSensorDescription(
        key="sample_rate", translation_key="sample_rate", code="SSINFAISFSV", value_fn=_sample_rate
    ),
    DenonSensorDescription(
        key="audio_format",
        translation_key="audio_format",
        code="SSINFAISFOR",
        value_fn=_audio_format,
    ),
    DenonSensorDescription(key="sound_mode", translation_key="sound_mode", code="MS"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DenonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(DenonSensor(entry.runtime_data, description) for description in SENSORS)


class DenonSensor(DenonEntity, SensorEntity):
    """A value the receiver reports about its input signal or processing."""

    entity_description: DenonSensorDescription
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, data: DenonRuntimeData, description: DenonSensorDescription) -> None:
        super().__init__(data, description.key)
        self.entity_description = description
        self.codes = frozenset({description.code})

    @property
    def native_value(self) -> str | None:
        return self.entity_description.value_fn(
            self._receiver.state.get(self.entity_description.code)
        )
