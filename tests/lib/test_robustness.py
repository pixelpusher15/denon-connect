"""Failure handling found in review: bad input, silent receivers, stale lines, timing."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace

import pytest

from fake_receiver import FakeReceiver
from pydenonconnect import CommandTimeoutError, Receiver, State, available_settings, parse
from pydenonconnect.connection import check_line
from pydenonconnect.settings import NUMBERS, SELECTS, NumberSetting, SelectSetting, SwitchSetting


def setting(client: Receiver, key: str):  # type: ignore[no-untyped-def]
    return next(s for s in available_settings(client.state) if s.key == key)


@pytest.mark.parametrize("line", ["SIÜ", "MUON\rPWOFF", "MUON\nPWOFF", "", "PW?\x00"])
def test_lines_the_protocol_cannot_carry_are_refused(line: str) -> None:
    with pytest.raises(ValueError):
        check_line(line)


async def test_a_bad_command_leaves_the_connection_working(
    client: Receiver, fake: FakeReceiver
) -> None:
    with pytest.raises(ValueError):
        await client.send_command("SIÜ")
    assert client.connected
    assert await client.set_mute(True) is True
    assert fake.received[-1] == "MUON"


async def test_a_failing_connection_listener_doesnt_stop_reconnecting(
    client: Receiver, fake: FakeReceiver
) -> None:
    def broken(_connected: bool) -> None:
        raise RuntimeError("listener bug")

    client.add_connection_listener(broken)
    client.synced.clear()
    await fake.drop()
    await asyncio.wait_for(client.synced.wait(), timeout=10)
    assert client.connected


async def test_a_silent_receiver_is_dropped_and_reconnected(
    fake: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pydenonconnect.connection.IDLE_TIME", 0.2)
    monkeypatch.setattr("pydenonconnect.connection.PROBE_TIMEOUT", 0.2)
    receiver = Receiver("127.0.0.1", fake.port, spacing=0.0)
    await receiver.connect(timeout=10)
    lost = asyncio.Event()
    receiver.add_connection_listener(lambda up: None if up else lost.set())
    try:
        fake.silent = True
        await asyncio.wait_for(lost.wait(), timeout=5)
        assert "PW?" in fake.received  # it asked before giving up
    finally:
        await receiver.close()


async def test_a_receiver_that_answers_nothing_never_counts_as_synced(
    fake: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pydenonconnect.client.SYNC_TIMEOUT", 0.2)
    fake.silent = True
    receiver = Receiver("127.0.0.1", fake.port, spacing=0.0)
    with pytest.raises(TimeoutError):
        await receiver.connect(timeout=1)
    # connect() closed it again, so nothing keeps reconnecting in the background.
    assert not receiver.connected
    assert receiver._connection._runner is None


async def test_an_older_line_for_the_same_code_doesnt_confirm(
    client: Receiver, fake: FakeReceiver
) -> None:
    fake.ignored.add("MUON")
    task = asyncio.create_task(client.set_mute(True))
    await asyncio.sleep(0.05)
    fake.push("MUOFF")  # a line for MU, but not the value asked for
    with pytest.raises(CommandTimeoutError):
        await task


async def test_sound_mode_reports_old_then_new(client: Receiver, fake: FakeReceiver) -> None:
    # FY23 rule F: the receiver reports the old mode first.
    event = await client.set_value("MSSTEREO", "MS", expect="STEREO")
    assert event.value == "STEREO"
    assert client.state.get("MS") == "STEREO"


async def test_settle_holds_commands_sent_during_a_slow_change(
    client: Receiver, fake: FakeReceiver
) -> None:
    stereo = replace(setting(client, "all_zone_stereo"), settle=0.2)
    fake.echo_delay["MNZST ON"] = 0.3
    zone_switch = asyncio.create_task(client.set_setting(stereo, True))
    await asyncio.sleep(0.05)
    await client.set_mute(True)  # started while the receiver is still switching
    await zone_switch
    sent = dict(zip(fake.received, fake.received_at, strict=False))
    assert sent["MUON"] - sent["MNZST ON"] >= 0.3 + 0.2 - 0.02
    # Not the whole hold set while the echo was awaited.
    assert sent["MUON"] - sent["MNZST ON"] < 1.0


async def test_a_hold_that_starts_during_a_re_read_is_waited_out(
    client: Receiver, fake: FakeReceiver
) -> None:
    # Both commands wait for the re-read an input change starts. The first
    # then holds the rest while the receiver switches (docs/PROTOCOL.md
    # section 6); a volume step must see that hold, not only the re-read.
    stereo = replace(setting(client, "all_zone_stereo"), settle=0.2)
    fake.echo_delay["MNZST ON"] = 0.3
    fake.lag = 0.3  # so both commands are waiting for the re-read
    fake.change("SIGAME")
    async with asyncio.timeout(3):
        while client.state.source() != "GAME":  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    zone_switch = asyncio.create_task(client.set_setting(stereo, True))
    await asyncio.sleep(0.05)
    step = asyncio.create_task(client.set_value("MVUP", "MV"))
    await asyncio.gather(zone_switch, step)
    sent = dict(zip(fake.received, fake.received_at, strict=False))
    assert sent["MVUP"] - sent["MNZST ON"] >= 0.3 + 0.2 - 0.02


async def test_a_drop_during_resync_recovers_without_stray_errors(
    fake: FakeReceiver, caplog: pytest.LogCaptureFixture
) -> None:
    fake.lag = 0.3
    receiver = Receiver("127.0.0.1", fake.port, spacing=0.0)
    connecting = asyncio.create_task(receiver.connect(timeout=15))
    await asyncio.sleep(0.1)
    await fake.drop()
    fake.lag = 0.0
    await connecting
    try:
        assert receiver.synced.is_set()
        with caplog.at_level(logging.ERROR):
            await asyncio.sleep(0.1)
        assert "never retrieved" not in caplog.text
    finally:
        await receiver.close()


async def test_backoff_grows_when_the_host_closes_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("pydenonconnect.connection.BACKOFF_START", 0.05)
    accepts = 0

    async def slam(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal accepts
        accepts += 1
        writer.close()

    server = await asyncio.start_server(slam, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    receiver = Receiver("127.0.0.1", port, spacing=0.0)
    receiver._connection.start()
    await asyncio.sleep(1.0)
    await receiver.close()
    server.close()
    await server.wait_closed()
    # Doubling from 0.05 s allows about 5 tries in a second; a constant
    # 0.05 s backoff would allow about 20.
    assert 2 <= accepts <= 7


async def test_commands_keep_their_spacing(
    fake: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pydenonconnect.connection.MIN_SPACING", 0.05)  # the real spacing
    receiver = Receiver("127.0.0.1", fake.port)
    await receiver.connect(timeout=30)
    try:
        start = len(fake.received_at)
        await receiver.set_mute(True)
        await receiver.set_mute(False)
        times = fake.received_at[start:]
        assert times[1] - times[0] >= 0.045
    finally:
        await receiver.close()


@pytest.mark.parametrize(
    "state", ["atmos", "dtsx", "pcm-stereo", "pcm-multich", "standby", "zone2-on"]
)
def test_every_setting_writes_what_the_receiver_reports(state: str) -> None:
    """command + encode(read(state)) must be a line the receiver itself sent.

    Catches a wrong command string or encoding for every setting without
    relying on the fake's echo.
    """
    fake = FakeReceiver(state)
    recorded = {line for lines in fake.replies.values() for line in lines}
    current = State()
    for line in recorded:
        current.apply(parse(line))
    checked = 0
    for item in available_settings(current):
        value = item.read(current)
        if value is None:
            continue
        if isinstance(item, SwitchSetting):
            encoded = item.encode(bool(value))
        elif isinstance(item, SelectSetting):
            encoded = item.encode_option(str(value), current)
        else:
            assert isinstance(item, NumberSetting)
            encoded = item.encode(float(value))
        assert item.command + encoded in recorded, item.key
        checked += 1
    assert checked > 40


def test_out_of_range_reads_are_unknown() -> None:
    effect = next(s for s in NUMBERS if s.key == "effect_level")
    state = State()
    state.apply(parse("PSEFF 00"))  # outside its sound modes
    assert effect.read(state) is None


def test_delay_time_moves_in_its_real_steps() -> None:
    delay = next(s for s in NUMBERS if s.key == "delay_time")
    assert delay.encode(30) == "030"
    assert delay.encode(70) == "070"
    for bad in (31, 61, 65):
        with pytest.raises(ValueError, match="steps"):
            delay.encode(bad)


def test_x3700h_options_only() -> None:
    speakers = next(s for s in SELECTS if s.key == "effect_speakers")
    assert set(speakers.options) == {"FL", "HF"}
    for key in ("imax_high_pass", "imax_low_pass"):
        imax = next(s for s in SELECTS if s.key == key)
        assert "070" not in imax.options


@pytest.mark.parametrize("line", ["Z2PSDIL ON", "Z2CVEND"])
def test_unknown_zone_lines_dont_become_sources(line: str) -> None:
    event = parse(line)
    assert event.code is None


def test_malformed_sound_mode_entries_are_skipped() -> None:
    state = State()
    for line in ("OPSML 011Stereo", "OPSML x", "OPSML END"):
        state.apply(parse(line))
    assert [mode.name for mode in state.sound_modes()] == ["Stereo"]
