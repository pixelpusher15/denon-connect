"""Zone 2 as a child device: its player, its settings, and turning it on and off."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.media_player import (
    ATTR_INPUT_SOURCE,
    ATTR_INPUT_SOURCE_LIST,
    ATTR_MEDIA_VOLUME_LEVEL,
    ATTR_MEDIA_VOLUME_MUTED,
    SERVICE_SELECT_SOURCE,
)
from homeassistant.components.media_player import DOMAIN as MP
from homeassistant.components.number import ATTR_VALUE, SERVICE_SET_VALUE
from homeassistant.components.number import DOMAIN as NUMBER
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    CONF_HOST,
    SERVICE_TURN_OFF,
    SERVICE_VOLUME_DOWN,
    SERVICE_VOLUME_MUTE,
    SERVICE_VOLUME_SET,
    SERVICE_VOLUME_UP,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from conftest import HOST, INFO
from custom_components.denon_connect.const import DOMAIN
from fake_receiver import FakeReceiver

MAIN = "media_player.denon_receiver"
ZONE2 = "media_player.denon_receiver_zone_2"


@pytest.fixture
def fixture_state() -> str:
    return "zone2-on"


@pytest.fixture
async def zone_entry(hass: HomeAssistant, patch_receiver: None) -> AsyncIterator[MockConfigEntry]:
    """The receiver with Zone 2 turned on in the options."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_HOST: HOST},
        options={"zones": ["2"]},
        unique_id=INFO.unique_id,
        title="Denon Receiver",
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    yield config_entry
    if config_entry.state.recoverable:
        await hass.config_entries.async_unload(config_entry.entry_id)
        await hass.async_block_till_done()


async def call(hass: HomeAssistant, service: str, **data: object) -> None:
    await hass.services.async_call(MP, service, {ATTR_ENTITY_ID: ZONE2, **data}, blocking=True)


def zone_entities(hass: HomeAssistant, entry: MockConfigEntry) -> list[er.RegistryEntry]:
    registry = er.async_get(hass)
    prefix = f"{INFO.unique_id}_zone2_"
    return [
        entity
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        if entity.unique_id.startswith(prefix)
    ]


