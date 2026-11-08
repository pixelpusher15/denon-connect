"""Config flow: success, error recovery, duplicates, and the connection check."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from conftest import HOST, INFO
from custom_components.denon_connect.config_flow import CannotConnectError, validate
from custom_components.denon_connect.const import DOMAIN
from custom_components.denon_connect.pydenonconnect import DeviceInfoError

VALIDATE = "custom_components.denon_connect.config_flow.validate"
SETUP = "custom_components.denon_connect.async_setup_entry"


@pytest.fixture(autouse=True)
def no_setup() -> AsyncMock:
    with patch(SETUP, AsyncMock(return_value=True)) as mock:
        yield mock


async def start(hass: HomeAssistant) -> str:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {}
    return result["flow_id"]


async def test_creates_entry(hass: HomeAssistant) -> None:
    flow_id = await start(hass)
    with patch(VALIDATE, AsyncMock(return_value=INFO)):
        result = await hass.config_entries.flow.async_configure(flow_id, {CONF_HOST: f" {HOST} "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Denon Receiver"
    assert result["data"] == {CONF_HOST: HOST}
    assert result["result"].unique_id == "02:00:00:00:00:01"


@pytest.mark.parametrize(
    ("error", "reason"), [(CannotConnectError, "cannot_connect"), (RuntimeError, "unknown")]
)
async def test_recovers_after_an_error(
    hass: HomeAssistant, error: type[Exception], reason: str
) -> None:
    flow_id = await start(hass)
    with patch(VALIDATE, AsyncMock(side_effect=error)):
        result = await hass.config_entries.flow.async_configure(flow_id, {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": reason}
    with patch(VALIDATE, AsyncMock(return_value=INFO)):
        result = await hass.config_entries.flow.async_configure(flow_id, {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_already_configured_updates_host(hass: HomeAssistant) -> None:
    existing = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: "192.0.2.99"}, unique_id=INFO.mac)
    existing.add_to_hass(hass)
    flow_id = await start(hass)
    with patch(VALIDATE, AsyncMock(return_value=INFO)):
        result = await hass.config_entries.flow.async_configure(flow_id, {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert existing.data[CONF_HOST] == HOST


async def test_aborts_without_unique_id(hass: HomeAssistant) -> None:
    flow_id = await start(hass)
    anonymous = replace(INFO, mac=None, serial=None)
    with patch(VALIDATE, AsyncMock(return_value=anonymous)):
        result = await hass.config_entries.flow.async_configure(flow_id, {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_unique_id"


FETCH = "custom_components.denon_connect.config_flow.fetch_device_info"
OPEN = "custom_components.denon_connect.config_flow.asyncio.open_connection"


async def test_validate_checks_device_info_and_control_port() -> None:
    writer = MagicMock(wait_closed=AsyncMock())
    with (
        patch(FETCH, AsyncMock(return_value=INFO)),
        patch(OPEN, AsyncMock(return_value=(MagicMock(), writer))),
    ):
        assert await validate(HOST) is INFO
    writer.close.assert_called_once()


async def test_validate_fails_without_device_info() -> None:
    with (
        patch(FETCH, AsyncMock(side_effect=DeviceInfoError("no"))),
        pytest.raises(CannotConnectError),
    ):
        await validate(HOST)


async def test_validate_fails_when_control_port_is_closed() -> None:
    with (
        patch(FETCH, AsyncMock(return_value=INFO)),
        patch(OPEN, AsyncMock(side_effect=OSError("refused"))),
        pytest.raises(CannotConnectError),
    ):
        await validate(HOST)
