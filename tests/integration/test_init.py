"""Setup, unload, and retrying when the receiver isn't reachable."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from conftest import HOST, INFO
from custom_components.denon_connect.const import DOMAIN
from custom_components.denon_connect.pydenonconnect import DeviceInfoError, Receiver
from fake_receiver import FakeReceiver


async def test_setup_and_unload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert entry.state is ConfigEntryState.LOADED
    receiver = entry.runtime_data.receiver  # Home Assistant clears runtime_data on unload.
    assert receiver.connected
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert not receiver.connected


async def test_one_device_with_identity(
    hass: HomeAssistant, entry: MockConfigEntry, device_registry: dr.DeviceRegistry
) -> None:
    devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
    assert len(devices) == 1
    device = devices[0]
    assert device.manufacturer == "Denon"
    assert device.model == "AVR-X3700H"
    assert device.sw_version == "3.139.173"
    assert device.serial_number == "XXXXXXXXXXXXX"
    assert (dr.CONNECTION_NETWORK_MAC, "02:00:00:00:00:01") in device.connections
    assert device.configuration_url == f"http://{HOST}"


async def test_retries_without_device_info(hass: HomeAssistant) -> None:
    config_entry = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: HOST}, unique_id="x")
    config_entry.add_to_hass(hass)
    with patch(
        "custom_components.denon_connect.fetch_device_info",
        AsyncMock(side_effect=DeviceInfoError("no")),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_retries_when_control_port_is_closed(
    hass: HomeAssistant, fake: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    await fake.stop()  # Nothing listens on the port now.
    monkeypatch.setattr("custom_components.denon_connect.CONNECT_TIMEOUT", 0.5)

    def factory(host: str, **_: object) -> Receiver:
        return Receiver("127.0.0.1", fake.port, connect_timeout=0.2)

    config_entry = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: HOST}, unique_id="x")
    config_entry.add_to_hass(hass)
    with (
        patch("custom_components.denon_connect.Receiver", factory),
        patch("custom_components.denon_connect.fetch_device_info", AsyncMock(return_value=INFO)),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def _setup_with_info(hass: HomeAssistant, info: object) -> MockConfigEntry:
    """Set up an entry whose stored ID is the recorded MAC, with `info` fetched."""
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_HOST: HOST}, unique_id=INFO.unique_id, title="Denon Receiver"
    )
    entry.add_to_hass(hass)
    with patch("custom_components.denon_connect.fetch_device_info", AsyncMock(return_value=info)):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def test_entity_ids_survive_a_fetch_without_the_mac(
    hass: HomeAssistant, patch_receiver: None, entity_registry: er.EntityRegistry
) -> None:
    # Only the UPnP file loaded this time, so there's no MAC: IDs must not change.
    entry = await _setup_with_info(hass, replace(INFO, mac=None))
    assert entry.state is ConfigEntryState.LOADED
    ids = {e.unique_id for e in er.async_entries_for_config_entry(entity_registry, entry.entry_id)}
    assert ids
    assert all(unique_id.startswith(f"{INFO.unique_id}_") for unique_id in ids)
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_other_receiver_at_the_address_retries(
    hass: HomeAssistant, patch_receiver: None
) -> None:
    entry = await _setup_with_info(hass, replace(INFO, mac="02:00:00:00:00:99"))
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_connection_closes_when_home_assistant_stops(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    receiver = entry.runtime_data.receiver
    assert receiver.connected
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert not receiver.connected
    assert not entry.runtime_data.heos.available


class _UnreachableReceiver:
    """A receiver whose connection times out."""

    def __init__(self, host: str, **_: object) -> None:
        self.closed = False

    async def connect(self, timeout: float = 30.0) -> None:
        raise TimeoutError

    async def close(self) -> None:
        self.closed = True


async def test_unreachable_telnet_retries(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_HOST: HOST}, unique_id=INFO.unique_id, title="Denon Receiver"
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.denon_connect.Receiver", _UnreachableReceiver),
        patch("custom_components.denon_connect.fetch_device_info", AsyncMock(return_value=INFO)),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_failed_platform_setup_closes_the_connection(
    hass: HomeAssistant, patch_receiver: None
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_HOST: HOST}, unique_id=INFO.unique_id, title="Denon Receiver"
    )
    entry.add_to_hass(hass)
    with patch.object(
        hass.config_entries, "async_forward_entry_setups", side_effect=RuntimeError("boom")
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert not entry.runtime_data.receiver.connected


@pytest.mark.parametrize(
    ("unique_id", "mac", "serial", "other"),
    [
        (None, "02:00:00:00:00:01", "S1", False),
        ("02:00:00:00:00:01", "02:00:00:00:00:01", "S1", False),
        ("02:00:00:00:00:01", None, "S1", False),  # no MAC this time: not a mismatch
        ("02:00:00:00:00:01", "02:00:00:00:00:02", "S1", True),
        ("S1", None, "S1", False),  # an entry keyed by serial
        ("S1", None, "S2", True),
        ("S1", "02:00:00:00:00:01", None, False),
    ],
)
def test_other_device(
    unique_id: str | None, mac: str | None, serial: str | None, other: bool
) -> None:
    from custom_components.denon_connect.device import other_device

    assert other_device(unique_id, replace(INFO, mac=mac, serial=serial)) is other
