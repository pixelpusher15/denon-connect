"""Media players: the main zone with sound mode and now playing, and Zones 2 and 3."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
    RepeatMode,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DenonConfigEntry, DenonRuntimeData
from .const import DOMAIN
from .entity import DenonEntity
from .pydenonconnect import State, Zone
from .pydenonconnect.heos import NowPlaying
from .pydenonconnect.protocol import LEVEL_SCALE, level_to_volume_db, volume_to_level
from .pydenonconnect.sound_modes import command_for

PARALLEL_UPDATES = 1

# Inputs the receiver doesn't name in SSFUN. The names match what the
# official integration shows for them (docs/PARITY.md section 3).
UNNAMED_SOURCES = {"NET": "HEOS Music", "BT": "Bluetooth"}

# A zone can follow the main zone's input: Z2SOURCE, listed as SOURCE among
# Zone 2's inputs in Deviceinfo.xml.
FOLLOW_MAIN = {"Main zone source": "SOURCE"}

# Inputs that play through HEOS. On another input HEOS still reports the
# last network track, stale, so now playing shows only on these
# (docs/protocol/HEOS.md, live check). Bluetooth isn't verified yet.
HEOS_SOURCES = frozenset({"NET"})
PLAY_STATES = {
    "play": MediaPlayerState.PLAYING,
    "pause": MediaPlayerState.PAUSED,
    "stop": MediaPlayerState.IDLE,
}
REPEAT_MODES = {"off": RepeatMode.OFF, "on_all": RepeatMode.ALL, "on_one": RepeatMode.ONE}
TRANSPORT = (
    MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.STOP
    | MediaPlayerEntityFeature.NEXT_TRACK
    | MediaPlayerEntityFeature.PREVIOUS_TRACK
    | MediaPlayerEntityFeature.SHUFFLE_SET
    | MediaPlayerEntityFeature.REPEAT_SET
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DenonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    data = entry.runtime_data
    async_add_entities(
        [DenonMediaPlayer(data), *(DenonZonePlayer(data, zone) for zone in data.zones)]
    )


def receiver_sources(state: State) -> dict[str, str]:
    """Return the receiver's inputs by display name, skipping hidden ones."""
    hidden = {code for code, use in state.get_map("SSSOD").items() if use == "DEL"}
    names = {code: name for code, name in state.get_map("SSFUN").items() if code not in hidden}
    for code, name in UNNAMED_SOURCES.items():
        if code not in hidden and code not in names:
            names[code] = name
    return {name: code for code, name in names.items()}


class DenonMediaPlayer(DenonEntity, MediaPlayerEntity):
    """The receiver's main zone."""

    _attr_name = None
    _attr_device_class = MediaPlayerDeviceClass.RECEIVER
    _base_features = (
        MediaPlayerEntityFeature.TURN_ON
        | MediaPlayerEntityFeature.TURN_OFF
        | MediaPlayerEntityFeature.VOLUME_SET
        | MediaPlayerEntityFeature.VOLUME_STEP
        | MediaPlayerEntityFeature.VOLUME_MUTE
        | MediaPlayerEntityFeature.SELECT_SOURCE
        | MediaPlayerEntityFeature.SELECT_SOUND_MODE
    )
    # One receiver step is 0.5 dB, which is 0.005 of the level scale.
    _attr_volume_step = 0.5 / LEVEL_SCALE
    codes = frozenset({"ZM", "PW", "MV", "MU", "SI", "SSFUN", "SSSOD", "MS", "OPSML"})

    def __init__(self, data: DenonRuntimeData) -> None:
        super().__init__(data, "media_player")
        self._heos = data.heos

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._heos.add_listener(self._handle_heos))

    @callback
    def _handle_heos(self) -> None:
        self.async_write_ha_state()

    def _now_playing(self) -> NowPlaying | None:
        """What HEOS reports, while the input is one HEOS plays on."""
        if self._receiver.state.source() not in HEOS_SOURCES or not self._heos.available:
            return None
        return self._heos.now_playing

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        if self._now_playing() is None:
            return self._base_features
        return self._base_features | TRANSPORT

    @property
    def state(self) -> MediaPlayerState | None:
        power = self._receiver.state.power()
        if power is None:
            return None
        if not power:
            return MediaPlayerState.OFF
        playing = self._now_playing()
        if playing is not None and playing.state in PLAY_STATES:
            return PLAY_STATES[playing.state]
        return MediaPlayerState.ON

    # Sound modes, named as the receiver lists them for the current input.

    @property
    def sound_mode(self) -> str | None:
        return self._receiver.sound_mode()

    @property
    def sound_mode_list(self) -> list[str] | None:
        """The modes with a known command, plus the selected one so it always shows."""
        selected = self._receiver.sound_mode()
        modes = [
            name
            for name in self._receiver.sound_mode_list()
            if command_for(name) is not None or name == selected
        ]
        return modes or None

    async def async_select_sound_mode(self, sound_mode: str) -> None:
        await self._command(self._receiver.set_sound_mode(sound_mode))

    # Now playing on network inputs, from HEOS.

    @property
    def media_content_type(self) -> MediaType | None:
        playing = self._now_playing()
        return MediaType.MUSIC if playing is not None and playing.title else None

    @property
    def media_title(self) -> str | None:
        playing = self._now_playing()
        return None if playing is None else playing.title or playing.station

    @property
    def media_artist(self) -> str | None:
        playing = self._now_playing()
        return None if playing is None else playing.artist

    @property
    def media_album_name(self) -> str | None:
        playing = self._now_playing()
        return None if playing is None else playing.album

    @property
    def media_image_url(self) -> str | None:
        playing = self._now_playing()
        return None if playing is None else playing.image_url

    @property
    def media_duration(self) -> float | None:
        playing = self._now_playing()
        return None if playing is None else playing.duration

    @property
    def media_position(self) -> float | None:
        playing = self._now_playing()
        return None if playing is None else playing.position

    @property
    def media_position_updated_at(self) -> datetime | None:
        playing = self._now_playing()
        return None if playing is None else playing.position_updated

    @property
    def shuffle(self) -> bool | None:
        playing = self._now_playing()
        return None if playing is None else playing.shuffle

    @property
    def repeat(self) -> RepeatMode | None:
        playing = self._now_playing()
        if playing is None or playing.repeat is None:
            return None
        return REPEAT_MODES.get(playing.repeat)

    # Home Assistant offers these only while supported_features includes
    # them, which is only on a network input with HEOS available.

    async def async_media_play(self) -> None:
        await self._command(self._heos.play())

    async def async_media_pause(self) -> None:
        await self._command(self._heos.pause())

    async def async_media_stop(self) -> None:
        await self._command(self._heos.stop())

    async def async_media_next_track(self) -> None:
        await self._command(self._heos.next_track())

    async def async_media_previous_track(self) -> None:
        await self._command(self._heos.previous_track())

    async def async_set_shuffle(self, shuffle: bool) -> None:
        await self._command(self._heos.set_play_mode(shuffle=shuffle))

    async def async_set_repeat(self, repeat: RepeatMode) -> None:
        modes = {mode: key for key, mode in REPEAT_MODES.items()}
        await self._command(self._heos.set_play_mode(repeat=modes[repeat]))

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
        return receiver_sources(self._receiver.state)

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
        await self._command(self._receiver.set_volume_db(level_to_volume_db(volume)))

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


