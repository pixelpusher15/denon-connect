"""Named-choice settings, such as MultEQ, the dimmer and picture mode."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DenonConfigEntry, DenonRuntimeData
from .entity import DenonEntity, DenonSettingEntity, setup_settings
from .pydenonconnect import SelectSetting

# Sound mode groups as SSSMG reports them, with stable option keys.
GROUPS = {"MOV": "movie", "MUS": "music", "GAM": "game", "PUR": "pure"}

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DenonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    setup_settings(hass, entry, async_add_entities, SelectSetting, DenonSelect)
    if entry.runtime_data.receiver.state.get("SSSMG") is not None:
        async_add_entities([DenonSoundModeGroup(entry.runtime_data)])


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


class DenonSoundModeGroup(DenonEntity, SelectEntity):
    """The sound mode group: Movie, Music, Game or Pure.

    Each group remembers its own mode, and the media player's sound mode list
    is the current group's.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "sound_mode_group"
    codes = frozenset({"SSSMG"})

    def __init__(self, data: DenonRuntimeData) -> None:
        super().__init__(data, "sound_mode_group")
        self._attr_options = list(GROUPS.values())

    @property
    def current_option(self) -> str | None:
        group = self._receiver.state.get("SSSMG")
        return None if group is None else GROUPS.get(group)

    async def async_select_option(self, option: str) -> None:
        group = next(code for code, key in GROUPS.items() if key == option)
        await self._command(self._receiver.set_sound_mode_group(group))
