"""Setup, unload, and retrying when the receiver isn't reachable."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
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
