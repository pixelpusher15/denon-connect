"""Actions: send a raw command line, and read the whole receiver again."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .pydenonconnect import CommandTimeoutError

if TYPE_CHECKING:
    from . import DenonConfigEntry

ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_COMMAND = "command"
ATTR_WAIT_FOR = "wait_for"
ATTR_TIMEOUT = "timeout"

SERVICE_SEND_COMMAND = "send_command"
SERVICE_RESYNC = "resync"

SEND_COMMAND_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_COMMAND): cv.string,
        vol.Optional(ATTR_WAIT_FOR): cv.string,
        vol.Optional(ATTR_TIMEOUT): vol.All(vol.Coerce(float), vol.Range(min=0.1, max=30)),
    }
)
RESYNC_SCHEMA = vol.Schema({vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string})


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions once, for every receiver."""

    async def send_command(call: ServiceCall) -> ServiceResponse:
        """Send a line, as the receiver's own protocol writes it.

        Admin only: a raw line can change any setting. With `wait_for`, returns
        the lines the receiver sends that start with it.
        """
        await _require_admin(hass, call)
        entry = _loaded_entry(hass, call)
        receiver = entry.runtime_data.receiver
        try:
            lines = await receiver.send_command(
                call.data[ATTR_COMMAND],
                wait_for=call.data.get(ATTR_WAIT_FOR),
                timeout=call.data.get(ATTR_TIMEOUT),
            )
        except ValueError as error:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_command",
                translation_placeholders={"detail": str(error)},
            ) from error
        except CommandTimeoutError as error:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="no_reply",
                translation_placeholders={"command": error.command},
            ) from error
        except ConnectionError as error:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_connected"
            ) from error
        if not call.return_response:
            return None
        return {"lines": lines}

    async def resync(call: ServiceCall) -> None:
        """Query every value again, as after a reconnect."""
        entry = _loaded_entry(hass, call)
        receiver = entry.runtime_data.receiver
        if not receiver.connected:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="not_connected")
        try:
            await receiver.resync()
        except ConnectionError as error:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_connected"
            ) from error

    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_COMMAND,
        send_command,
        schema=SEND_COMMAND_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(DOMAIN, SERVICE_RESYNC, resync, schema=RESYNC_SCHEMA)


async def _require_admin(hass: HomeAssistant, call: ServiceCall) -> None:
    """Refuse a call from a user who isn't an administrator."""
    if call.context.user_id is None:
        return  # Automations and scripts run with no user.
    user = await hass.auth.async_get_user(call.context.user_id)
    if user is None or not user.is_admin:
        raise Unauthorized(context=call.context)


def _loaded_entry(hass: HomeAssistant, call: ServiceCall) -> DenonConfigEntry:
    entry_id: str = call.data[ATTR_CONFIG_ENTRY_ID]
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="unknown_entry",
            translation_placeholders={"entry_id": entry_id},
        )
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_loaded",
            translation_placeholders={"title": entry.title},
        )
    return entry
