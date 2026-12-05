"""Now playing and transport through HEOS, on the network input."""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.components.media_player import (
    ATTR_MEDIA_ALBUM_NAME,
    ATTR_MEDIA_ARTIST,
    ATTR_MEDIA_DURATION,
    ATTR_MEDIA_POSITION,
    ATTR_MEDIA_REPEAT,
    ATTR_MEDIA_SHUFFLE,
    ATTR_MEDIA_TITLE,
    MediaPlayerEntityFeature,
    RepeatMode,
)
from homeassistant.components.media_player import (
    DOMAIN as MP,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    SERVICE_MEDIA_NEXT_TRACK,
    SERVICE_MEDIA_PAUSE,
    SERVICE_MEDIA_PLAY,
    SERVICE_MEDIA_PREVIOUS_TRACK,
    SERVICE_MEDIA_STOP,
    SERVICE_REPEAT_SET,
    SERVICE_SHUFFLE_SET,
    STATE_IDLE,
    STATE_ON,
    STATE_PAUSED,
    STATE_PLAYING,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from fake_heos import PID, FakeHeos
from fake_receiver import FakeReceiver

ENTITY = "media_player.denon_receiver"


@pytest.fixture
def fixture_state() -> str:
    """Spotify Connect on the network input."""
    return "heos-spotify"


async def call(hass: HomeAssistant, service: str, **data: object) -> None:
    await hass.services.async_call(MP, service, {ATTR_ENTITY_ID: ENTITY, **data}, blocking=True)


async def until(hass: HomeAssistant, check: object) -> None:
    """Wait for a HEOS update to reach the entity."""
    for _ in range(50):
        await hass.async_block_till_done()
        if check():  # type: ignore[operator]
            return
        await asyncio.sleep(0.05)
    raise AssertionError("no update")


@pytest.fixture
async def playing(hass: HomeAssistant, entry: MockConfigEntry) -> MockConfigEntry:
    await until(hass, lambda: hass.states.get(ENTITY).state == STATE_PLAYING)
    return entry


async def test_now_playing_from_heos(hass: HomeAssistant, playing: MockConfigEntry) -> None:
    state = hass.states.get(ENTITY)
    assert state.attributes[ATTR_MEDIA_TITLE] == "Test Song"
    assert state.attributes[ATTR_MEDIA_ARTIST] == "Test Artist"
    assert state.attributes[ATTR_MEDIA_ALBUM_NAME] == "Test Album"
    assert state.attributes[ATTR_MEDIA_SHUFFLE] is False
    assert state.attributes[ATTR_MEDIA_REPEAT] == RepeatMode.OFF
    features = MediaPlayerEntityFeature(state.attributes[ATTR_SUPPORTED_FEATURES])
    assert MediaPlayerEntityFeature.PAUSE in features
    assert MediaPlayerEntityFeature.NEXT_TRACK in features


async def test_progress_and_play_state_follow_events(
    hass: HomeAssistant, playing: MockConfigEntry, fake_heos: FakeHeos
) -> None:
    fake_heos.event("player_now_playing_progress", pid=PID, cur_pos=30000, duration=200000)
    await until(hass, lambda: hass.states.get(ENTITY).attributes.get(ATTR_MEDIA_POSITION) == 30)
    assert hass.states.get(ENTITY).attributes[ATTR_MEDIA_DURATION] == 200
    fake_heos.event("player_state_changed", pid=PID, state="stop")
    await until(hass, lambda: hass.states.get(ENTITY).state == STATE_IDLE)


@pytest.mark.parametrize(
    ("service", "data", "sent"),
    [
        (SERVICE_MEDIA_PAUSE, {}, "player/set_play_state?pid=101&state=pause"),
        (SERVICE_MEDIA_PLAY, {}, "player/set_play_state?pid=101&state=play"),
        (SERVICE_MEDIA_STOP, {}, "player/set_play_state?pid=101&state=stop"),
        (SERVICE_MEDIA_NEXT_TRACK, {}, "player/play_next?pid=101"),
        (SERVICE_MEDIA_PREVIOUS_TRACK, {}, "player/play_previous?pid=101"),
        (SERVICE_SHUFFLE_SET, {ATTR_MEDIA_SHUFFLE: True}, "repeat=off&shuffle=on"),
        (SERVICE_REPEAT_SET, {ATTR_MEDIA_REPEAT: RepeatMode.ALL}, "repeat=on_all&shuffle=off"),
    ],
)
async def test_transport_goes_to_heos(
    hass: HomeAssistant,
    playing: MockConfigEntry,
    fake_heos: FakeHeos,
    service: str,
    data: dict[str, object],
    sent: str,
) -> None:
    await call(hass, service, **data)
    assert any(sent in line for line in fake_heos.received)


async def test_pause_shows_paused(
    hass: HomeAssistant, playing: MockConfigEntry, fake_heos: FakeHeos
) -> None:
    await call(hass, SERVICE_MEDIA_PAUSE)
    await until(hass, lambda: hass.states.get(ENTITY).state == STATE_PAUSED)


async def test_a_refused_command_says_so(
    hass: HomeAssistant, playing: MockConfigEntry, fake_heos: FakeHeos
) -> None:
    fake_heos.fail("player/play_next", 17, "Reached skip limit")
    with pytest.raises(HomeAssistantError) as error:
        await call(hass, SERVICE_MEDIA_NEXT_TRACK)
    assert error.value.translation_key == "heos_refused"


async def test_heos_unreachable_leaves_the_player_working(
    hass: HomeAssistant, playing: MockConfigEntry, fake_heos: FakeHeos
) -> None:
    await fake_heos.stop()
    await until(hass, lambda: hass.states.get(ENTITY).state == STATE_ON)
    state = hass.states.get(ENTITY)
    assert ATTR_MEDIA_TITLE not in state.attributes
    features = MediaPlayerEntityFeature(state.attributes[ATTR_SUPPORTED_FEATURES])
    assert MediaPlayerEntityFeature.PLAY not in features
    with pytest.raises(HomeAssistantError):
        await call(hass, SERVICE_MEDIA_PLAY)


async def test_another_input_hides_the_stale_track(
    hass: HomeAssistant, playing: MockConfigEntry, fake: FakeReceiver
) -> None:
    fake.change("SIGAME")
    await until(hass, lambda: hass.states.get(ENTITY).state == STATE_ON)
    state = hass.states.get(ENTITY)
    assert ATTR_MEDIA_TITLE not in state.attributes
    features = MediaPlayerEntityFeature(state.attributes[ATTR_SUPPORTED_FEATURES])
    assert MediaPlayerEntityFeature.PAUSE not in features
