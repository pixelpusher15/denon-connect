"""Read the receiver's identity and capabilities over HTTP, once at setup.

Two files: /goform/Deviceinfo.xml on port 8080 (model, MAC, zone count and
the capability list) and the UPnP description on port 60006 (serial number,
firmware and friendly name). Neither has a telnet equivalent
(docs/PROTOCOL.md section 1.3).
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

DEVICEINFO_PORT = 8080
DEVICEINFO_PATH = "/goform/Deviceinfo.xml"
UPNP_PORT = 60006
UPNP_PATH = "/upnp/desc/aios_device/aios_device.xml"
MAX_RESPONSE = 1_000_000


class DeviceInfoError(ConnectionError):
    """The receiver's device information couldn't be read."""


@dataclass(frozen=True, slots=True)
class DeviceInfo:
    """What the receiver says about itself."""

    model: str
    manufacturer: str
    mac: str | None = None  # Lower case, colon separated.
    serial: str | None = None
    firmware: str | None = None
    friendly_name: str | None = None
    # The number of zones, main included. None when Deviceinfo.xml couldn't
    # be read: the UPnP file doesn't say, and guessing one would hide zones.
    zones: int | None = None
    capabilities: frozenset[str] = field(default_factory=frozenset)

    @property
    def unique_id(self) -> str | None:
        """The MAC address if known, else the serial number."""
        return self.mac or self.serial


def _text(root: ET.Element | None, tag: str) -> str | None:
    if root is None:
        return None
    for element in root.iter():
        # UPnP files use a namespace, so match on the local name.
        if element.tag.rsplit("}", 1)[-1] == tag and element.text and element.text.strip():
            return element.text.strip()
    return None


def _format_mac(value: str | None) -> str | None:
    if not value:
        return None
    digits = re.sub(r"[^0-9A-Fa-f]", "", value).lower()
    if len(digits) != 12:
        return None
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


def _parse(data: bytes | None) -> ET.Element | None:
    if not data:
        return None
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        return None


def parse_device_info(deviceinfo: bytes | None, upnp: bytes | None) -> DeviceInfo:
    """Build DeviceInfo from the two XML files. Either may be missing."""
    info = _parse(deviceinfo)
    desc = _parse(upnp)
    if info is None and desc is None:
        raise DeviceInfoError("no device information")
    upnp_model = _text(desc, "modelName")  # "Denon AVR-X3700H"
    model = _text(info, "ModelName") or (upnp_model.split(" ", 1)[-1] if upnp_model else "")
    manufacturer = _text(desc, "manufacturer") or (
        upnp_model.split(" ", 1)[0] if upnp_model and " " in upnp_model else "Denon"
    )
    zones = _text(info, "DeviceZones")
    capabilities = (
        frozenset(e.text.strip() for e in info.iter("FuncName") if e.text and e.text.strip())
        if info is not None
        else frozenset()
    )
    return DeviceInfo(
        model=model.replace("*", "").strip() or "AV receiver",
        manufacturer=manufacturer,
        mac=_format_mac(_text(info, "MacAddress") or _text(desc, "lanMac")),
        serial=_text(desc, "serialNumber"),
        firmware=_text(desc, "firmware_version"),
        friendly_name=_text(desc, "friendlyName"),
        zones=_zones(info, zones),
        capabilities=capabilities,
    )


def _zones(info: ET.Element | None, zones: str | None) -> int | None:
    """DeviceZones, or 1 when Deviceinfo.xml leaves it out; None without that file."""
    if info is None:
        return None
    return int(zones) if zones and zones.isascii() and zones.isdigit() else 1


async def read_to_end(reader: asyncio.StreamReader) -> bytes:
    """Read until the server closes, up to MAX_RESPONSE bytes.

    The receiver sends the headers and body in separate packets, so a single
    read can return the headers alone.
    """
    response = b""
    while chunk := await reader.read(MAX_RESPONSE - len(response)):
        response += chunk
    return response


async def http_get(host: str, port: int, path: str, timeout: float) -> bytes:
    """Fetch a small file with HTTP/1.0. Raises DeviceInfoError on any failure."""
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, TimeoutError) as error:
        raise DeviceInfoError(f"cannot reach {host}:{port}: {error}") from error
    try:
        request = f"GET {path} HTTP/1.0\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n"
        writer.write(request.encode("ascii"))
        await writer.drain()
        response = await asyncio.wait_for(read_to_end(reader), timeout)
    except (OSError, TimeoutError) as error:
        raise DeviceInfoError(f"no response from {host}:{port}: {error}") from error
    finally:
        writer.close()
        with contextlib.suppress(OSError, ConnectionError, TimeoutError):
            await asyncio.wait_for(writer.wait_closed(), 1.0)
    head, _, body = response.partition(b"\r\n\r\n")
    status = head.split(b"\r\n", 1)[0].split()
    if len(status) < 2 or status[1] != b"200":
        raise DeviceInfoError(f"{host}:{port}{path} answered {head[:40]!r}")
    return body


async def fetch_device_info(host: str, timeout: float = 10.0) -> DeviceInfo:
    """Read both files. Either may fail on some models; both failing raises."""
    results = await asyncio.gather(
        http_get(host, DEVICEINFO_PORT, DEVICEINFO_PATH, timeout),
        http_get(host, UPNP_PORT, UPNP_PATH, timeout),
        return_exceptions=True,
    )
    deviceinfo, upnp = (r if isinstance(r, bytes) else None for r in results)
    if deviceinfo is None and upnp is None:
        errors = "; ".join(str(r) for r in results if isinstance(r, BaseException))
        raise DeviceInfoError(f"cannot read device information from {host}: {errors}")
    return parse_device_info(deviceinfo, upnp)
