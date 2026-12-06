"""The send_command and resync actions, and the buttons."""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.components.button import DOMAIN as BUTTON
from homeassistant.components.button import SERVICE_PRESS
from homeassistant.const import ATTR_ENTITY_ID, CONF_HOST
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockUser

from conftest import HOST
from custom_components.denon_connect.const import DOMAIN
from fake_receiver import FakeReceiver


async def send(hass: HomeAssistant, entry: MockConfigEntry, **data: object) -> object:
    return await hass.services.async_call(
        DOMAIN,
        "send_command",
        {"config_entry_id": entry.entry_id, **data},
        blocking=True,
        return_response=True,
    )


async def test_send_command_returns_the_reply(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await send(hass, entry, command="PSDELAY ?", wait_for="PSDELAY")
    assert result == {"lines": ["PSDELAY 044"]}


async def test_send_command_without_waiting(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    await hass.services.async_call(
        DOMAIN,
        "send_command",
        {"config_entry_id": entry.entry_id, "command": "PSDELAY 050"},
        blocking=True,
    )
    # The action returns once the line is written; the fake reads it a moment later.
    for _ in range(50):
        if "PSDELAY 050" in fake.received:
            break
        await asyncio.sleep(0.02)
    assert "PSDELAY 050" in fake.received


async def test_send_command_refuses_a_line_the_protocol_cant_carry(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    with pytest.raises(ServiceValidationError):
        await send(hass, entry, command="MUON\rPWOFF")


async def test_send_command_with_no_reply(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    with pytest.raises(HomeAssistantError) as error:
        await send(hass, entry, command="PSDIL ?", wait_for="PSDIL", timeout=0.2)
    assert error.value.translation_key == "no_reply"


async def test_send_command_needs_an_admin(
    hass: HomeAssistant, entry: MockConfigEntry, hass_read_only_user: MockUser
) -> None:
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            "send_command",
            {"config_entry_id": entry.entry_id, "command": "MV?"},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )


async def test_unknown_and_unloaded_entries(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "resync", {"config_entry_id": "nope"}, blocking=True)
    other = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: HOST}, unique_id="other")
    other.add_to_hass(hass)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "resync", {"config_entry_id": other.entry_id}, blocking=True
        )


async def test_resync_queries_everything(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    before = fake.received.count("MNMEN?")
    await hass.services.async_call(
        DOMAIN, "resync", {"config_entry_id": entry.entry_id}, blocking=True
    )
    assert fake.received.count("MNMEN?") == before + 1


async def test_resync_while_disconnected(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    await entry.runtime_data.receiver.close()
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN, "resync", {"config_entry_id": entry.entry_id}, blocking=True
        )


@pytest.mark.parametrize(
    ("button", "sent"),
    [
        ("next_sound_mode", "MSRIGHT"),
        ("previous_sound_mode", "MSLEFT"),
        ("read_all_settings_again", "MNMEN?"),
    ],
)
async def test_buttons(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver, button: str, sent: str
) -> None:
    before = fake.received.count(sent)
    await hass.services.async_call(
        BUTTON, SERVICE_PRESS, {ATTR_ENTITY_ID: f"button.denon_receiver_{button}"}, blocking=True
    )
    assert fake.received.count(sent) == before + 1
