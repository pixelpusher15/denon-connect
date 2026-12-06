"""Config flow: manual, discovered and reconfigured receivers, and the connection check."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import SOURCE_SSDP, SOURCE_USER
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.ssdp import SsdpServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from conftest import HOST, INFO
from custom_components.denon_connect.config_flow import (
    CannotConnectError,
    NotReceiverError,
    validate,
)
from custom_components.denon_connect.const import DOMAIN
from custom_components.denon_connect.pydenonconnect import DeviceInfo, DeviceInfoError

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
        pytest.raises(NotReceiverError),
    ):
        await validate(HOST)


async def test_validate_fails_when_control_port_is_closed() -> None:
    with (
        patch(FETCH, AsyncMock(return_value=INFO)),
        patch(OPEN, AsyncMock(side_effect=OSError("refused"))),
        pytest.raises(CannotConnectError),
    ):
        await validate(HOST)


def ssdp(location: str | None = f"http://{HOST}:60006/upnp/desc/aios_device/aios_device.xml"):
    return SsdpServiceInfo(
        ssdp_usn="uuid:example::urn:schemas-denon-com:device:AiosDevice:1",
        ssdp_st="urn:schemas-denon-com:device:AiosDevice:1",
        ssdp_location=location,
        upnp={"deviceType": "urn:schemas-denon-com:device:AiosDevice:1", "manufacturer": "Denon"},
    )


READ_INFO = "custom_components.denon_connect.config_flow.read_info"
CHECK_PORT = "custom_components.denon_connect.config_flow.check_port"


async def discover(
    hass: HomeAssistant,
    location: str | None = None,
    info: DeviceInfo | Exception = INFO,
    port: Exception | None = None,
) -> dict:
    found = (
        AsyncMock(side_effect=info) if isinstance(info, Exception) else AsyncMock(return_value=info)
    )
    with patch(READ_INFO, found), patch(CHECK_PORT, AsyncMock(side_effect=port)):
        return await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_SSDP},
            data=ssdp() if location is None else ssdp(location),
        )


async def test_discovered_receiver_is_confirmed(hass: HomeAssistant) -> None:
    result = await discover(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"] == {"name": "Denon Receiver", "host": HOST}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_HOST: HOST}
    assert result["result"].unique_id == INFO.unique_id


async def test_discovery_updates_a_known_receivers_address(hass: HomeAssistant) -> None:
    existing = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: "192.0.2.99"}, unique_id=INFO.mac)
    existing.add_to_hass(hass)
    result = await discover(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert existing.data[CONF_HOST] == HOST


async def test_discovery_keeps_a_host_name(hass: HomeAssistant) -> None:
    # A name the user typed outlasts the receiver's address changing.
    existing = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: "avr.example"}, unique_id=INFO.mac)
    existing.add_to_hass(hass)
    result = await discover(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert existing.data[CONF_HOST] == "avr.example"


async def test_discovery_knows_a_receiver_set_up_by_serial(hass: HomeAssistant) -> None:
    MockConfigEntry(
        domain=DOMAIN, data={CONF_HOST: "192.0.2.99"}, unique_id=INFO.serial
    ).add_to_hass(hass)
    result = await discover(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_discovery_of_a_configured_address_checks_nothing(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, data={CONF_HOST: HOST}, unique_id=INFO.mac).add_to_hass(hass)
    check = AsyncMock(return_value=INFO)
    with patch(READ_INFO, check):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_SSDP}, data=ssdp()
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    check.assert_not_called()


async def test_discovery_aborts_on_what_isnt_a_receiver(hass: HomeAssistant) -> None:
    # HEOS speakers announce the same device type as receivers.
    result = await discover(hass, info=NotReceiverError())
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_discovery_aborts_when_the_control_port_is_closed(hass: HomeAssistant) -> None:
    result = await discover(hass, port=CannotConnectError())
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


async def test_discovery_needs_the_receivers_device_info(hass: HomeAssistant) -> None:
    # Only the UPnP file answered: a HEOS speaker, not a receiver.
    result = await discover(hass, info=replace(INFO, zones=None))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_discovery_without_an_address_aborts(hass: HomeAssistant) -> None:
    result = await discover(hass, location="")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_discovery_without_unique_id_aborts(hass: HomeAssistant) -> None:
    result = await discover(hass, info=replace(INFO, mac=None, serial=None))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_unique_id"


async def reconfigure(hass: HomeAssistant) -> tuple[MockConfigEntry, str]:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: "192.0.2.99"}, unique_id=INFO.mac)
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    return entry, result["flow_id"]


async def test_reconfigure_changes_the_address(hass: HomeAssistant) -> None:
    entry, flow_id = await reconfigure(hass)
    with patch(VALIDATE, AsyncMock(side_effect=[CannotConnectError, INFO])):
        result = await hass.config_entries.flow.async_configure(flow_id, {CONF_HOST: HOST})
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "cannot_connect"}
        result = await hass.config_entries.flow.async_configure(flow_id, {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_HOST] == HOST


async def test_reconfigure_accepts_the_same_receiver_without_its_mac(hass: HomeAssistant) -> None:
    # The entry is keyed by MAC; a fetch that found only the serial isn't a mismatch.
    entry, flow_id = await reconfigure(hass)
    with patch(VALIDATE, AsyncMock(return_value=replace(INFO, mac=None))):
        result = await hass.config_entries.flow.async_configure(flow_id, {CONF_HOST: HOST})
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_HOST] == HOST


async def test_reconfigure_refuses_another_receiver(hass: HomeAssistant) -> None:
    entry, flow_id = await reconfigure(hass)
    other = replace(INFO, mac="02:00:00:00:00:02")
    with patch(VALIDATE, AsyncMock(return_value=other)):
        result = await hass.config_entries.flow.async_configure(flow_id, {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
    assert entry.data[CONF_HOST] == "192.0.2.99"


@pytest.mark.parametrize(("error", "reason"), [(RuntimeError, "unknown")])
async def test_reconfigure_unexpected_error(
    hass: HomeAssistant, error: type[Exception], reason: str
) -> None:
    _, flow_id = await reconfigure(hass)
    with patch(VALIDATE, AsyncMock(side_effect=error)):
        result = await hass.config_entries.flow.async_configure(flow_id, {CONF_HOST: HOST})
    assert result["errors"] == {"base": reason}


async def test_reconfigure_without_unique_id_aborts(hass: HomeAssistant) -> None:
    _, flow_id = await reconfigure(hass)
    with patch(VALIDATE, AsyncMock(return_value=replace(INFO, mac=None, serial=None))):
        result = await hass.config_entries.flow.async_configure(flow_id, {CONF_HOST: HOST})
    assert result["reason"] == "no_unique_id"
