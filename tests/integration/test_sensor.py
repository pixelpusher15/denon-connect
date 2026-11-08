"""Signal sensors, playing and in standby."""

from __future__ import annotations

import pytest
from homeassistant.const import STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

SENSORS = {
    "sensor.denon_receiver_decoder": "Dolby Atmos - TrueHD",
    "sensor.denon_receiver_mode_info": "Dolby Atmos",
    "sensor.denon_receiver_sample_rate": "48 kHz",
    "sensor.denon_receiver_audio_format": "Atmos",
    "sensor.denon_receiver_sound_mode": "DOLBY ATMOS",
}


async def test_values_while_playing_atmos(
    hass: HomeAssistant, entry: MockConfigEntry, entity_registry: er.EntityRegistry
) -> None:
    for entity_id, value in SENSORS.items():
        state = hass.states.get(entity_id)
        assert state is not None, entity_id
        assert state.state == value, entity_id
        registered = entity_registry.async_get(entity_id)
        assert registered is not None
        assert registered.entity_category is EntityCategory.DIAGNOSTIC
        assert registered.disabled_by is None


@pytest.mark.parametrize("fixture_state", ["standby"])
async def test_no_signal_is_unknown(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    for entity_id in (
        "sensor.denon_receiver_decoder",
        "sensor.denon_receiver_sample_rate",
        "sensor.denon_receiver_audio_format",
    ):
        assert hass.states.get(entity_id).state == STATE_UNKNOWN, entity_id
    # Settings stay readable in standby; the player shows off, not unavailable.
    assert hass.states.get("media_player.denon_receiver").state == "off"


@pytest.mark.parametrize("fixture_state", ["pcm-multich"])
async def test_sample_rate_with_decimal(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert hass.states.get("sensor.denon_receiver_sample_rate").state == "44.1 kHz"
    assert hass.states.get("sensor.denon_receiver_audio_format").state == "3/2/.1"
