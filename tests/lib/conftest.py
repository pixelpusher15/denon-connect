from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from fake_receiver import FakeReceiver
from pydenonconnect import Receiver


@pytest.fixture(autouse=True)
def fast_spacing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop the 50 ms minimum between commands. Real receivers need it; the fake doesn't."""
    monkeypatch.setattr("pydenonconnect.connection.MIN_SPACING", 0.0)
    monkeypatch.setattr("pydenonconnect.connection.POWER_ON_WAIT", 0.05)
    # Re-reads after a change wait for a real receiver to settle; the fake doesn't need to.
    monkeypatch.setattr("pydenonconnect.client.REFRESH_DELAY", 0.05)
    # And so does the hold after power-on.
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_SETTLE", 0.05)
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_TIMEOUT", 0.05)


@pytest.fixture
async def fake() -> AsyncIterator[FakeReceiver]:
    receiver = FakeReceiver("atmos")
    await receiver.start()
    yield receiver
    await receiver.stop()


@pytest.fixture
async def client(fake: FakeReceiver) -> AsyncIterator[Receiver]:
    receiver = Receiver("127.0.0.1", fake.port, command_timeout=0.5, spacing=0.0)
    await receiver.connect(timeout=10)
    yield receiver
    await receiver.close()
