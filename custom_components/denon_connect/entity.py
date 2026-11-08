"""Base entity: one device per receiver, push updates, honest availability."""

from __future__ import annotations

from collections.abc import Awaitable

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.entity import Entity

from . import DenonRuntimeData
from .const import DOMAIN
from .pydenonconnect import Change, CommandTimeoutError, Zone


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
        device_id = info.unique_id or data.host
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
