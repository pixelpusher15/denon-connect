"""The main zone media player against the recorded Atmos state."""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.components.media_player import (
    ATTR_INPUT_SOURCE,
    ATTR_INPUT_SOURCE_LIST,
    ATTR_MEDIA_VOLUME_LEVEL,
    ATTR_MEDIA_VOLUME_MUTED,
    ATTR_SOUND_MODE,
    ATTR_SOUND_MODE_LIST,
    SERVICE_SELECT_SOUND_MODE,
    SERVICE_SELECT_SOURCE,
)
from homeassistant.components.media_player import (
    DATA_COMPONENT as MP_COMPONENT,
)
from homeassistant.components.media_player import (
    DOMAIN as MP,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_VOLUME_DOWN,
    SERVICE_VOLUME_MUTE,
    SERVICE_VOLUME_SET,
    SERVICE_VOLUME_UP,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from fake_receiver import FakeReceiver

ENTITY = "media_player.denon_receiver"


async def call(hass: HomeAssistant, service: str, **data: object) -> None:
    await hass.services.async_call(MP, service, {ATTR_ENTITY_ID: ENTITY, **data}, blocking=True)


async def test_state_from_recording(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    state = hass.states.get(ENTITY)
    assert state is not None
    assert state.state == STATE_ON
    assert state.attributes[ATTR_MEDIA_VOLUME_LEVEL] == pytest.approx(26 / 100)
    assert state.attributes[ATTR_MEDIA_VOLUME_MUTED] is False
    assert state.attributes[ATTR_INPUT_SOURCE] == "Renamed SAT/CBL"
    sources = state.attributes[ATTR_INPUT_SOURCE_LIST]
    assert "HEOS Music" in sources
    assert "Bluetooth" in sources
    # CD, Phono and Tuner are hidden on the receiver (SSSOD ... DEL).
    assert "CD (Audio In)" not in sources
    assert "Phono" not in sources
    assert state.attributes["sound_mode_raw"] == "DOLBY ATMOS"


async def test_mute(hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver) -> None:
    await call(hass, SERVICE_VOLUME_MUTE, is_volume_muted=True)
    assert fake.received[-1] == "MUON"
    assert hass.states.get(ENTITY).attributes[ATTR_MEDIA_VOLUME_MUTED] is True


async def test_volume_set_keeps_half_steps(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    await call(hass, SERVICE_VOLUME_SET, volume_level=49.5 / 100)
    assert fake.received[-1] == "MV495"
    assert hass.states.get(ENTITY).attributes[ATTR_MEDIA_VOLUME_LEVEL] == pytest.approx(49.5 / 100)


async def test_volume_steps(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    await call(hass, SERVICE_VOLUME_UP)
    assert fake.received[-1] == "MVUP"
    assert hass.states.get(ENTITY).attributes[ATTR_MEDIA_VOLUME_LEVEL] == pytest.approx(26.5 / 100)
    await call(hass, SERVICE_VOLUME_DOWN)
    assert fake.received[-1] == "MVDOWN"


async def test_select_source(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    await call(hass, SERVICE_SELECT_SOURCE, source="HEOS Music")
    assert fake.received[-1] == "SINET"
    assert hass.states.get(ENTITY).attributes[ATTR_INPUT_SOURCE] == "HEOS Music"


async def test_unknown_source(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, SERVICE_SELECT_SOURCE, source="Laserdisc")


async def test_turn_off(hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver) -> None:
    await call(hass, SERVICE_TURN_OFF)
    assert fake.received[-1] == "ZMOFF"
    assert hass.states.get(ENTITY).state == STATE_OFF


async def test_ignored_command_raises(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    fake.ignored.add("MUON")
    with pytest.raises(HomeAssistantError, match="didn't confirm"):
        await call(hass, SERVICE_VOLUME_MUTE, is_volume_muted=True)


async def test_unavailable_only_while_disconnected(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    await fake.drop()
    await asyncio.sleep(0.2)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == STATE_UNAVAILABLE
    await asyncio.wait_for(entry.runtime_data.receiver.synced.wait(), timeout=10)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == STATE_ON


async def test_changes_from_the_receiver_update_the_player(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    # Someone turns the volume up on the remote.
    seen = asyncio.Event()
    entry.runtime_data.receiver.add_listener(
        lambda changes: seen.set() if any(c.code == "MV" for c in changes) else None
    )
    fake.push("MV30")
    await asyncio.wait_for(seen.wait(), timeout=5)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes[ATTR_MEDIA_VOLUME_LEVEL] == pytest.approx(0.30)


async def test_turn_on_when_already_on_sends_nothing(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    sent = len(fake.received)
    await hass.services.async_call("media_player", "turn_on", {"entity_id": ENTITY}, blocking=True)
    assert len(fake.received) == sent


async def test_command_while_disconnected_says_so(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    from unittest.mock import patch

    from custom_components.denon_connect.pydenonconnect import NotConnectedError

    receiver = entry.runtime_data.receiver
    with (
        patch.object(receiver, "set_mute", side_effect=NotConnectedError("down")),
        pytest.raises(HomeAssistantError) as error,
    ):
        await call(hass, SERVICE_VOLUME_MUTE, is_volume_muted=True)
    assert error.value.translation_key == "not_connected"


async def test_sound_modes_from_the_receivers_list(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    state = hass.states.get(ENTITY)
    assert state.attributes[ATTR_SOUND_MODE] == "Dolby Atmos/DSur"
    # Modes with a known command, plus the selected one so it always shows.
    assert state.attributes[ATTR_SOUND_MODE_LIST] == [
        "Stereo",
        "Dolby Atmos/DSur",
        "Multi Ch Stereo",
        "Mono Movie",
        "Virtual",
    ]


async def test_select_sound_mode(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    await call(hass, SERVICE_SELECT_SOUND_MODE, sound_mode="Stereo")
    assert "MSSTEREO" in fake.received
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert state.attributes[ATTR_SOUND_MODE] == "Stereo"
    assert state.attributes["sound_mode_raw"] == "STEREO"


async def test_a_mode_with_no_known_command_says_so(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    # Home Assistant may refuse a mode outside the list itself; either way
    # nothing is sent and the error is a validation error.
    sent = len(fake.received)
    for mode in ("Dolby Audio - Dolby TrueHD", "Rock Arena"):
        with pytest.raises(ServiceValidationError):
            await call(hass, SERVICE_SELECT_SOUND_MODE, sound_mode=mode)
    assert len(fake.received) == sent


async def test_sound_mode_errors_are_translated(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    player = hass.data[MP_COMPONENT].get_entity(ENTITY)
    with pytest.raises(ServiceValidationError) as error:
        await player.async_select_sound_mode("Dolby Audio - Dolby TrueHD")
    assert error.value.translation_key == "no_sound_mode_command"
    with pytest.raises(ServiceValidationError) as error:
        await player.async_select_sound_mode("Rock Arena")
    assert error.value.translation_key == "sound_mode_not_offered"
