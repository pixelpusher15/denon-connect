"""The HEOS CLI client against a fake CLI: start-up, events, transport and reconnects."""

from __future__ import annotations

import asyncio
import gc
import json
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest

from fake_heos import PID, SERIAL, FakeHeos, player
from pydenonconnect import heos
from pydenonconnect.heos import (
    HEOS_PORT,
    HeosClient,
    HeosError,
    HeosNotConnectedError,
    NowPlaying,
    build_command,
    decode,
    encode,
    parse_message,
)

REGISTER_ON = "heos://system/register_for_change_events?enable=on"


@pytest.fixture(autouse=True)
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(heos, "BACKOFF_START", 0.01)
    monkeypatch.setattr(heos, "BACKOFF_MAX", 0.05)
    monkeypatch.setattr(heos, "PLAYERS_RETRY_DELAY", 0.01)


@pytest.fixture
async def fake() -> AsyncIterator[FakeHeos]:
    server = FakeHeos()
    await server.start()
    yield server
    await server.stop()


@pytest.fixture
async def client(fake: FakeHeos) -> AsyncIterator[HeosClient]:
    heos_client = HeosClient("127.0.0.1", serial=SERIAL, port=fake.port, command_timeout=0.5)
    heos_client.start()
    await until(lambda: heos_client.available and REGISTER_ON in fake.received)
    yield heos_client
    await heos_client.close()


