"""Config flow: enter the receiver's address, check it answers, then add it."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST

from .const import DEVICE_INFO_TIMEOUT, DOMAIN, TELNET_CHECK_TIMEOUT
from .pydenonconnect import DeviceInfo, DeviceInfoError, fetch_device_info
from .pydenonconnect.protocol import PORT

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = vol.Schema({vol.Required(CONF_HOST): str})


class CannotConnectError(Exception):
    """The receiver didn't answer."""


async def validate(host: str) -> DeviceInfo:
    """Read the device information and check the control port is open.

    The control port is closed while the receiver's Network Control setting
    is "Off in Standby" and the receiver is off.
    """
    try:
        info = await fetch_device_info(host, timeout=DEVICE_INFO_TIMEOUT)
    except DeviceInfoError as error:
        raise CannotConnectError from error
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(host, PORT), TELNET_CHECK_TIMEOUT
        )
    except (OSError, TimeoutError) as error:
        raise CannotConnectError from error
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()
    return info


class DenonConnectConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a receiver by its address."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            try:
                info = await validate(host)
            except CannotConnectError as error:
                _LOGGER.warning("cannot connect to %s: %s", host, error.__cause__)
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("unexpected error checking %s", host)
                errors["base"] = "unknown"
            else:
                if not info.unique_id:
                    return self.async_abort(reason="no_unique_id")
                await self.async_set_unique_id(info.unique_id)
                self._abort_if_unique_id_configured(updates={CONF_HOST: host})
                return self.async_create_entry(
                    title=info.friendly_name or f"{info.manufacturer} {info.model}",
                    data={CONF_HOST: host},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )
