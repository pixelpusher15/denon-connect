"""Switch, select and number settings against the recorded Atmos state."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from homeassistant.components.number import ATTR_VALUE, SERVICE_SET_VALUE
from homeassistant.components.number import DOMAIN as NUMBER
from homeassistant.components.select import ATTR_OPTION, ATTR_OPTIONS, SERVICE_SELECT_OPTION
from homeassistant.components.select import DOMAIN as SELECT
from homeassistant.components.switch import DOMAIN as SWITCH
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_UNIT_OF_MEASUREMENT,
    CONF_HOST,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNKNOWN,
    EntityCategory,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from conftest import HOST, INFO
from custom_components.denon_connect.const import DOMAIN, ENABLED_SETTINGS
from fake_receiver import FakeReceiver

PREFIX = "denon_receiver"


async def call(hass: HomeAssistant, domain: str, service: str, entity_id: str, **data: Any) -> None:
    await hass.services.async_call(
        domain, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


async def test_everyday_settings_enabled_and_categorized(
    hass: HomeAssistant, entry: MockConfigEntry, entity_registry: er.EntityRegistry
) -> None:
    entries = er.async_entries_for_config_entry(entity_registry, entry.entry_id)
    settings = [e for e in entries if e.domain in (SWITCH, SELECT, NUMBER)]
    # 73 receiver settings and the sound mode group.
    assert len(settings) == 74
    assert all(e.entity_category is EntityCategory.CONFIG for e in settings)
    enabled = {
        e.unique_id.removeprefix(f"{INFO.unique_id}_") for e in settings if not e.disabled_by
    }
    # Subwoofers 3 and 4 exist only on FY23 models.
    absent = {"subwoofer_3_level", "subwoofer_4_level"}
    main_zone = {key for key in ENABLED_SETTINGS if not key.startswith(("zone2_", "zone3_"))}
    assert enabled == (main_zone - absent) | {"sound_mode_group"}
    assert len(enabled) <= 26  # docs/ENTITIES.md T1 budget


async def test_values_from_recording(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert hass.states.get(f"switch.{PREFIX}_dynamic_eq").state == STATE_ON
    assert hass.states.get(f"switch.{PREFIX}_cinema_eq").state == STATE_OFF
    assert hass.states.get(f"select.{PREFIX}_multeq").state == "off"
    delay = hass.states.get(f"number.{PREFIX}_audio_delay")
    # Home Assistant writes number states as floats, so "44.0" rather than "44".
    assert float(delay.state) == 44
    assert delay.attributes[ATTR_UNIT_OF_MEASUREMENT] == "ms"
    assert float(hass.states.get(f"number.{PREFIX}_lfe").state) == 0


async def test_quick_select_uses_receiver_names(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    state = hass.states.get(f"select.{PREFIX}_quick_select")
    assert state.state == STATE_UNKNOWN
    assert state.attributes[ATTR_OPTIONS] == [f"Quick Select {n}" for n in range(1, 5)]


async def test_turn_on_switch(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    await call(hass, SWITCH, SERVICE_TURN_ON, f"switch.{PREFIX}_cinema_eq")
    assert fake.received[-1] == "PSCINEMA EQ.ON"
    assert hass.states.get(f"switch.{PREFIX}_cinema_eq").state == STATE_ON


async def test_select_option(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    entity_id = f"select.{PREFIX}_multeq"
    await call(hass, SELECT, SERVICE_SELECT_OPTION, entity_id, **{ATTR_OPTION: "audyssey"})
    assert fake.received[-1] == "PSMULTEQ:AUDYSSEY"
    assert hass.states.get(entity_id).state == "audyssey"


async def test_set_number(hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver) -> None:
    entity_id = f"number.{PREFIX}_audio_delay"
    await call(hass, NUMBER, SERVICE_SET_VALUE, entity_id, **{ATTR_VALUE: 250})
    assert fake.received[-1] == "PSDELAY 250"
    assert float(hass.states.get(entity_id).state) == 250


async def test_state_rule_explains_and_sends_nothing(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    sent = len(fake.received)
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, NUMBER, SERVICE_SET_VALUE, f"number.{PREFIX}_bass", **{ATTR_VALUE: 2})
    assert error.value.translation_key == "tone_control_off"
    assert len(fake.received) == sent


async def test_direct_mode_explains_and_sends_nothing(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    direct = asyncio.Event()
    entry.runtime_data.receiver.add_listener(
        lambda changes: direct.set() if any(c.code == "MS" for c in changes) else None
    )
    fake.push("MSDIRECT")
    await asyncio.wait_for(direct.wait(), timeout=5)
    # The mode change starts a re-read; the setter waits for it before refusing.
    await entry.runtime_data.receiver.wait_refreshed()
    sent = len(fake.received)
    with pytest.raises(ServiceValidationError) as error:
        await call(
            hass, NUMBER, SERVICE_SET_VALUE, f"number.{PREFIX}_audio_delay", **{ATTR_VALUE: 50}
        )
    assert error.value.translation_key == "direct_mode"
    assert len(fake.received) == sent


async def test_ignored_setting_gives_likely_reason(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    # Loudness management needs a Dolby signal, which the integration can't see.
    fake.ignored.add("PSLOM ON")
    with pytest.raises(HomeAssistantError) as error:
        await call(hass, SWITCH, SERVICE_TURN_ON, f"switch.{PREFIX}_loudness_management")
    # The command went out and the receiver ignored it: not a validation error.
    assert not isinstance(error.value, ServiceValidationError)
    assert error.value.translation_key == "needs_dolby_signal"
    assert error.value.translation_placeholders == {"command": "PSLOM ON"}


async def test_audyssey_settings_need_multeq(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    # The recording has MultEQ Off, which disables Dynamic Volume (owner's manual).
    sent = len(fake.received)
    with pytest.raises(ServiceValidationError) as error:
        await call(
            hass,
            SELECT,
            SERVICE_SELECT_OPTION,
            f"select.{PREFIX}_dynamic_volume",
            **{ATTR_OPTION: "heavy"},
        )
    assert error.value.translation_key == "multeq_off"
    assert len(fake.received) == sent


async def test_ignored_setting_without_known_reason(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    fake.ignored.add("DIM DIM")
    with pytest.raises(HomeAssistantError) as error:
        await call(
            hass, SELECT, SERVICE_SELECT_OPTION, f"select.{PREFIX}_dimmer", **{ATTR_OPTION: "dim"}
        )
    assert error.value.translation_key == "not_confirmed"


@pytest.fixture
async def entry_with_sw2_seen(
    hass: HomeAssistant, patch_receiver: None, entity_registry: er.EntityRegistry
) -> AsyncIterator[MockConfigEntry]:
    """Preset 2 is active, but Subwoofer 2 was seen on preset 1 before."""
    config_entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_HOST: HOST}, unique_id=INFO.unique_id, title="Denon Receiver"
    )
    config_entry.add_to_hass(hass)
    entity_registry.async_get_or_create(
        NUMBER,
        DOMAIN,
        f"{INFO.unique_id}_channel_level_sw2",
        config_entry=config_entry,
        suggested_object_id=f"{PREFIX}_subwoofer_2_trim",
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    yield config_entry
    await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize("fixture_state", ["preset2-pcm-multich"])
async def test_channel_kept_across_presets(
    hass: HomeAssistant, entry_with_sw2_seen: MockConfigEntry
) -> None:
    state = hass.states.get(f"number.{PREFIX}_subwoofer_2_trim")
    assert state is not None
    assert state.state == STATE_UNKNOWN
    assert state.attributes["friendly_name"].endswith("Subwoofer 2 trim")


@pytest.fixture
async def entry_with_picture_seen(
    hass: HomeAssistant, patch_receiver: None, entity_registry: er.EntityRegistry
) -> AsyncIterator[MockConfigEntry]:
    """The receiver doesn't answer the picture mode query now, but did before."""
    config_entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_HOST: HOST}, unique_id=INFO.unique_id, title="Denon Receiver"
    )
    config_entry.add_to_hass(hass)
    entity_registry.async_get_or_create(
        SELECT,
        DOMAIN,
        f"{INFO.unique_id}_picture_mode",
        config_entry=config_entry,
        suggested_object_id=f"{PREFIX}_picture_mode",
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    yield config_entry
    await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize("fixture_state", ["zone2-on"])
async def test_setting_kept_when_unanswered(
    hass: HomeAssistant, entry_with_picture_seen: MockConfigEntry
) -> None:
    state = hass.states.get(f"select.{PREFIX}_picture_mode")
    assert state is not None
    assert state.state == STATE_UNKNOWN


@pytest.mark.parametrize("fixture_state", ["zone2-on"])
async def test_setting_added_when_it_first_appears(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    fake: FakeReceiver,
    entity_registry: er.EntityRegistry,
) -> None:
    unique_id = f"{INFO.unique_id}_picture_mode"
    assert entity_registry.async_get_entity_id(SELECT, DOMAIN, unique_id) is None
    seen = asyncio.Event()
    entry.runtime_data.receiver.add_listener(
        lambda changes: seen.set() if any(c.code == "PV" for c in changes) else None
    )
    fake.push("PVOFF")
    await asyncio.wait_for(seen.wait(), timeout=5)
    await hass.async_block_till_done()
    entity_id = entity_registry.async_get_entity_id(SELECT, DOMAIN, unique_id)
    assert entity_id is not None
    # Picture mode isn't an everyday setting, so it arrives disabled.
    assert entity_registry.async_get(entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_choosing_the_current_option_is_not_an_error(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    # The receiver doesn't echo a value it already has; that isn't a failure.
    entity_id = f"select.{PREFIX}_dimmer"
    current = hass.states.get(entity_id).state
    sent = len(fake.received)
    await call(hass, SELECT, SERVICE_SELECT_OPTION, entity_id, **{ATTR_OPTION: current})
    assert len(fake.received) == sent
    assert hass.states.get(entity_id).state == current


async def test_off_step_value_is_a_translated_error(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    sent = len(fake.received)
    with pytest.raises(ServiceValidationError) as error:
        await call(
            hass, NUMBER, SERVICE_SET_VALUE, f"number.{PREFIX}_audio_delay", **{ATTR_VALUE: 250.5}
        )
    assert error.value.translation_key == "invalid_value"
    assert len(fake.received) == sent


async def test_turn_off_switch_already_off_sends_nothing(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    sent = len(fake.received)
    await call(hass, SWITCH, "turn_off", f"switch.{PREFIX}_cinema_eq")
    assert len(fake.received) == sent


async def test_speaker_preset_switch_reads_everything_again(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    entity_id = f"select.{PREFIX}_speaker_preset"
    assert hass.states.get(entity_id).state == "preset_1"
    before = fake.received.count("SSLEV ?")
    await call(hass, SELECT, SERVICE_SELECT_OPTION, entity_id, **{ATTR_OPTION: "preset_2"})
    assert "SPPR 2" in fake.received
    assert fake.received.count("SSLEV ?") == before + 1
    assert hass.states.get(entity_id).state == "preset_2"


async def test_center_level_keeps_half_steps(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    entity_id = f"number.{PREFIX}_center_level"
    assert float(hass.states.get(entity_id).state) == 7.0  # PSCLV 57
    await call(hass, NUMBER, SERVICE_SET_VALUE, entity_id, **{ATTR_VALUE: 7.5})
    assert fake.received[-1] == "PSCLV 575"
    assert float(hass.states.get(f"number.{PREFIX}_subwoofer_2_level").state) == 5.5


async def test_sound_mode_group(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    entity_id = f"select.{PREFIX}_sound_mode_group"
    state = hass.states.get(entity_id)
    assert state.state == "movie"
    assert state.attributes[ATTR_OPTIONS] == ["movie", "music", "game", "pure"]
    await call(hass, SELECT, SERVICE_SELECT_OPTION, entity_id, **{ATTR_OPTION: "music"})
    assert "MSMUSIC" in fake.received
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "music"
