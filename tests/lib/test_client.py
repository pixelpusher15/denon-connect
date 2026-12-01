import asyncio

import pytest

from fake_receiver import FakeReceiver
from pydenonconnect import Change, CommandTimeoutError, Receiver, Zone


async def test_connect_runs_a_full_resync(client: Receiver, fake: FakeReceiver) -> None:
    assert client.connected
    assert client.state.volume_db() == -54.0
    assert client.state.get("MS") == "DOLBY ATMOS"
    assert client.state.speaker_preset() == 1
    assert "PSDYNEQ ?" in fake.received
    assert all(line.endswith("?") for line in fake.received)


async def test_sync_waits_for_a_lagging_receiver(fake: FakeReceiver) -> None:
    # A busy receiver answers seconds after the last query went out. The sync
    # must still hold every answer, or settings found at setup go missing.
    fake.lag = 1.0
    receiver = Receiver("127.0.0.1", fake.port, spacing=0.0)
    await receiver.connect(timeout=10)
    try:
        assert receiver.state.get_map("SSVCTZMA")  # from the last query group
        assert receiver.state.get("MNMEN") is not None
    finally:
        await receiver.close()


async def test_sync_gives_up_waiting_for_the_last_answer(
    fake: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pydenonconnect.client.SYNC_TIMEOUT", 0.2)
    del fake.replies["MNMEN?"]
    receiver = Receiver("127.0.0.1", fake.port, spacing=0.0)
    await receiver.connect(timeout=5)
    try:
        assert receiver.synced.is_set()
    finally:
        await receiver.close()


async def test_close_disconnects(client: Receiver) -> None:
    await client.close()
    assert not client.connected


async def test_setter_waits_for_echo(client: Receiver, fake: FakeReceiver) -> None:
    assert await client.set_mute(True) is True
    assert client.state.muted() is True
    assert fake.received[-1] == "MUON"


async def test_volume_setter_keeps_half_steps(client: Receiver, fake: FakeReceiver) -> None:
    assert await client.set_volume_db(-30.5) == -30.5
    assert fake.received[-1] == "MV495"


async def test_ignored_command_raises(client: Receiver, fake: FakeReceiver) -> None:
    # The receiver silently ignores commands that don't apply right now.
    fake.ignored.add("MSDOLBY AUDIO-DSUR")
    with pytest.raises(CommandTimeoutError):
        await client.set_value("MSDOLBY AUDIO-DSUR", "MS")
    assert client.state.get("MS") == "DOLBY ATMOS"


async def test_zone2_setters(client: Receiver, fake: FakeReceiver) -> None:
    assert await client.set_power(True, Zone.ZONE2) is True
    assert fake.received[-1] == "Z2ON"
    assert await client.set_volume_db(-30.0, Zone.ZONE2) == -30.0
    assert fake.received[-1] == "Z250"


async def test_raw_command_returns_whole_list(client: Receiver) -> None:
    lines = await client.send_command("SSLEV ?", wait_for="SSLEV")
    assert lines[0].startswith("SSLEVFL")
    assert lines[-1] == "SSLEV END"
    assert len(lines) > 10


async def test_raw_command_times_out(client: Receiver) -> None:
    with pytest.raises(CommandTimeoutError):
        await client.send_command("PSDIL ?", wait_for="PSDIL", timeout=0.3)


async def test_listeners_get_only_real_changes(client: Receiver, fake: FakeReceiver) -> None:
    seen: list[Change] = []
    remove = client.add_listener(seen.extend)
    fake.push("MUOFF")  # Unchanged.
    fake.push("MV30")
    await asyncio.sleep(0.2)
    remove()
    assert seen == [Change(Zone.MAIN, "MV")]


async def test_reconnects_and_resyncs_after_a_drop(client: Receiver, fake: FakeReceiver) -> None:
    states: list[bool] = []
    client.add_connection_listener(states.append)
    await fake.drop()
    await asyncio.sleep(0.2)
    assert not client.synced.is_set()
    await asyncio.wait_for(client.synced.wait(), timeout=10)
    assert states == [False, True]
    assert client.state.volume_db() == -54.0


async def test_speaker_preset_switch_resyncs() -> None:
    fake = FakeReceiver("pcm-multich")
    await fake.start()
    receiver = Receiver("127.0.0.1", fake.port, command_timeout=0.5, spacing=0.0)
    try:
        await receiver.connect(timeout=10)
        before = fake.received.count("SSLEV ?")
        assert await receiver.set_speaker_preset(2) == 2
        assert fake.received.count("SSLEV ?") == before + 1
    finally:
        await receiver.close()
        await fake.stop()


async def test_setters_skip_values_already_set(client: Receiver, fake: FakeReceiver) -> None:
    # The receiver doesn't echo a value it already has, so sending one would
    # time out (docs/PROTOCOL.md section 1.1).
    sent = len(fake.received)
    state = client.state
    assert await client.set_power(state.power() is True) is (state.power() is True)
    assert await client.set_mute(state.muted() is True) is (state.muted() is True)
    assert await client.set_volume_db(-54.0) == -54.0
    source = state.source()
    assert source is not None
    assert await client.set_source(source) == source
    assert len(fake.received) == sent
