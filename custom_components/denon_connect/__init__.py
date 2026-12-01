"""Denon Connect: Denon and Marantz AV receivers over the IP control protocol."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .const import CONNECT_TIMEOUT, DEVICE_INFO_TIMEOUT, DOMAIN
from .pydenonconnect import DeviceInfo, DeviceInfoError, Receiver, fetch_device_info

PLATFORMS: list[Platform] = [
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


@dataclass(slots=True)
class DenonRuntimeData:
    """What a config entry holds while loaded."""

    receiver: Receiver
    info: DeviceInfo
    host: str


type DenonConfigEntry = ConfigEntry[DenonRuntimeData]


async def async_setup_entry(hass: HomeAssistant, entry: DenonConfigEntry) -> bool:
    """Connect to the receiver and set up its entities."""
    host: str = entry.data[CONF_HOST]
    try:
        info = await fetch_device_info(host, timeout=DEVICE_INFO_TIMEOUT)
    except DeviceInfoError as error:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={"host": host},
        ) from error

    receiver = Receiver(host)
    try:
        await receiver.connect(timeout=CONNECT_TIMEOUT)
    except (TimeoutError, OSError) as error:
        await receiver.close()
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={"host": host},
        ) from error

    entry.runtime_data = DenonRuntimeData(receiver=receiver, info=info, host=host)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DenonConfigEntry) -> bool:
    """Unload the entities and close the connection."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.receiver.close()
    return unloaded
