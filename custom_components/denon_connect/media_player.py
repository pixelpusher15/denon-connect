"""The main zone media player: power, volume, mute and source."""

from __future__ import annotations

from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DenonConfigEntry, DenonRuntimeData
from .const import DOMAIN
from .entity import DenonEntity
from .pydenonconnect.protocol import VOLUME_MAX, VOLUME_ZERO, volume_to_level

PARALLEL_UPDATES = 1

# Inputs the receiver doesn't name in SSFUN. The names match what the
# official integration shows for them (docs/PARITY.md section 3).
UNNAMED_SOURCES = {"NET": "HEOS Music", "BT": "Bluetooth"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DenonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([DenonMediaPlayer(entry.runtime_data)])


class DenonMediaPlayer(DenonEntity, MediaPlayerEntity):
    """The receiver's main zone."""

    _attr_name = None
    _attr_device_class = MediaPlayerDeviceClass.RECEIVER
    _attr_supported_features = (
        MediaPlayerEntityFeature.TURN_ON
        | MediaPlayerEntityFeature.TURN_OFF
        | MediaPlayerEntityFeature.VOLUME_SET
        | MediaPlayerEntityFeature.VOLUME_STEP
        | MediaPlayerEntityFeature.VOLUME_MUTE
        | MediaPlayerEntityFeature.SELECT_SOURCE
    )
    # One receiver step is 0.5 dB on the 0 to 98 scale.
    _attr_volume_step = 0.5 / VOLUME_MAX
    codes = frozenset({"ZM", "PW", "MV", "MU", "SI", "SSFUN", "SSSOD", "MS"})

    def __init__(self, data: DenonRuntimeData) -> None:
        super().__init__(data, "media_player")

    @property
    def state(self) -> MediaPlayerState | None:
        power = self._receiver.state.power()
        if power is None:
            return None
        return MediaPlayerState.ON if power else MediaPlayerState.OFF

    @property
    def volume_level(self) -> float | None:
        value = self._receiver.state.get("MV")
        try:
            return None if value is None else volume_to_level(value)
        except ValueError:
            return None

    @property
    def is_volume_muted(self) -> bool | None:
        return self._receiver.state.muted()

    def _sources(self) -> dict[str, str]:
        """Return the receiver's inputs by display name, skipping hidden ones."""
        state = self._receiver.state
        hidden = {code for code, use in state.get_map("SSSOD").items() if use == "DEL"}
        names = {code: name for code, name in state.get_map("SSFUN").items() if code not in hidden}
        for code, name in UNNAMED_SOURCES.items():
            if code not in hidden and code not in names:
                names[code] = name
        return {name: code for code, name in names.items()}

    @property
    def source_list(self) -> list[str] | None:
        return list(self._sources()) or None

    @property
    def source(self) -> str | None:
        code = self._receiver.state.source()
        if code is None:
            return None
        names = {code: name for name, code in self._sources().items()}
        return names.get(code, code)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # The raw sound mode string, as the official integration exposes it.
        return {"sound_mode_raw": self._receiver.state.get("MS")}

    async def async_turn_on(self) -> None:
        await self._command(self._receiver.set_power(True))

    async def async_turn_off(self) -> None:
        await self._command(self._receiver.set_power(False))

    async def async_volume_up(self) -> None:
        await self._command(self._receiver.set_value("MVUP", "MV"))

    async def async_volume_down(self) -> None:
        await self._command(self._receiver.set_value("MVDOWN", "MV"))

    async def async_set_volume_level(self, volume: float) -> None:
        # The official mapping: level is relative to the 0 to 98 scale, in 0.5 steps.
        db = round(volume * VOLUME_MAX * 2) / 2 - VOLUME_ZERO
        await self._command(self._receiver.set_volume_db(db))

    async def async_mute_volume(self, mute: bool) -> None:
        await self._command(self._receiver.set_mute(mute))

    async def async_select_source(self, source: str) -> None:
        code = self._sources().get(source)
        if code is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_source",
                translation_placeholders={"source": source},
            )
        await self._command(self._receiver.set_source(code))
