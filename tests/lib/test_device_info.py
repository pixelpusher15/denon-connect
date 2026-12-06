import asyncio
import re
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from pydenonconnect import device_info
from pydenonconnect.device_info import DeviceInfoError, fetch_device_info, parse_device_info

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "x3700h" / "atmos"
DEVICEINFO = (FIXTURE / "deviceinfo.xml").read_bytes()
UPNP = (FIXTURE / "aios_device.xml").read_bytes()


def test_parse_both_files() -> None:
    info = parse_device_info(DEVICEINFO, UPNP)
    assert info.model == "AVR-X3700H"
    assert info.manufacturer == "Denon"
    assert info.mac == "02:00:00:00:00:01"  # Redacted in the fixture.
    assert info.unique_id == info.mac
    assert info.serial == "XXXXXXXXXXXXX"
    assert info.firmware == "3.139.173"
    assert info.zones == 2
    assert {"DynamicEq", "AudioDelay", "CenterSpread"} <= info.capabilities
    assert len(info.capabilities) == 117


def test_parse_upnp_only() -> None:
    info = parse_device_info(None, UPNP)
    assert info.model == "AVR-X3700H"
    assert info.mac == "02:00:00:00:00:01"  # From lanMac.
    # Only Deviceinfo.xml says how many zones there are.
    assert info.zones is None
    assert info.capabilities == frozenset()


def test_zones_default_to_one_when_deviceinfo_leaves_them_out() -> None:
    info = parse_device_info(DEVICEINFO.replace(b"<DeviceZones>2", b"<DeviceZones>"), None)
    assert info.zones == 1


def test_parse_deviceinfo_only_falls_back_to_serial() -> None:
    info = parse_device_info(DEVICEINFO.replace(b"020000000001", b"bad"), None)
    assert info.mac is None
    assert info.unique_id is None
    assert info.manufacturer == "Denon"


def test_parse_nothing_raises() -> None:
    with pytest.raises(DeviceInfoError):
        parse_device_info(b"not xml", None)


def test_parse_without_any_mac_uses_the_serial() -> None:
    deviceinfo = re.sub(rb"<MacAddress>.*?</MacAddress>", b"", DEVICEINFO)
    upnp = re.sub(rb"<lanMac>.*?</lanMac>", b"", UPNP)
    info = parse_device_info(deviceinfo, upnp)
    assert info.mac is None
    assert info.unique_id == "XXXXXXXXXXXXX"


async def test_fetch_with_no_response_raises() -> None:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read(1024)
        await asyncio.sleep(5)  # Never answers.
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        with pytest.raises(DeviceInfoError, match="no response"):
            await device_info.http_get("127.0.0.1", port, "/", timeout=0.2)
    finally:
        server.close()


async def serve(files: dict[str, bytes]) -> asyncio.Server:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        request = await reader.readuntil(b"\r\n\r\n")
        path = request.split()[1].decode()
        if path in files:
            # The receiver sends the headers and body in separate packets.
            writer.write(b"HTTP/1.0 200 OK\r\n\r\n")
            await writer.drain()
            await asyncio.sleep(0.05)
            writer.write(files[path])
        else:
            writer.write(b"HTTP/1.0 404 Not Found\r\n\r\n")
        await writer.drain()
        writer.close()

    return await asyncio.start_server(handle, "127.0.0.1", 0)


@pytest.fixture
async def http(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    server = await serve({device_info.DEVICEINFO_PATH: DEVICEINFO, device_info.UPNP_PATH: UPNP})
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(device_info, "DEVICEINFO_PORT", port)
    monkeypatch.setattr(device_info, "UPNP_PORT", port)
    yield
    server.close()
    await server.wait_closed()


async def test_fetch_over_http(http: None) -> None:
    info = await fetch_device_info("127.0.0.1", timeout=5)
    assert info.model == "AVR-X3700H"
    assert info.zones == 2


async def test_fetch_with_one_file_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    server = await serve({device_info.UPNP_PATH: UPNP})
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(device_info, "DEVICEINFO_PORT", port)
    monkeypatch.setattr(device_info, "UPNP_PORT", port)
    try:
        info = await fetch_device_info("127.0.0.1", timeout=5)
        assert info.zones is None
    finally:
        server.close()
        await server.wait_closed()


async def test_fetch_unreachable_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    server = await serve({})
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(device_info, "DEVICEINFO_PORT", port)
    monkeypatch.setattr(device_info, "UPNP_PORT", port)
    try:
        with pytest.raises(DeviceInfoError):
            await fetch_device_info("127.0.0.1", timeout=5)
    finally:
        server.close()
        await server.wait_closed()


async def test_connect_failure_raises() -> None:
    with pytest.raises(DeviceInfoError):
        await device_info.http_get("127.0.0.1", 9, "/", timeout=0.2)
