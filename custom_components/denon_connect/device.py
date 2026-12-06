"""The receiver's device and its zones' child devices (docs/ENTITIES.md)."""

from __future__ import annotations

from collections.abc import Mapping

from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    ChildDeviceInfo,
    DeviceInfo,
)

from .const import DOMAIN
from .pydenonconnect import DeviceInfo as ReceiverInfo
from .pydenonconnect import Zone

# The zones an options flow can offer, by number. The main zone is always there.
ZONES = {2: Zone.ZONE2, 3: Zone.ZONE3}


def main_device_info(info: ReceiverInfo, host: str, device_id: str) -> DeviceInfo:
    """The receiver itself, which is also the main zone."""
    return DeviceInfo(
        identifiers={(DOMAIN, device_id)},
        connections={(CONNECTION_NETWORK_MAC, info.mac)} if info.mac else set(),
        manufacturer=info.manufacturer,
        model=info.model,
        name=info.friendly_name or f"{info.manufacturer} {info.model}",
        serial_number=info.serial,
        sw_version=info.firmware,
        configuration_url=f"http://{host}",
    )


def other_device(unique_id: str | None, info: ReceiverInfo) -> bool:
    """Whether a different receiver now answers at the entry's address.

    Compares like with like: the entry's ID is a MAC address when the config
    flow found one, else a serial. A missing value is never a mismatch.
    """
    if not unique_id:
        return False
    if ":" in unique_id:
        return info.mac is not None and info.mac != unique_id
    return info.serial is not None and info.serial != unique_id


def same_device(unique_id: str | None, info: ReceiverInfo) -> bool:
    """Whether the receiver is the one the entry's ID names, compared like with like."""
    if not unique_id:
        return False
    return unique_id == (info.mac if ":" in unique_id else info.serial)


def zone_identifier(device_id: str, zone: Zone) -> tuple[str, str]:
    return (DOMAIN, f"{device_id}_{zone}")


def zone_device_info(device_id: str, parent_device_id: str, zone: Zone) -> ChildDeviceInfo:
    """Zone 2 or 3: a child of the receiver, named "Zone 2" under it."""
    return ChildDeviceInfo(
        identifiers={zone_identifier(device_id, zone)},
        parent_device_id=parent_device_id,
        translation_key=str(zone),
    )


def chosen_zones(options: Mapping[str, object]) -> tuple[Zone, ...]:
    """The zones the user turned on in the options."""
    chosen = options.get("zones", [])
    if not isinstance(chosen, list):
        return ()
    picked = {str(item) for item in chosen}
    return tuple(ZONES[number] for number in sorted(ZONES) if str(number) in picked)


def enabled_zones(options: Mapping[str, object], zones: int | None) -> tuple[Zone, ...]:
    """The zones the user turned on, that this receiver has.

    `zones` is None when the receiver didn't say this time; then every chosen
    zone is set up rather than any dropped.
    """
    numbers = {zone: number for number, zone in ZONES.items()}
    return tuple(zone for zone in chosen_zones(options) if zones is None or numbers[zone] <= zones)
