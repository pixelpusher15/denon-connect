"""Error paths and edge cases."""

import asyncio
import logging
import socket

import pytest

from fake_receiver import FakeReceiver
from pydenonconnect import (
    CommandTimeoutError,
    NotConnectedError,
    Receiver,
    State,
    Zone,
    parse,
    protocol,
)
from pydenonconnect.connection import Connection


@pytest.mark.parametrize("db", [-12.5, 12.5])
def test_level_out_of_range(db: float) -> None:
    with pytest.raises(ValueError):
        protocol.db_to_level(db)


@pytest.mark.parametrize("db", [1, -11])
def test_lfe_out_of_range(db: int) -> None:
    with pytest.raises(ValueError):
        protocol.db_to_lfe(db)


def test_state_handles_odd_values() -> None:
    state = State()
    assert state.volume_db() is None
    assert state.speaker_preset() is None
    state.apply(parse("MV---"))
    assert state.volume_db() is None
    assert state.apply(parse("SSSPCSWF 2SP")) != []
    assert state.apply(parse("SSSPCSWF 2SP")) == []  # Unchanged map value.
    assert state.apply(parse("SSLEV END")) == []  # END with no list in progress.


def test_zone3_and_odd_zone_lines() -> None:
    assert parse("Z3ON").zone is Zone.ZONE3
    assert parse("Z2?").code is None


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


async def test_send_without_waiting(client: Receiver, fake: FakeReceiver) -> None:
    assert await client.send_command("MUON") == []
    await asyncio.sleep(0.1)
    assert fake.received[-1] == "MUON"


async def test_setters_cover_source_and_zone_mute(client: Receiver, fake: FakeReceiver) -> None:
    assert await client.set_source("DVD") == "DVD"
    assert await client.set_source("TV", Zone.ZONE2) == "TV"
    assert fake.received[-1] == "Z2TV"
    assert await client.set_mute(True, Zone.ZONE2) is True
    assert fake.received[-1] == "Z2MUON"
    assert await client.set_power(False) is False


async def test_sending_while_disconnected_fails() -> None:
    receiver = Receiver("127.0.0.1", free_port())
    with pytest.raises(NotConnectedError):
        await receiver.send_command("PW?")


async def test_broken_listener_is_logged(
    client: Receiver, fake: FakeReceiver, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(_: object) -> None:
        raise RuntimeError("boom")

    client.add_listener(broken)
    with caplog.at_level(logging.ERROR):
        fake.push("MV31")
        await asyncio.sleep(0.2)
    assert "listener failed" in caplog.text
    assert client.state.volume_db() == -49.0


async def test_close_fails_pending_setters(client: Receiver, fake: FakeReceiver) -> None:
    fake.ignored.add("PSDYNEQ ON")
    pending = asyncio.create_task(client.set_value("PSDYNEQ ON", "PSDYNEQ", timeout=5))
    await asyncio.sleep(0.1)
    await client.close()
    with pytest.raises((ConnectionError, CommandTimeoutError)):
        await pending


async def test_retries_until_the_receiver_appears(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pydenonconnect.connection.BACKOFF_START", 0.05)
    port = free_port()
    # A short connect timeout, because Windows takes about 2 s to refuse a local port.
    receiver = Receiver("127.0.0.1", port, command_timeout=0.5, connect_timeout=0.1)
    connecting = asyncio.create_task(receiver.connect(timeout=10))
    await asyncio.sleep(0.5)  # Several failed attempts.
    assert not receiver.connected
    fake = FakeReceiver("standby")
    fake._server = await asyncio.start_server(fake._handle, "127.0.0.1", port)
    try:
        await connecting
        assert receiver.state.power() is False
    finally:
        await receiver.close()
        await fake.stop()


async def test_disconnect_fails_queued_commands(client: Receiver, fake: FakeReceiver) -> None:
    fake.ignored.add("PSDYNEQ ON")
    pending = asyncio.create_task(client.set_value("PSDYNEQ ON", "PSDYNEQ", timeout=5))
    await asyncio.sleep(0.1)
    await fake.drop()
    with pytest.raises(ConnectionError):
        await pending


async def test_disconnect_fails_commands_still_in_the_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeReceiver("atmos")
    await fake.start()
    receiver = Receiver("127.0.0.1", fake.port, command_timeout=0.5)
    try:
        await receiver.connect(timeout=10)
        monkeypatch.setattr("pydenonconnect.connection.POWER_ON_WAIT", 1.0)
        first = asyncio.create_task(receiver.send_command("ZMON"))  # Holds the queue for 1 s.
        queued = [asyncio.create_task(receiver.send_command(f"MV{n}")) for n in (30, 31, 32)]
        await asyncio.sleep(0.2)
        await fake.drop()
        await first
        for task in queued:
            with pytest.raises(NotConnectedError):
                await task
    finally:
        await receiver.close()
        await fake.stop()


def test_state_source() -> None:
    state = State()
    state.apply(parse("SINET"))
    state.apply(parse("Z2DVD"))
    assert state.source() == "NET"
    assert state.source(Zone.ZONE2) == "DVD"


async def test_a_command_stuck_in_the_send_queue_times_out(
    client: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pydenonconnect.client.SEND_TIMEOUT", 0.1)
    never = asyncio.get_running_loop().create_future
    monkeypatch.setattr(client._connection, "send", lambda line: never())
    with pytest.raises(CommandTimeoutError, match="MUON"):
        await client.set_mute(True)


async def test_a_failing_line_handler_is_logged_and_the_connection_kept(
    fake: FakeReceiver, caplog: pytest.LogCaptureFixture
) -> None:
    lines: list[str] = []

    def on_line(line: str) -> None:
        lines.append(line)
        if line == "MV31":
            raise RuntimeError("boom")

    connection = Connection("127.0.0.1", fake.port, on_line, lambda: None, lambda: None)
    connection.start()
    try:
        await asyncio.wait_for(connection.connected.wait(), 5)
        with caplog.at_level(logging.ERROR):
            fake.push("MV31")
            fake.push("MUON")
            async with asyncio.timeout(3):
                while "MUON" not in lines:  # noqa: ASYNC110
                    await asyncio.sleep(0.01)
        assert "callback failed" in caplog.text
        assert connection.connected.is_set()
    finally:
        await connection.stop()
