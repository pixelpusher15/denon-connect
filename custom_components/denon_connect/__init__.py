"""Denon Connect: Denon and Marantz AV receivers over the IP control protocol."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import CONNECT_TIMEOUT, DEVICE_INFO_TIMEOUT, DOMAIN
from .pydenonconnect import DeviceInfo, DeviceInfoError, Receiver, fetch_device_info
from .pydenonconnect.heos import HeosClient
from .services import async_setup_services

PLATFORMS: list[Platform] = [
    Platform.BUTTON,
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
    # Now playing and transport on network sources. Optional: when the HEOS
    # CLI can't be reached, everything else still works.
    heos: HeosClient
    info: DeviceInfo
    host: str
    # The prefix of every unique ID: the config entry's unique ID, which the
    # config flow set from the MAC address (else the serial). Never taken from
    # a fresh fetch, so a partly failed fetch can't change entity IDs.
    device_id: str
    # Set while unloading, so late receiver events add no entities.
    unloading: bool = False


type DenonConfigEntry = ConfigEntry[DenonRuntimeData]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions, which work on any loaded receiver."""
    async_setup_services(hass)
    return True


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

    if _other_device(entry.unique_id, info):
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="wrong_device",
            translation_placeholders={"host": host},
        )

    receiver = Receiver(host)
    try:
        await receiver.connect(timeout=CONNECT_TIMEOUT)
    except (TimeoutError, OSError) as error:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={"host": host},
        ) from error

    heos = HeosClient(host, serial=info.serial)
    heos.start()

    async def close() -> None:
        await heos.close()
        await receiver.close()

    entry.runtime_data = DenonRuntimeData(
        receiver=receiver,
        heos=heos,
        info=info,
        host=host,
        device_id=entry.unique_id or info.unique_id or host,
    )

    async def close_on_stop(_event: Event) -> None:
        await close()

    # Home Assistant doesn't unload entries when it stops.
    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, close_on_stop))
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await close()
        raise
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DenonConfigEntry) -> bool:
    """Unload the entities and close the connection."""
    data = entry.runtime_data
    data.unloading = True
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await data.heos.close()
        await data.receiver.close()
    else:
        data.unloading = False
    return unloaded


def _other_device(unique_id: str | None, info: DeviceInfo) -> bool:
    """Whether a different receiver now answers at the entry's address.

    Compares like with like: the entry's ID is a MAC address when the config
    flow found one, else a serial. A missing value is never a mismatch.
    """
    if not unique_id:
        return False
    if ":" in unique_id:
        return info.mac is not None and info.mac != unique_id
    return info.serial is not None and info.serial != unique_id