class DenonZonePlayer(DenonEntity, MediaPlayerEntity):
    """Zone 2 or 3: power, volume, mute and input, on the zone's own device.

    The zone picks from the main zone's inputs. Sound modes and now playing
    are the main zone's only.
    """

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
    codes = frozenset({"ZM", "MV", "MU", "SI"})
    shared_codes = frozenset({"SSFUN", "SSSOD"})

    def __init__(self, data: DenonRuntimeData, zone: Zone) -> None:
        super().__init__(data, f"{zone}_media_player", zone)
        self._prefix = "Z2" if zone is Zone.ZONE2 else "Z3"

    @property
    def state(self) -> MediaPlayerState | None:
        power = self._receiver.state.power(self.zone)
        if power is None:
            return None
        return MediaPlayerState.ON if power else MediaPlayerState.OFF

    @property
    def volume_level(self) -> float | None:
        value = self._receiver.state.get("MV", self.zone)
        try:
            return None if value is None else volume_to_level(value)
        except ValueError:
            return None

    @property
    def is_volume_muted(self) -> bool | None:
        return self._receiver.state.muted(self.zone)

    def _sources(self) -> dict[str, str]:
        return {**receiver_sources(self._receiver.state), **FOLLOW_MAIN}

    @property
    def source_list(self) -> list[str] | None:
        return list(self._sources())

    @property
    def source(self) -> str | None:
        code = self._receiver.state.source(self.zone)
        if code is None:
            return None
        names = {code: name for name, code in self._sources().items()}
        return names.get(code, code)

    async def async_turn_on(self) -> None:
        await self._command(self._receiver.set_power(True, self.zone))

    async def async_turn_off(self) -> None:
        await self._command(self._receiver.set_power(False, self.zone))

    def _require_on(self) -> None:
        """Refuse what a zone can't take while it's off.

        Zone 2 ignored volume and mute while off. An input turned it on, with
        the echo after 2.2 s, past the command timeout, and without the hold
        that turning on from standby needs; so turning on stays turn_on's job
        (docs/PROTOCOL.md section 6, "Zone 2 check").
        """
        if self._receiver.state.power(self.zone) is False:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="zone_off")

    async def async_volume_up(self) -> None:
        self._require_on()
        await self._command(self._receiver.set_value(f"{self._prefix}UP", "MV", self.zone))

    async def async_volume_down(self) -> None:
        self._require_on()
        await self._command(self._receiver.set_value(f"{self._prefix}DOWN", "MV", self.zone))

    async def async_set_volume_level(self, volume: float) -> None:
        self._require_on()
        await self._command(self._receiver.set_volume_db(level_to_volume_db(volume), self.zone))

    async def async_mute_volume(self, mute: bool) -> None:
        self._require_on()
        await self._command(self._receiver.set_mute(mute, self.zone))

    async def async_select_source(self, source: str) -> None:
        self._require_on()
        code = self._sources().get(source)
        if code is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_source",
                translation_placeholders={"source": source},
            )
        await self._command(self._receiver.set_source(code, self.zone))