async def test_no_zones_unless_turned_on(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert zone_entities(hass, entry) == []
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert len(devices) == 1


async def test_zone_is_a_child_device(hass: HomeAssistant, zone_entry: MockConfigEntry) -> None:
    registry = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(registry, zone_entry.entry_id)
    parent = next(d for d in devices if (DOMAIN, INFO.unique_id) in d.identifiers)
    children = dr.async_entries_for_parent_device(registry, parent.id)
    assert len(children) == 1
    assert children[0].identifiers == {(DOMAIN, f"{INFO.unique_id}_zone2")}


async def test_unique_ids(hass: HomeAssistant, zone_entry: MockConfigEntry) -> None:
    registry = er.async_get(hass)
    # The main zone's IDs are unchanged by zones.
    assert registry.async_get_entity_id(MP, DOMAIN, f"{INFO.unique_id}_media_player") == MAIN
    assert registry.async_get_entity_id(MP, DOMAIN, f"{INFO.unique_id}_zone2_media_player") == ZONE2


async def test_zone_player_state(hass: HomeAssistant, zone_entry: MockConfigEntry) -> None:
    state = hass.states.get(ZONE2)
    assert state is not None
    assert state.state == STATE_ON
    assert state.attributes[ATTR_MEDIA_VOLUME_MUTED] is False
    assert ATTR_MEDIA_VOLUME_LEVEL in state.attributes
    assert state.attributes[ATTR_INPUT_SOURCE] in state.attributes[ATTR_INPUT_SOURCE_LIST]
    # No sound modes or now playing on a zone.
    assert "sound_mode" not in state.attributes


async def test_zone_player_commands(
    hass: HomeAssistant, zone_entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    await call(hass, SERVICE_VOLUME_MUTE, **{ATTR_MEDIA_VOLUME_MUTED: True})
    assert fake.received[-1] == "Z2MUON"
    await call(hass, SERVICE_VOLUME_SET, **{ATTR_MEDIA_VOLUME_LEVEL: 0.3})
    assert fake.received[-1] == "Z230"
    await call(hass, SERVICE_VOLUME_UP)
    assert fake.received[-1] == "Z2UP"
    await call(hass, SERVICE_VOLUME_DOWN)
    assert fake.received[-1] == "Z2DOWN"
    sources = hass.states.get(ZONE2).attributes[ATTR_INPUT_SOURCE_LIST]
    other = next(s for s in sources if s != hass.states.get(ZONE2).attributes[ATTR_INPUT_SOURCE])
    await call(hass, SERVICE_SELECT_SOURCE, **{ATTR_INPUT_SOURCE: other})
    assert fake.received[-1].startswith("Z2")
    assert hass.states.get(ZONE2).attributes[ATTR_INPUT_SOURCE] == other
    await call(hass, SERVICE_TURN_OFF)
    assert fake.received[-1] == "Z2OFF"
    assert hass.states.get(ZONE2).state == STATE_OFF
    # The main zone stays on (playing, from HEOS).
    assert hass.states.get(MAIN).state != STATE_OFF


async def test_zone_can_follow_the_main_zone(
    hass: HomeAssistant, zone_entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    assert "Main zone source" in hass.states.get(ZONE2).attributes[ATTR_INPUT_SOURCE_LIST]
    await call(hass, SERVICE_SELECT_SOURCE, **{ATTR_INPUT_SOURCE: "Main zone source"})
    assert fake.received[-1] == "Z2SOURCE"
    assert hass.states.get(ZONE2).attributes[ATTR_INPUT_SOURCE] == "Main zone source"


async def test_a_partial_fetch_keeps_the_zone(
    hass: HomeAssistant, zone_entry: MockConfigEntry
) -> None:
    # Deviceinfo.xml didn't answer this time, so the zone count is unknown.
    with patch(
        "custom_components.denon_connect.fetch_device_info",
        AsyncMock(return_value=replace(INFO, zones=None)),
    ):
        assert await hass.config_entries.async_reload(zone_entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get(ZONE2) is not None
    assert zone_entities(hass, zone_entry) != []


async def test_a_zone_the_receiver_lacks_has_no_device(
    hass: HomeAssistant, zone_entry: MockConfigEntry
) -> None:
    # Chosen while the count was unknown; the receiver now says it has one zone.
    with patch(
        "custom_components.denon_connect.fetch_device_info",
        AsyncMock(return_value=replace(INFO, zones=1)),
    ):
        assert await hass.config_entries.async_reload(zone_entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get(ZONE2) is None
    assert zone_entities(hass, zone_entry) == []
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), zone_entry.entry_id)
    assert len(devices) == 1


async def test_a_zone_that_is_off_refuses_changes(
    hass: HomeAssistant, zone_entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    await call(hass, SERVICE_TURN_OFF)
    sent = len(fake.received)
    for service, data in (
        (SERVICE_VOLUME_UP, {}),
        (SERVICE_VOLUME_SET, {ATTR_MEDIA_VOLUME_LEVEL: 0.2}),
        (SERVICE_VOLUME_MUTE, {ATTR_MEDIA_VOLUME_MUTED: True}),
        (SERVICE_SELECT_SOURCE, {ATTR_INPUT_SOURCE: "Main zone source"}),
    ):
        with pytest.raises(ServiceValidationError) as error:
            await call(hass, service, **data)
        assert error.value.translation_key == "zone_off"
    bass = next(e for e in zone_entities(hass, zone_entry) if e.unique_id.endswith("zone2_bass"))
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            NUMBER,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: bass.entity_id, ATTR_VALUE: 3},
            blocking=True,
        )
    assert len(fake.received) == sent


async def test_zone_unknown_source(hass: HomeAssistant, zone_entry: MockConfigEntry) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, SERVICE_SELECT_SOURCE, **{ATTR_INPUT_SOURCE: "Nowhere"})


async def test_zone_changes_update_only_the_zone(
    hass: HomeAssistant, zone_entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    seen = asyncio.Event()
    zone_entry.runtime_data.receiver.add_listener(
        lambda changes: seen.set() if any(c.code == "MU" for c in changes) else None
    )
    fake.change("Z2MUON")
    await asyncio.wait_for(seen.wait(), timeout=5)
    await hass.async_block_till_done()
    assert hass.states.get(ZONE2).attributes[ATTR_MEDIA_VOLUME_MUTED] is True
    assert hass.states.get(MAIN).attributes[ATTR_MEDIA_VOLUME_MUTED] is False


async def test_zone_settings(
    hass: HomeAssistant, zone_entry: MockConfigEntry, fake: FakeReceiver
) -> None:
    registry = er.async_get(hass)
    entities = {
        entity.unique_id.removeprefix(f"{INFO.unique_id}_"): entity
        for entity in zone_entities(hass, zone_entry)
    }
    assert {
        "zone2_bass",
        "zone2_treble",
        "zone2_high_pass_filter",
        "zone2_channel_setting",
        "zone2_sleep_timer",
        "zone2_auto_standby",
        "zone2_quick_select",
        "zone2_channel_level_fl",
        "zone2_channel_level_fr",
    } <= set(entities)
    # Everyday settings on, the rest one click away.
    assert entities["zone2_bass"].disabled_by is None
    assert entities["zone2_high_pass_filter"].disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert entities["zone2_quick_select"].disabled_by is er.RegistryEntryDisabler.INTEGRATION
    bass = entities["zone2_bass"].entity_id
    assert registry.async_get(bass).device_id != registry.async_get(MAIN).device_id
    assert float(hass.states.get(bass).state) == 0
    await hass.services.async_call(
        NUMBER, SERVICE_SET_VALUE, {ATTR_ENTITY_ID: bass, ATTR_VALUE: 5}, blocking=True
    )
    assert fake.received[-1] == "Z2PSBAS 55"
    assert float(hass.states.get(bass).state) == 5


async def options(hass: HomeAssistant, entry: MockConfigEntry, zones: list[str]) -> None:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"zones": zones}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def test_turning_a_zone_on_and_off(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await options(hass, entry, ["2"])
    assert entry.state is ConfigEntryState.LOADED
    assert entry.options == {"zones": ["2"]}
    assert hass.states.get(ZONE2) is not None
    assert zone_entities(hass, entry) != []

    await options(hass, entry, [])
    assert entry.state is ConfigEntryState.LOADED
    assert zone_entities(hass, entry) == []
    assert hass.states.get(ZONE2) is None
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert len(devices) == 1


async def test_options_offer_the_receivers_zones(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    schema = result["data_schema"].schema
    selector = next(value for key, value in schema.items() if key == "zones")
    # The X3700H has two zones: the main zone and Zone 2.
    assert selector.config["options"] == ["2"]


async def test_options_abort_on_a_single_zone_receiver(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    entry.runtime_data.info = replace(INFO, zones=1)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_zones"
