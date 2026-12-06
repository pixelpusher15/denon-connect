"""Config flow: add a receiver by address or discovery, change its address, pick zones."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
from typing import Any
from urllib.parse import urlparse

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST
from homeassistant.core import callback
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig
from homeassistant.helpers.service_info.ssdp import SsdpServiceInfo

from .const import DEVICE_INFO_TIMEOUT, DOMAIN, TELNET_CHECK_TIMEOUT
from .device import ZONES, chosen_zones, other_device, same_device
from .pydenonconnect import DeviceInfo, DeviceInfoError, fetch_device_info
from .pydenonconnect.protocol import PORT

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = vol.Schema({vol.Required(CONF_HOST): str})


class CannotConnectError(Exception):
    """The receiver didn't answer."""


class NotReceiverError(CannotConnectError):
    """No receiver device information at the address: a HEOS speaker, say."""


async def validate(host: str) -> DeviceInfo:
    """Read the device information and check the control port is open."""
    info = await read_info(host)
    await check_port(host)
    return info


async def read_info(host: str) -> DeviceInfo:
    try:
        return await fetch_device_info(host, timeout=DEVICE_INFO_TIMEOUT)
    except DeviceInfoError as error:
        raise NotReceiverError from error


async def check_port(host: str) -> None:
    """The control port is closed while the receiver's Network Control
    setting is "Off in Standby" and the receiver is off.
    """
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(host, PORT), TELNET_CHECK_TIMEOUT
        )
    except (OSError, TimeoutError) as error:
        raise CannotConnectError from error
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()


def _title(info: DeviceInfo) -> str:
    return info.friendly_name or f"{info.manufacturer} {info.model}"


def _is_address(host: str) -> bool:
    """Whether a host is an IP address rather than a name."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


class DenonConnectConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a receiver by its address, or confirm one discovered over SSDP."""

    VERSION = 1

    def __init__(self) -> None:
        self._host = ""
        self._info: DeviceInfo | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return DenonConnectOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            try:
                info = await validate(host)
            except CannotConnectError as error:
                _LOGGER.debug("cannot connect to %s: %s", host, error.__cause__)
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("unexpected error checking %s", host)
                errors["base"] = "unknown"
            else:
                if not info.unique_id:
                    return self.async_abort(reason="no_unique_id")
                await self.async_set_unique_id(info.unique_id)
                self._abort_if_unique_id_configured(updates={CONF_HOST: host})
                return self.async_create_entry(title=_title(info), data={CONF_HOST: host})
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_ssdp(self, discovery_info: SsdpServiceInfo) -> ConfigFlowResult:
        """A Denon or Marantz device announced itself. HEOS speakers do too."""
        host = urlparse(discovery_info.ssdp_location or "").hostname
        if not host:
            return self.async_abort(reason="not_supported")
        self._async_abort_entries_match({CONF_HOST: host})
        # The device information comes first: a HEOS speaker has no control
        # port either, and should abort as not a receiver.
        try:
            info = await read_info(host)
        except NotReceiverError:
            return self.async_abort(reason="not_supported")
        if info.zones is None:
            # Only the UPnP file answered, as on a HEOS speaker: no receiver here.
            return self.async_abort(reason="not_supported")
        if not info.unique_id:
            return self.async_abort(reason="no_unique_id")
        for entry in self._async_current_entries(include_ignore=False):
            # Set up under its serial, say, while this fetch found a MAC too.
            if entry.unique_id != info.unique_id and same_device(entry.unique_id, info):
                return self.async_abort(reason="already_configured")
        await self.async_set_unique_id(info.unique_id)
        known = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, info.unique_id)
        # A host name the user typed outlasts address changes; keep it.
        keep = known is not None and not _is_address(known.data.get(CONF_HOST, ""))
        self._abort_if_unique_id_configured(updates=None if keep else {CONF_HOST: host})
        try:
            await check_port(host)
        except CannotConnectError:
            return self.async_abort(reason="cannot_connect")
        self._host, self._info = host, info
        self.context["title_placeholders"] = {"name": _title(info)}
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add the discovered receiver once the user agrees."""
        assert self._info is not None
        if user_input is not None:
            return self.async_create_entry(title=_title(self._info), data={CONF_HOST: self._host})
        self._set_confirm_only()
        return self.async_show_form(
            step_id="confirm",
            description_placeholders={"name": _title(self._info), "host": self._host},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the receiver's address. It must still be the same receiver."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            try:
                info = await validate(host)
            except CannotConnectError as error:
                _LOGGER.debug("cannot connect to %s: %s", host, error.__cause__)
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("unexpected error checking %s", host)
                errors["base"] = "unknown"
            else:
                if not info.unique_id:
                    return self.async_abort(reason="no_unique_id")
                if other_device(entry.unique_id, info):
                    return self.async_abort(reason="wrong_device")
                return self.async_update_reload_and_abort(entry, data_updates={CONF_HOST: host})
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, user_input or {CONF_HOST: entry.data[CONF_HOST]}
            ),
            errors=errors,
        )


class DenonConnectOptionsFlow(OptionsFlowWithReload):
    """Turn Zones 2 and 3 on or off. Each zone turned on gets its own device.

    Saving reloads the entry, which adds or removes the zones' devices.
    """

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data={"zones": user_input.get("zones", [])})
        entry = self.config_entry
        # The receiver says how many zones it has. Until it does, offer all;
        # a zone already chosen is always offered, so it can be turned off.
        zones = entry.runtime_data.info.zones if entry.state is ConfigEntryState.LOADED else None
        chosen = {number for number, zone in ZONES.items() if zone in chosen_zones(entry.options)}
        offered = [
            str(number)
            for number in sorted(ZONES)
            if zones is None or number <= zones or number in chosen
        ]
        if not offered:
            return self.async_abort(reason="no_zones")
        schema = vol.Schema(
            {
                vol.Optional("zones"): SelectSelector(
                    SelectSelectorConfig(options=offered, multiple=True, translation_key="zones")
                )
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, {"zones": entry.options.get("zones", [])}
            ),
        )
