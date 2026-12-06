"""Base entity: one device per receiver, push updates, honest availability."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from homeassistant.const import EntityCategory, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DenonConfigEntry, DenonRuntimeData
from .const import CHANNEL_NAMES, DOMAIN, ENABLED_SETTINGS
from .pydenonconnect import (
    Change,
    CommandTimeoutError,
    Setting,
    SettingBlockedError,
    SoundModeError,
    Zone,
    available_settings,
)
from .pydenonconnect.heos import HeosError, HeosNotConnectedError
from .pydenonconnect.settings import NUMBERS, SELECTS, SWITCHES, setting_for_key

CHANNEL_KEY = "channel_level_"
SETTING_DOMAINS = frozenset({Platform.NUMBER, Platform.SELECT, Platform.SWITCH})
SETTING_CODES = frozenset({s.code for s in (*SWITCHES, *SELECTS, *NUMBERS)} | {"CV", "TR"})


class DenonEntity(Entity):
    """An entity of the receiver's main zone.

    Unavailable only while the connection is down. Standby isn't a lost
    connection: the receiver answers nearly every query while off
    (docs/PROTOCOL.md section 6).
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    # The codes whose changes this entity shows. Empty means every change.
    codes: frozenset[str] = frozenset()

    def __init__(self, data: DenonRuntimeData, key: str) -> None:
        self._receiver = data.receiver
        info = data.info
        device_id = device_key(data)
        self._attr_unique_id = f"{device_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            connections={(CONNECTION_NETWORK_MAC, info.mac)} if info.mac else set(),
            manufacturer=info.manufacturer,
            model=info.model,
            name=info.friendly_name or f"{info.manufacturer} {info.model}",
            serial_number=info.serial,
            sw_version=info.firmware,
            configuration_url=f"http://{data.host}",
        )

    @property
    def available(self) -> bool:
        return self._receiver.connected

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._receiver.add_listener(self._handle_changes))
        self.async_on_remove(self._receiver.add_connection_listener(self._handle_connection))

    @callback
    def _handle_changes(self, changes: list[Change]) -> None:
        if not self.codes or any(
            change.zone is Zone.MAIN and change.code in self.codes for change in changes
        ):
            self.async_write_ha_state()

    @callback
    def _handle_connection(self, _connected: bool) -> None:
        self.async_write_ha_state()

    async def _command[T](self, call: Awaitable[T]) -> T:
        """Run a receiver command, turning failures into clear errors."""
        try:
            return await call
        except SettingBlockedError as error:
            # Refused before sending: the request can't apply now. Ignored
            # after sending: the receiver's side, with the likely reason.
            failure = HomeAssistantError if error.command else ServiceValidationError
            raise failure(
                translation_domain=DOMAIN,
                translation_key=error.reason,
                translation_placeholders={"command": error.command or ""},
            ) from error
        except SoundModeError as error:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key=error.reason,
                translation_placeholders={"sound_mode": error.name},
            ) from error
        except HeosNotConnectedError as error:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="heos_not_available"
            ) from error
        except HeosError as error:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="heos_refused",
                translation_placeholders={"detail": str(error)},
            ) from error
        except (ValueError, TypeError) as error:
            # Off the setting's steps, or an option that changed meanwhile.
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_value",
                translation_placeholders={"detail": str(error)},
            ) from error
        except CommandTimeoutError as error:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="not_confirmed",
                translation_placeholders={"command": error.command},
            ) from error
        except ConnectionError as error:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_connected"
            ) from error
        except TimeoutError as error:
            # Only the HEOS client raises a plain timeout.
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="heos_no_reply"
            ) from error


def device_key(data: DenonRuntimeData) -> str:
    """The prefix of every unique ID: the config entry's unique ID."""
    return data.device_id


def settings_for_entry(hass: HomeAssistant, entry: DenonConfigEntry) -> list[Setting]:
    """Return the receiver's settings, keeping every one it reported before.

    A preset with one subwoofer doesn't report Subwoofer 2 at all, and a busy
    or sleeping receiver leaves some queries unanswered. Those entities stay,
    showing unknown, so dashboards and history survive (docs/ENTITIES.md rule 8).
    """
    data = entry.runtime_data
    settings = available_settings(data.receiver.state)
    known = {setting.key for setting in settings}
    prefix = f"{device_key(data)}_"
    for registered in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        if registered.domain not in SETTING_DOMAINS or not registered.unique_id.startswith(prefix):
            continue
        key = registered.unique_id.removeprefix(prefix)
        if key not in known and (setting := setting_for_key(key)) is not None:
            settings.append(setting)
            known.add(key)
    return settings


def setup_settings[S: Setting](
    hass: HomeAssistant,
    entry: DenonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    kind: type[S],
    make: Callable[[DenonRuntimeData, S], Entity],
) -> None:
    """Add an entity for each setting of `kind`, now and whenever a new one appears."""
    data = entry.runtime_data
    added: set[str] = set()

    @callback
    def add(settings: list[Setting]) -> None:
        if data.unloading:
            return
        new = [s for s in settings if isinstance(s, kind) and s.key not in added]
        if new:
            added.update(setting.key for setting in new)
            async_add_entities(make(data, setting) for setting in new)

    @callback
    def changed(changes: list[Change]) -> None:
        # Only a code a setting is read from can make a new one appear.
        if any(change.code in SETTING_CODES for change in changes):
            add(available_settings(data.receiver.state))

    add(settings_for_entry(hass, entry))
    entry.async_on_unload(data.receiver.add_listener(changed))


class DenonSettingEntity(DenonEntity):
    """A receiver setting: a switch, select or number.

    Settings stay available while the receiver ignores them; changing one
    that can't apply now raises an error that says why (docs/ENTITIES.md).
    """

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, data: DenonRuntimeData, setting: Setting) -> None:
        super().__init__(data, setting.key)
        self.setting = setting
        self.codes = frozenset(
            {setting.code, "SSQSNZMA"} if setting.key == "quick_select" else {setting.code}
        )
        self._attr_entity_registry_enabled_default = setting.key in ENABLED_SETTINGS
        if setting.key.startswith(CHANNEL_KEY):
            self._attr_translation_key = "channel_level"
            channel = setting.map_key
            self._attr_translation_placeholders = {"channel": CHANNEL_NAMES.get(channel, channel)}
        elif setting.code == "TR":
            self._attr_translation_key = "trigger"
            self._attr_translation_placeholders = {"number": setting.map_key}
        else:
            self._attr_translation_key = setting.key

    async def _set(self, value: bool | float | str) -> None:
        await self._command(self._receiver.set_setting(self.setting, value))