async def until(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    """Wait for a condition on the client or the fake. Polling keeps the tests simple."""
    async with asyncio.timeout(timeout):
        while not predicate():  # noqa: ASYNC110
            await asyncio.sleep(0.005)


async def settle() -> None:
    """Give lines in flight time to arrive."""
    await asyncio.sleep(0.05)


def counter(client: HeosClient) -> list[bool]:
    """Record `available` at each listener call."""
    calls: list[bool] = []
    client.add_listener(lambda: calls.append(client.available))
    return calls


def reply(command: str, message: str, result: str = "success", payload: Any = None) -> bytes:
    data: dict[str, Any] = {"heos": {"command": command, "result": result, "message": message}}
    if payload is not None:
        data["payload"] = payload
    return json.dumps(data).encode() + b"\r\n"


# Encoding.


def test_values_are_encoded_and_decoded_as_the_spec_says() -> None:
    assert encode("a&b=c%d") == "a%26b%3Dc%25d"
    assert decode("a%26b%3dc%25d") == "a&b=c%d"
    # Only the three characters the spec encodes are decoded.
    assert decode("a%20b%2526") == "a%20b%26"
    assert parse_message("pid=1&&repeat=on_all&flag&text=Rock %26 Roll") == {
        "pid": "1",
        "repeat": "on_all",
        "flag": "",
        "text": "Rock & Roll",
    }
    assert parse_message("") == {}


def test_commands_are_built_and_refused_when_they_cannot_be_sent() -> None:
    assert build_command("system/heart_beat") == "heos://system/heart_beat"
    assert build_command("player/set_play_state", {"pid": 1, "state": "a=b"}) == (
        "heos://player/set_play_state?pid=1&state=a%3Db"
    )
    with pytest.raises(ValueError):
        build_command("player/set_play_state", {"pid": 1, "state": "play\r\nheos://x"})
    assert HEOS_PORT == 1255


def test_heos_error_carries_its_details() -> None:
    error = HeosError("Reached skip limit", command="player/play_next", eid=17)
    assert (error.eid, error.text, error.command) == (17, "Reached skip limit", "player/play_next")
    assert "player/play_next" in str(error) and "17" in str(error)
    not_connected = HeosNotConnectedError("no connection")
    assert isinstance(not_connected, HeosError) and not_connected.eid is None


# Start-up and the player id.


async def test_start_up_reads_the_player_then_registers_for_events(
    client: HeosClient, fake: FakeHeos
) -> None:
    assert fake.commands == [
        "system/register_for_change_events",
        "player/get_players",
        "player/get_play_state",
        "player/get_now_playing_media",
        "player/get_play_mode",
        "system/register_for_change_events",
    ]
    assert fake.received[0] == "heos://system/register_for_change_events?enable=off"
    assert fake.received[-1] == REGISTER_ON
    assert client.pid == PID
    assert client.now_playing == NowPlaying(
        state="play",
        media_type="song",
        title="Test Song",
        artist="Test Artist",
        album="Test Album",
        image_url="http://127.0.0.1/art.jpg",
        source_id=1024,
        repeat="off",
        shuffle=False,
    )


async def start(fake: FakeHeos, serial: str | None = None) -> HeosClient:
    client = HeosClient("127.0.0.1", serial=serial, port=fake.port, command_timeout=0.5)
    client.start()
    await until(lambda: REGISTER_ON in fake.received)
    await settle()
    return client


async def test_the_player_is_picked_by_serial(fake: FakeHeos) -> None:
    fake.players = [player(1, "OTHERSERIAL", "127.0.0.1"), player(2, SERIAL, "192.0.2.8")]
    client = await start(fake, SERIAL)
    assert client.pid == 2
    await client.close()


async def test_the_player_is_picked_by_ip_when_the_serial_matches_none(fake: FakeHeos) -> None:
    fake.players = [player(1, "OTHER1", "192.0.2.9"), player(2, "OTHER2", "127.0.0.1")]
    client = await start(fake, SERIAL)
    assert client.pid == 2
    await client.close()


async def test_a_single_player_is_used_and_a_string_pid_is_accepted(fake: FakeHeos) -> None:
    fake.players = [player("7", serial=None, ip=None), {"name": "no pid"}, {"pid": True}]
    client = await start(fake)
    assert client.pid == 7
    assert client.available
    assert client.now_playing.title == "Test Song"
    await client.close()


async def test_no_matching_player_stays_unavailable_until_players_change(fake: FakeHeos) -> None:
    fake.players = [player(1, "OTHER1", "192.0.2.9"), player(2, "OTHER2", "192.0.2.8")]
    client = await start(fake)
    calls = counter(client)
    assert not client.available and client.pid is None
    assert fake.commands.count("player/get_play_state") == 0
    with pytest.raises(HeosNotConnectedError):
        await client.play()
    fake.players[1]["ip"] = "127.0.0.1"
    fake.event("players_changed")
    await until(lambda: client.available)
    assert client.pid == 2
    assert client.now_playing.state == "play"
    assert calls == [True]
    await client.close()


async def test_players_changed_keeps_the_same_player_or_drops_a_gone_one(
    client: HeosClient, fake: FakeHeos
) -> None:
    calls = counter(client)
    fake.event("players_changed")
    await until(lambda: fake.commands.count("player/get_players") == 2)
    await settle()
    assert client.available and calls == []
    assert fake.commands.count("player/get_play_state") == 1
    fake.players = [player(1, "OTHER1", "192.0.2.9"), player(2, "OTHER2", "192.0.2.8")]
    fake.event("players_changed")
    await until(lambda: not client.available)
    assert client.now_playing == NowPlaying()
    assert calls == [False]


async def test_a_failed_player_lookup_keeps_the_player(client: HeosClient, fake: FakeHeos) -> None:
    fake.fail("player/get_players", 11, "System Internal Error")
    fake.event("players_changed")
    await until(lambda: fake.commands.count("player/get_players") == 1 + heos.PLAYERS_ATTEMPTS)
    await settle()
    assert client.available and client.pid == PID


async def test_media_news_for_a_player_just_gone_is_dropped(
    client: HeosClient, fake: FakeHeos
) -> None:
    fake.players = [player(1, "OTHER1", "192.0.2.9"), player(2, "OTHER2", "192.0.2.8")]
    fake.event("players_changed")
    fake.event("player_now_playing_changed", pid=PID)
    await until(lambda: not client.available)
    await settle()
    assert fake.commands.count("player/get_now_playing_media") == 1
    assert client.now_playing == NowPlaying()


async def test_a_dormant_cli_is_asked_for_players_again(fake: FakeHeos) -> None:
    fake.fail("player/get_players", 13, "Processing previous command", times=2)
    client = await start(fake, SERIAL)
    assert client.available
    assert fake.commands.count("player/get_players") == 3
    await client.close()


async def test_an_empty_player_list_is_retried_then_left_unavailable(fake: FakeHeos) -> None:
    fake.players = []
    client = await start(fake, SERIAL)
    assert not client.available
    assert fake.commands.count("player/get_players") == heos.PLAYERS_ATTEMPTS
    await client.close()


async def test_a_cli_that_never_lists_players_is_reconnected(fake: FakeHeos) -> None:
    fake.fail("player/get_players", 13, "Processing previous command")
    client = HeosClient("127.0.0.1", port=fake.port, command_timeout=0.5)
    client.start()
    await until(lambda: fake.connections >= 2)
    assert not client.available
    await client.close()


async def test_failed_getters_at_start_up_leave_their_values_unknown(fake: FakeHeos) -> None:
    fake.fail("system/register_for_change_events", 1, "Command not recognized.", times=1)
    fake.fail("player/get_play_state", 4, "Requested data not available.", times=1)
    fake.fail("player/get_now_playing_media", 4, "Requested data not available.", times=1)
    client = await start(fake, SERIAL)
    assert client.available
    assert client.now_playing == NowPlaying(repeat="off", shuffle=False)
    await client.close()


async def test_a_drop_during_start_up_starts_again(fake: FakeHeos) -> None:
    fake.ignored.add("player/get_play_state")
    client = HeosClient("127.0.0.1", serial=SERIAL, port=fake.port, command_timeout=5)
    client.start()
    try:
        await until(lambda: "player/get_play_state" in fake.commands)
        fake.ignored.clear()
        await fake.drop()
        await until(lambda: client.available and fake.connections == 2)
        await until(lambda: client.now_playing.state == "play")
    finally:
        await client.close()


# Transport.


@pytest.mark.parametrize(
    ("method", "line"),
    [
        ("play", "heos://player/set_play_state?pid=101&state=play"),
        ("pause", "heos://player/set_play_state?pid=101&state=pause"),
        ("stop", "heos://player/set_play_state?pid=101&state=stop"),
        ("next_track", "heos://player/play_next?pid=101"),
        ("previous_track", "heos://player/play_previous?pid=101"),
    ],
)
async def test_transport_commands(
    client: HeosClient, fake: FakeHeos, method: str, line: str
) -> None:
    await getattr(client, method)()
    assert fake.received[-1] == line


async def test_a_state_change_reaches_listeners(client: HeosClient, fake: FakeHeos) -> None:
    calls = counter(client)
    await client.pause()
    await until(lambda: client.now_playing.state == "pause")
    assert calls == [True]


async def test_set_play_mode_keeps_the_value_left_out(client: HeosClient, fake: FakeHeos) -> None:
    await client.set_play_mode(repeat="on_all")
    assert fake.received[-1] == "heos://player/set_play_mode?pid=101&repeat=on_all&shuffle=off"
    # No event follows a change made over the CLI; the reply updates it.
    assert client.now_playing.repeat == "on_all"
    assert client.now_playing.shuffle is False
    await client.set_play_mode(shuffle=True)
    assert fake.received[-1] == "heos://player/set_play_mode?pid=101&repeat=on_all&shuffle=on"
    await until(lambda: client.now_playing.shuffle is True)
    count = len(fake.received)
    await client.set_play_mode()
    assert len(fake.received) == count
    with pytest.raises(ValueError):
        await client.set_play_mode(repeat="sometimes")


async def test_set_play_mode_reads_an_unknown_mode_first(fake: FakeHeos) -> None:
    fake.fail("player/get_play_mode", 4, "Requested data not available.", times=1)
    client = await start(fake, SERIAL)
    assert client.now_playing.repeat is None
    await client.set_play_mode(shuffle=True)
    assert fake.received[-2:] == [
        "heos://player/get_play_mode?pid=101",
        "heos://player/set_play_mode?pid=101&repeat=off&shuffle=on",
    ]
    await client.close()


async def test_set_play_mode_refuses_when_the_mode_stays_unknown(fake: FakeHeos) -> None:
    fake.repeat = ""
    client = await start(fake, SERIAL)
    with pytest.raises(HeosError, match="unknown"):
        await client.set_play_mode(shuffle=True)
    assert "player/set_play_mode" not in fake.commands
    await client.close()


async def test_a_fail_reply_raises_with_the_error_id(client: HeosClient, fake: FakeHeos) -> None:
    fake.fail("player/play_next", 17, "Reached skip limit", times=1)
    with pytest.raises(HeosError) as caught:
        await client.next_track()
    assert caught.value.eid == 17
    assert caught.value.text == "Reached skip limit"
    assert caught.value.command == "player/play_next"
    assert not isinstance(caught.value, HeosNotConnectedError)
    await client.next_track()


async def test_a_fail_reply_without_details_still_raises(
    client: HeosClient, fake: FakeHeos
) -> None:
    fake.ignored.add("player/play_next")
    task = asyncio.create_task(client.next_track())
    await until(lambda: "player/play_next" in fake.commands)
    fake.send_raw(reply("player/play_next", "", result="fail"))
    with pytest.raises(HeosError) as caught:
        await task
    assert caught.value.eid is None and caught.value.text == "command failed"


async def test_command_under_process_waits_for_the_real_reply(
    client: HeosClient, fake: FakeHeos
) -> None:
    fake.under_process.add("player/play_next")
    await client.next_track()
    assert fake.commands.count("player/play_next") == 1


async def test_a_reply_for_another_player_is_not_taken(client: HeosClient, fake: FakeHeos) -> None:
    fake.ignored.add("player/play_next")
    task = asyncio.create_task(client.next_track())
    await until(lambda: "player/play_next" in fake.commands)
    fake.send_raw(reply("player/play_next", "pid=5"))
    await settle()
    assert not task.done()
    fake.send_raw(reply(" player/play_next ", f"pid={PID}"))
    await task


async def test_no_reply_times_out(client: HeosClient, fake: FakeHeos) -> None:
    fake.ignored.add("player/play_next")
    with pytest.raises(TimeoutError, match="play_next"):
        await client.next_track()
    assert client.available


async def test_commands_need_a_connection() -> None:
    client = HeosClient("127.0.0.1")
    assert not client.available and client.pid is None
    with pytest.raises(HeosNotConnectedError):
        await client.play()
    with pytest.raises(HeosNotConnectedError):
        await client._command(0, "system/heart_beat")


async def test_a_failed_write_raises_not_connected(client: HeosClient) -> None:
    class BrokenWriter:
        def write(self, data: bytes) -> None:
            raise ConnectionResetError("reset")

    writer = client._writer
    client._writer = BrokenWriter()  # type: ignore[assignment]
    try:
        with pytest.raises(HeosNotConnectedError):
            await client.play()
    finally:
        client._writer = writer


async def test_a_command_from_an_earlier_connection_is_refused(client: HeosClient) -> None:
    with pytest.raises(HeosNotConnectedError):
        await client._command(client._session - 1, "system/heart_beat")


# Events.


async def test_progress_events_set_position_in_seconds(client: HeosClient, fake: FakeHeos) -> None:
    calls = counter(client)
    fake.event("player_now_playing_progress", pid=PID, cur_pos=12345, duration=200000)
    await until(lambda: client.now_playing.position is not None)
    first = client.now_playing
    assert (first.position, first.duration) == (12.345, 200.0)
    assert first.position_updated is not None and first.position_updated.tzinfo is not None
    # The same position again changes nothing and calls nobody.
    fake.event("player_now_playing_progress", pid=PID, cur_pos=12345, duration=200000)
    fake.event("player_now_playing_progress", pid=PID, cur_pos="soon", duration="")
    await settle()
    assert client.now_playing == first and len(calls) == 1
    fake.event("player_now_playing_progress", pid=PID, cur_pos=12345, duration=180000)
    await until(lambda: client.now_playing.duration == 180.0)
    assert client.now_playing.position_updated == first.position_updated


async def test_mode_events_update_repeat_and_shuffle(client: HeosClient, fake: FakeHeos) -> None:
    fake.event("repeat_mode_changed", pid=PID, repeat="on_one")
    fake.event("shuffle_mode_changed", pid=PID, shuffle="on")
    await until(lambda: client.now_playing.shuffle is True)
    assert client.now_playing.repeat == "on_one"
    fake.event("repeat_mode_changed", pid=PID, repeat="")
    fake.event("shuffle_mode_changed", pid=PID, shuffle="maybe")
    await settle()
    assert (client.now_playing.repeat, client.now_playing.shuffle) == ("on_one", True)


async def test_events_for_another_player_are_ignored(client: HeosClient, fake: FakeHeos) -> None:
    calls = counter(client)
    before = client.now_playing
    fake.event("player_state_changed", pid=999, state="stop")
    fake.event("player_now_playing_progress", pid=999, cur_pos=1000, duration=2000)
    fake.event("repeat_mode_changed", pid=999, repeat="on_all")
    fake.event("player_now_playing_changed", pid=999)
    fake.event("player_volume_changed", pid=PID, level=50, mute="off")
    fake.event("sources_changed")
    await settle()
    assert client.now_playing == before and calls == []
    assert fake.commands.count("player/get_now_playing_media") == 1


async def test_now_playing_changed_reads_the_media_again(
    client: HeosClient, fake: FakeHeos
) -> None:
    fake.event("player_now_playing_progress", pid=PID, cur_pos=5000, duration=60000)
    await until(lambda: client.now_playing.position == 5.0)
    fake.media = {
        "type": "station",
        "song": "Rock %26 Roll",
        "artist": "AC%3DDC",
        "album": "100%25",
        "station": "Test Station",
        "image_url": "http://127.0.0.1/a%20b.jpg",
        "sid": "3",
    }
    fake.event("player_now_playing_changed", pid=PID)
    await until(lambda: client.now_playing.title == "Rock & Roll")
    playing = client.now_playing
    assert (playing.media_type, playing.artist, playing.album) == ("station", "AC=DC", "100%")
    assert playing.station == "Test Station"
    assert playing.image_url == "http://127.0.0.1/a%20b.jpg"
    assert playing.source_id == 3
    # The old item's progress is gone; state and modes stay.
    assert (playing.position, playing.duration, playing.position_updated) == (None, None, None)
    assert (playing.state, playing.repeat) == ("play", "off")


async def test_the_same_media_keeps_its_progress(client: HeosClient, fake: FakeHeos) -> None:
    fake.event("player_now_playing_progress", pid=PID, cur_pos=5000, duration=60000)
    await until(lambda: client.now_playing.position == 5.0)
    fake.event("player_now_playing_changed", pid=PID)
    await until(lambda: fake.commands.count("player/get_now_playing_media") == 2)
    await settle()
    assert client.now_playing.position == 5.0


@pytest.mark.parametrize("how", ["empty", "fail", "silent"])
async def test_missing_media_is_cleared_but_state_kept(
    client: HeosClient, fake: FakeHeos, how: str
) -> None:
    if how == "empty":
        fake.media = {}
    elif how == "fail":
        fake.fail("player/get_now_playing_media", 4, "Requested data not available.")
    else:
        fake.ignored.add("player/get_now_playing_media")
    fake.event("player_now_playing_changed", pid=PID)
    await until(lambda: client.now_playing.title is None)
    assert client.now_playing == NowPlaying(state="play", repeat="off", shuffle=False)
    assert client.available


async def test_utf8_and_bad_bytes_are_read(client: HeosClient, fake: FakeHeos) -> None:
    fake.media = {"type": "song", "song": "Café Ünïcode"}
    fake.event("player_now_playing_changed", pid=PID)
    await until(lambda: client.now_playing.title == "Café Ünïcode")
    event = b'{"heos": {"command": "event/player_state_changed", "message": "pid=101&state=\xff"}}'
    fake.send_raw(event + b"\r\n")
    await until(lambda: client.now_playing.state == "�")


async def test_junk_lines_are_ignored(client: HeosClient, fake: FakeHeos) -> None:
    fake.send_raw(b"not json\r\n[1, 2]\r\n{}\r\n" + b'{"heos": 5}\r\n\r\n')
    fake.send_raw(b'{"heos": {"command": "event/player_state_changed", "message": 5}}\r\n')
    fake.send_raw(reply("player/get_play_state", "pid=101&state=stop"))
    await settle()
    assert client.available
    assert client.now_playing.state == "play"
    await client.next_track()


async def test_a_failing_listener_breaks_nothing(client: HeosClient, fake: FakeHeos) -> None:
    def broken() -> None:
        raise RuntimeError("listener bug")

    remove = client.add_listener(broken)
    calls = counter(client)
    await client.pause()
    await until(lambda: calls == [True])
    remove()
    remove()
    await client.play()
    await until(lambda: len(calls) == 2)


# The connection.


async def test_a_drop_resets_and_reconnects(client: HeosClient, fake: FakeHeos) -> None:
    calls = counter(client)
    seen: list[NowPlaying] = []
    client.add_listener(lambda: seen.append(client.now_playing))
    await fake.drop()
    await until(lambda: calls[:1] == [False])
    assert seen[0] == NowPlaying()
    await until(lambda: client.available)
    assert fake.connections == 2
    assert client.now_playing.title == "Test Song"
    assert calls[-1] is True


async def test_a_pending_command_fails_when_the_connection_drops(
    client: HeosClient, fake: FakeHeos
) -> None:
    fake.ignored.add("player/play_next")
    task = asyncio.create_task(client.next_track())
    await until(lambda: "player/play_next" in fake.commands)
    await fake.drop()
    with pytest.raises(HeosNotConnectedError):
        await task


async def test_an_overlong_line_drops_the_connection(
    client: HeosClient, fake: FakeHeos, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(heos, "MAX_LINE", 1000)
    fake.send_raw(b"x" * 2000)
    await until(lambda: fake.connections == 2 and client.available)


async def test_a_silent_cli_is_dropped_after_a_heart_beat(
    fake: FakeHeos, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(heos, "IDLE_TIME", 0.1)
    client = HeosClient("127.0.0.1", serial=SERIAL, port=fake.port, command_timeout=0.2)
    client.start()
    await until(lambda: "system/heart_beat" in fake.commands)
    assert client.available and fake.connections == 1
    fake.silent = True
    await until(lambda: not client.available)
    fake.silent = False
    await until(lambda: client.available)
    assert fake.connections == 2
    await client.close()


async def test_a_failed_heart_beat_keeps_the_connection(
    fake: FakeHeos, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(heos, "IDLE_TIME", 0.05)
    fake.fail("system/heart_beat", 11, "System Internal Error")
    client = HeosClient("127.0.0.1", serial=SERIAL, port=fake.port, command_timeout=0.2)
    client.start()
    await until(lambda: fake.commands.count("system/heart_beat") >= 2)
    assert client.available and fake.connections == 1
    await client.close()


async def test_an_unreachable_host_stays_unavailable(
    fake: FakeHeos, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows takes seconds to refuse a closed port; time the attempt out sooner.
    monkeypatch.setattr(heos, "CONNECT_TIMEOUT", 0.05)
    server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    client = HeosClient("127.0.0.1", port=port)
    client.start()
    client.start()
    await asyncio.sleep(0.3)
    assert not client.available
    await client.close()


async def test_a_cli_that_closes_at_once_backs_off(fake: FakeHeos) -> None:
    async def close_at_once(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.close()

    server = await asyncio.start_server(close_at_once, "127.0.0.1", 0)
    client = HeosClient("127.0.0.1", port=server.sockets[0].getsockname()[1])
    client.start()
    await asyncio.sleep(0.1)
    assert not client.available
    await client.close()
    server.close()
    await server.wait_closed()


async def test_close_fails_pending_commands_and_leaves_nothing_unretrieved(
    fake: FakeHeos, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    client = await start(fake, SERIAL)
    calls = counter(client)
    fake.ignored.add("player/play_next")
    task = asyncio.create_task(client.next_track())
    await until(lambda: "player/play_next" in fake.commands)
    await client.close()
    with pytest.raises(HeosNotConnectedError):
        await task
    assert not client.available and calls == [False]
    await client.close()
    del task
    gc.collect()
    await asyncio.sleep(0)
    assert "never retrieved" not in caplog.text
    assert "Task was destroyed" not in caplog.text
