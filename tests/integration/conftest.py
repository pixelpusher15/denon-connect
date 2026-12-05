"""Fixtures for the Home Assistant integration tests.

The receiver is the replaying fake from tests/lib, on localhost. The HTTP
device info is parsed from the same recording.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.denon_connect.const import DOMAIN
from custom_components.denon_connect.pydenonconnect import Receiver, parse_device_info
from custom_components.denon_connect.pydenonconnect.heos import HeosClient
from fake_heos import FakeHeos
from fake_receiver import FakeReceiver

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "x3700h"
HOST = "192.0.2.10"


def device_info(state: str = "atmos") -> Any:
    folder = FIXTURES / state
    return parse_device_info(
        (folder / "deviceinfo.xml").read_bytes(), (folder / "aios_device.xml").read_bytes()
    )


INFO = device_info()


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load custom_components/denon_connect."""


@pytest.fixture(autouse=True)
def fast_spacing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop the 50 ms minimum between commands; the fake doesn't need it."""
    connection = "custom_components.denon_connect.pydenonconnect.connection"
    monkeypatch.setattr(f"{connection}.MIN_SPACING", 0.0)
    monkeypatch.setattr(f"{connection}.POWER_ON_WAIT", 0.05)
    # Nor the hold after power-on.
    client = "custom_components.denon_connect.pydenonconnect.client"
    monkeypatch.setattr(f"{client}.POWER_ON_SETTLE", 0.05)
    monkeypatch.setattr(f"{client}.POWER_ON_TIMEOUT", 0.05)


@pytest.fixture
def fixture_state() -> str:
    """The recorded state the fake receiver replays. Override per test module."""
    return "atmos"


@pytest.fixture
async def fake(socket_enabled: None, fixture_state: str) -> AsyncIterator[FakeReceiver]:
    receiver = FakeReceiver(fixture_state)
    await receiver.start()
    yield receiver
    await receiver.stop()


@pytest.fixture
async def fake_heos(socket_enabled: None) -> AsyncIterator[FakeHeos]:
    """The receiver's HEOS CLI, playing a song."""
    server = FakeHeos()
    await server.start()
    yield server
    await server.stop()


@pytest.fixture
def patch_receiver(fake: FakeReceiver, fake_heos: FakeHeos) -> Iterator[None]:
    """Point the integration at the fake receiver, its HEOS CLI and its device info."""

    def factory(host: str, **_: Any) -> Receiver:
        return Receiver("127.0.0.1", fake.port, command_timeout=0.5)

    def heos_factory(host: str, **kwargs: Any) -> HeosClient:
        return HeosClient("127.0.0.1", port=fake_heos.port, command_timeout=1.0, **kwargs)

    with (
        patch("custom_components.denon_connect.Receiver", factory),
        patch("custom_components.denon_connect.HeosClient", heos_factory),
        patch(
            "custom_components.denon_connect.fetch_device_info",
            AsyncMock(return_value=INFO),
        ),
    ):
        yield


@pytest.fixture
async def entry(hass: HomeAssistant, patch_receiver: None) -> AsyncIterator[MockConfigEntry]:
    config_entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_HOST: HOST}, unique_id=INFO.unique_id, title="Denon Receiver"
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    yield config_entry
    if config_entry.state.recoverable:
        await hass.config_entries.async_unload(config_entry.entry_id)
        await hass.async_block_till_done()
