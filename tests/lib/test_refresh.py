"""Re-reading after changes, speaker presets, level adjust and sound modes."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Coroutine

import pytest

import fake_receiver
import pydenonconnect.client as client_module
from fake_receiver import FakeReceiver
from pydenonconnect import CommandTimeoutError, Receiver, SoundModeError, Zone, parse
from pydenonconnect.client import _answers
from pydenonconnect.settings import NUMBERS, SPEAKER_PRESET, available_settings
from pydenonconnect.sound_modes import SOUND_MODE_COMMANDS, command_for


def number(key: str):  # type: ignore[no-untyped-def]
    return next(setting for setting in NUMBERS if setting.key == key)


async def settle(client: Receiver) -> None:
    """Let pushed lines arrive and any re-read they start finish."""
    await asyncio.sleep(0.1)
    await client.wait_refreshed()


@pytest.fixture
async def spotify() -> AsyncIterator[FakeReceiver]:
    """Network stereo in the Music group, Dolby Surround selected."""
    fake = FakeReceiver("heos-spotify")
    await fake.start()
    yield fake
    await fake.stop()


@pytest.fixture
async def music(spotify: FakeReceiver) -> AsyncIterator[Receiver]:
    receiver = Receiver("127.0.0.1", spotify.port, command_timeout=0.5, spacing=0.0)
    await receiver.connect(timeout=10)
    yield receiver
    await receiver.close()


# Re-reads started by changes made elsewhere (docs/PROTOCOL.md section 4).


async def test_the_first_sync_starts_no_re_read(client: Receiver, fake: FakeReceiver) -> None:
    await settle(client)
    assert fake.received.count("SSLEV ?") == 1
    assert fake.received.count("OPSML ?") == 1


async def test_a_preset_change_reads_everything_again(client: Receiver, fake: FakeReceiver) -> None:
    fake.change("SPPR 2")
    await settle(client)
    assert client.state.speaker_preset() == 2
    assert fake.received.count("SSLEV ?") == 2
    assert fake.received.count("MNMEN?") == 2


async def test_an_input_change_reads_what_the_input_stores(
    client: Receiver, fake: FakeReceiver
) -> None:
    fake.change("SIGAME")
    await settle(client)
    for query in ("SSINFAISSIG ?", "SSLEV ?", "PSMULTEQ: ?", "PSDELAY ?", "PV?"):
        assert fake.received.count(query) == 2, query
    for query in ("PW?", "SSFUN ?", "DIM ?"):
        assert fake.received.count(query) == 1, query


async def test_a_command_waits_for_the_re_read_after_an_input_change(
    client: Receiver, fake: FakeReceiver
) -> None:
    # Live, 2026-12-06: a volume step sent at once after an input change was
    # ignored, and one sent while the re-read was answered took 4 to 6 s.
    fake.change("SIGAME")
    async with asyncio.timeout(3):
        while client.state.source() != "GAME":  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    muted = client.state.muted()
    assert await client.set_mute(not muted) is not muted
    await client.wait_refreshed()
    command = "MUOFF" if muted else "MUON"
    last_query = max(index for index, line in enumerate(fake.received) if line == "PVENH ?")
    assert fake.received.index(command) > last_query


async def change_input(client: Receiver, fake: FakeReceiver, source: str) -> None:
    """Change the input as the remote would, and wait until the client sees it."""
    fake.change(f"SI{source}")
    async with asyncio.timeout(3):
        while client.state.source() != source:  # noqa: ASYNC110
            await asyncio.sleep(0.01)


async def test_a_setting_compares_with_the_new_input_s_value(
    client: Receiver, fake: FakeReceiver
) -> None:
    # Lip sync is stored per input (docs/PROTOCOL.md section 4), and the
    # receiver doesn't echo a command for the value it already has.
    delay = next(s for s in available_settings(client.state) if s.key == "audio_delay")
    assert client.state.get("PSDELAY") == "044"
    # The new input has 0 ms: setting 0 sends nothing.
    fake.replies["PSDELAY ?"] = ["PSDELAY 000"]
    await change_input(client, fake, "GAME")
    assert await client.set_setting(delay, 0) == "000"
    assert "PSDELAY 000" not in fake.received
    # The next has 44 ms: setting 0 is sent, though the old input had it.
    fake.replies["PSDELAY ?"] = ["PSDELAY 044"]
    await change_input(client, fake, "MPLAY")
    assert await client.set_setting(delay, 0) == "000"
    assert "PSDELAY 000" in fake.received


@pytest.mark.parametrize(
    ("change", "command"),
    [
        (lambda client: client.set_mute(True), "MUON"),
        (lambda client: client.set_volume_db(client.state.volume_db() + 0.5), "MV"),
        (lambda client: client.set_source("DVD"), "SIDVD"),
        (lambda client: client.set_power(False), "ZMOFF"),
        (lambda client: client.set_sound_mode("Stereo"), "MSSTEREO"),
        (lambda client: client.set_sound_mode_group("MUS"), "MSMUSIC"),
    ],
    ids=["mute", "volume", "input", "power", "sound mode", "group"],
)
async def test_a_command_waits_for_a_re_read_only_so_long(
    client: Receiver,
    fake: FakeReceiver,
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[Receiver], Coroutine[object, object, object]],
    command: str,
) -> None:
    monkeypatch.setattr("pydenonconnect.client.REREAD_WAIT", 0.3)
    fake.lag = 2.0
    await change_input(client, fake, "GAME")
    start, before = asyncio.get_running_loop().time(), len(fake.received)
    task = asyncio.create_task(change(client))
    async with asyncio.timeout(2):
        while not (  # noqa: ASYNC110
            sent := [
                index
                for index, line in enumerate(fake.received)
                if index >= before and line.startswith(command) and not line.endswith("?")
            ]
        ):
            await asyncio.sleep(0.01)
    # Not twice the cap: a setter that settles before comparing sends
    # without settling again.
    assert 0.25 <= fake.received_at[sent[0]] - start < 0.5
    fake.lag = 0.0
    await task
    await client.wait_refreshed()


async def test_a_long_running_re_read_still_holds_a_new_command(
    client: Receiver, fake: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Live, 2026-12-06: a re-read that started at power-on was held until the
    # receiver had started, then extended by the input change that followed.
    # The cap counts from each command's own wait, not from that start.
    monkeypatch.setattr("pydenonconnect.client.REREAD_WAIT", 0.4)
    fake.lag = 0.6
    start = len(fake.received)
    await change_input(client, fake, "GAME")
    await asyncio.sleep(0.45)  # longer than the cap since the re-read started
    assert await client.set_mute(True) is True
    first_query = fake.received.index("SSSMG ?", start)
    mute = fake.received.index("MUON")
    assert fake.received_at[mute] - fake.received_at[first_query] >= 0.6 - 0.05
    fake.lag = 0.0
    await client.wait_refreshed()


async def test_a_mode_step_compares_with_the_new_input_s_mode(
    music: Receiver, spotify: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The X3700H reports only the new mode (docs/PROTOCOL.md section 3.4).
    # The new input's remembered mode, Stereo, arrives while the step waits
    # for the re-read; the step then lands on the old input's mode.
    monkeypatch.setattr("pydenonconnect.client.SOUND_MODE_TIMEOUT", 0.5)
    spotify.report_old_mode = False
    spotify.lag = 0.3  # so the re-read is still running when the mode arrives
    await change_input(music, spotify, "GAME")
    step = asyncio.create_task(music.next_sound_mode())
    await asyncio.sleep(0.1)
    spotify.change_mode("MSSTEREO")
    async with asyncio.timeout(5):
        assert await step == "Dolby Audio - Dolby Surround"


async def test_a_sound_mode_change_reads_the_mode_list_and_channels(
    client: Receiver, fake: FakeReceiver
) -> None:
    fake.change("MSSTEREO")
    await settle(client)
    for query in ("OPSML ?", "SYSMI ?", "CV?"):
        assert fake.received.count(query) == 2, query
    assert fake.received.count("PSDELAY ?") == 1


async def test_a_signal_change_reads_the_mode_lists(client: Receiver, fake: FakeReceiver) -> None:
    fake.change("SSINFAISFSV 44K")
    await settle(client)
    assert fake.received.count("OPSMLALL ?") == 2
    assert fake.received.count("OPSML ?") == 2


async def test_changes_that_arrive_together_are_read_once(
    client: Receiver, fake: FakeReceiver
) -> None:
    fake.change("SIGAME")
    fake.change("MSSTEREO")
    await settle(client)
    assert fake.received.count("SYSMI ?") == 2


async def test_the_repeated_mode_list_starts_no_re_read(
    client: Receiver, fake: FakeReceiver
) -> None:
    # The receiver re-sends OPSMLALL every few seconds while playing.
    for line in fake.replies["OPSMLALL ?"]:
        fake.push(line)
    await settle(client)
    assert fake.received.count("OPSML ?") == 1


async def test_a_changed_mode_list_reads_the_current_one(
    client: Receiver, fake: FakeReceiver
) -> None:
    fake.push("OPSMLALL MOV010Stereo")
    fake.push("OPSMLALL MOV021Dolby Audio - Dolby TrueHD")
    fake.push("OPSMLALL END")
    await settle(client)
    assert fake.received.count("OPSML ?") == 2


async def test_a_zone2_input_change_reads_nothing(client: Receiver, fake: FakeReceiver) -> None:
    fake.change("Z2GAME")
    await settle(client)
    assert fake.received.count("PSDELAY ?") == 1


async def test_a_drop_during_a_re_read_is_quiet(
    client: Receiver, fake: FakeReceiver, caplog: pytest.LogCaptureFixture
) -> None:
    fake.lag = 0.3
    fake.change("SIGAME")
    await asyncio.sleep(0.15)
    await fake.drop()
    await client.wait_refreshed()
    fake.lag = 0.0
    await asyncio.wait_for(client.synced.wait(), timeout=10)
    assert "Traceback" not in caplog.text


async def test_close_stops_a_re_read(client: Receiver, fake: FakeReceiver) -> None:
    fake.change("SPPR 2")
    await asyncio.sleep(0.1)
    await client.close()
    assert client._refresh_task is not None and client._refresh_task.done()


def test_the_answer_to_a_query_is_its_code_or_list_end() -> None:
    assert _answers("MNMEN?")(parse("MNMEN OFF"))
    assert not _answers("OPSML ?")(parse("OPSML 010Stereo"))
    assert not _answers("OPSML ?")(parse("OPSMLALL END"))
    assert _answers("OPSML ?")(parse("OPSML END"))
    # A query whose stem isn't a code on its own matches by prefix.
    assert _answers("PV?")(parse("PVOFF"))


async def test_a_part_sent_mode_list_is_asked_for_again(
    client: Receiver, fake: FakeReceiver
) -> None:
    # Live, 2026-12-05: a busy receiver sent only a list's tail.
    modes = client.sound_mode_list()
    fake.push("OPSML 060Jazz Club")
    fake.push("OPSML END")
    await settle(client)
    assert fake.received.count("OPSML ?") == 2
    assert client.sound_mode_list() == modes


async def test_a_part_sent_mode_list_is_asked_for_once(
    client: Receiver, fake: FakeReceiver
) -> None:
    fake.replies["OPSML ?"] = ["OPSML 060Jazz Club", "OPSML END"]
    fake.push("OPSML 060Jazz Club")
    fake.push("OPSML END")
    await settle(client)
    await settle(client)
    assert fake.received.count("OPSML ?") == 2


async def test_placeholder_modes_are_listed_once(client: Receiver, fake: FakeReceiver) -> None:
    # Live, 2026-12-05, in standby: slots with no signal all read Stereo.
    for line in ("OPSML 010Stereo", "OPSML 020Stereo", "OPSML 031Stereo", "OPSML 040Virtual"):
        fake.push(line)
    fake.push("OPSML END")
    await settle(client)
    assert client.sound_mode_list() == ["Stereo", "Virtual"]
    assert client.sound_mode() == "Stereo"


# Power on.


@pytest.fixture
async def standby() -> AsyncIterator[FakeReceiver]:
    fake = FakeReceiver("standby")
    await fake.start()
    yield fake
    await fake.stop()


@pytest.fixture
async def off(standby: FakeReceiver) -> AsyncIterator[Receiver]:
    receiver = Receiver("127.0.0.1", standby.port, command_timeout=0.5, spacing=0.0)
    await receiver.connect(timeout=10)
    yield receiver
    await receiver.close()


async def test_commands_wait_for_pwon_after_power_on(
    off: Receiver, standby: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Live, 2026-12-05: MV20 8 s after ZMON was ignored; MUON just after
    # the unasked PWON was confirmed.
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_TIMEOUT", 5.0)
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_EARLY", 0.1)
    assert await off.set_power(True) is True
    mute = asyncio.create_task(off.set_mute(True))
    await asyncio.sleep(0.3)
    assert "MUON" not in standby.received
    standby.change("PWON")
    async with asyncio.timeout(1):
        assert await mute is True


async def test_zone2_power_on_from_standby_holds_too(
    off: Receiver, standby: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Live, 2026-12-06: Z2ON from standby brought an early PWON, then a late
    # one 9.3 s and 11.6 s after it; Z2TV and Z2DVD around it were ignored or late.
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_TIMEOUT", 5.0)
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_EARLY", 0.1)
    assert await off.set_power(True, Zone.ZONE2) is True
    mute = asyncio.create_task(off.set_mute(True, Zone.ZONE2))
    await asyncio.sleep(0.3)
    assert "Z2MUON" not in standby.received
    standby.change("PWON")
    async with asyncio.timeout(1):
        assert await mute is True


async def test_zone2_power_on_with_the_main_zone_on_doesnt_hold(
    client: Receiver, fake: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_SETTLE", 5.0)
    assert client.state.power() is True
    assert await client.set_power(True, Zone.ZONE2) is True
    async with asyncio.timeout(1):
        assert await client.set_mute(True, Zone.ZONE2) is True


async def test_an_early_pwon_doesnt_end_the_hold(
    off: Receiver, standby: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Live, 2026-12-05: PWON 0.1 s after ZMON was sent, before its echo,
    # then again 9.1 s after the echo; MV20 sent at 8 s was ignored.
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_TIMEOUT", 5.0)
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_SETTLE", 0.05)
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_EARLY", 0.3)
    standby.change("PWON")
    standby.change("ZMON")
    await asyncio.sleep(0.05)
    mute = asyncio.create_task(off.set_mute(True))
    standby.change("PWON")  # Too soon to be the end of start-up.
    await asyncio.sleep(0.5)
    assert "MUON" not in standby.received
    standby.change("PWON")
    async with asyncio.timeout(1):
        assert await mute is True


async def test_a_mode_chosen_after_power_on_waits_for_the_new_list(
    off: Receiver, standby: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    # In standby the list holds placeholders (docs/PROTOCOL.md section 6).
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_TIMEOUT", 5.0)
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_EARLY", 0.1)
    assert "Stereo" not in off.sound_mode_list()
    assert await off.set_power(True) is True
    choose = asyncio.create_task(off.set_sound_mode("Stereo"))
    await asyncio.sleep(0.2)
    assert not choose.done()
    standby.replies["OPSML ?"] = [
        "OPSML 011Stereo",
        "OPSML 020Dolby Audio - Dolby Surround",
        "OPSML END",
    ]
    standby.change("MSSTEREO")
    standby.change("PWON")
    async with asyncio.timeout(3):
        assert await choose == "Stereo"
    assert "MSSTEREO" not in standby.received


async def test_commands_after_power_on_wait_for_the_re_read(
    off: Receiver, standby: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Live, 2026-12-05: the start-up report switched the input, and SIMPLAY
    # sent while the re-read was being answered took 4.1 s to confirm.
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_TIMEOUT", 5.0)
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_EARLY", 0.1)
    assert await off.set_power(True) is True
    standby.change("SISAT/CBL")
    await asyncio.sleep(0.2)
    standby.lag = 0.2
    standby.change("PWON")
    async with asyncio.timeout(3):
        assert await off.set_mute(True) is True
    # Sent only once the re-read's last query was answered, `lag` after it.
    mute = standby.received.index("MUON")
    last = max(i for i, line in enumerate(standby.received[:mute]) if line.endswith("?"))
    assert standby.received_at[last] > standby.received_at[standby.received.index("ZMON")]
    assert standby.received_at[mute] - standby.received_at[last] >= 0.15


async def test_a_power_on_cut_short_doesnt_spoil_the_next(
    off: Receiver, standby: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Turned off again before the late PWON: the next power-on's early PWON
    # mustn't be taken for the late one.
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_TIMEOUT", 5.0)
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_SETTLE", 0.05)
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_EARLY", 0.3)
    standby.change("ZMON")
    await asyncio.sleep(0.4)
    standby.change("ZMOFF")
    standby.change("PWSTANDBY")
    await asyncio.sleep(0.05)
    assert off._power_hold_until == 0.0
    standby.change("PWON")  # Early, before the ZMON echo.
    standby.change("ZMON")
    await asyncio.sleep(0.05)
    mute = asyncio.create_task(off.set_mute(True))
    await asyncio.sleep(0.5)
    assert "MUON" not in standby.received
    standby.change("PWON")
    async with asyncio.timeout(1):
        assert await mute is True


async def test_commands_wait_for_a_re_read_that_starts_after_pwon(
    off: Receiver, standby: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_TIMEOUT", 5.0)
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_EARLY", 0.1)
    assert await off.set_power(True) is True
    await asyncio.sleep(0.2)
    standby.change("PWON")
    # Nothing to wait for yet: the first command goes at once.
    async with asyncio.timeout(1):
        assert await off.set_mute(True) is True
    # The start-up report's input line comes after PWON.
    standby.lag = 0.2
    standby.change("SISAT/CBL")
    await asyncio.sleep(0.02)
    async with asyncio.timeout(3):
        assert await off.set_mute(False) is False
    unmute = standby.received.index("MUOFF")
    last = max(i for i, line in enumerate(standby.received[:unmute]) if line.endswith("?"))
    assert standby.received_at[last] > standby.received_at[standby.received.index("MUON")]
    assert standby.received_at[unmute] - standby.received_at[last] >= 0.15


async def test_closing_during_a_re_read_fails_the_setter_cleanly(
    client: Receiver, fake: FakeReceiver
) -> None:
    fake.lag = 1.0
    change = asyncio.create_task(client.set_speaker_preset(2))
    async with asyncio.timeout(3):
        while "SPPR 2" not in fake.received:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    await asyncio.sleep(0.2)
    await client.close()
    with pytest.raises(ConnectionError):
        await change


async def test_a_setter_cancelled_during_a_re_read_stays_cancelled(
    client: Receiver, fake: FakeReceiver
) -> None:
    fake.lag = 1.0
    change = asyncio.create_task(client.set_speaker_preset(2))
    async with asyncio.timeout(3):
        while "SPPR 2" not in fake.received:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    await asyncio.sleep(0.2)
    change.cancel()
    with pytest.raises(asyncio.CancelledError):
        await change
    assert client._refresh_task is not None and not client._refresh_task.cancelled()


async def test_without_pwon_commands_wait_out_the_limit(
    off: Receiver, standby: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_TIMEOUT", 0.3)
    assert await off.set_power(True) is True
    assert await off.set_mute(True) is True
    on_at = standby.received_at[standby.received.index("ZMON")]
    mute_at = standby.received_at[standby.received.index("MUON")]
    assert mute_at - on_at >= 0.3


async def test_a_power_on_from_the_remote_holds_commands_too(
    off: Receiver, standby: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_TIMEOUT", 0.3)
    standby.change("ZMON")
    await asyncio.sleep(0.05)
    before = asyncio.get_running_loop().time()
    await off.set_mute(True)
    assert asyncio.get_running_loop().time() - before >= 0.2


async def test_with_another_zone_on_there_is_no_pwon_to_wait_for(
    off: Receiver, standby: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_TIMEOUT", 5.0)
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_SETTLE", 0.3)
    monkeypatch.setattr("pydenonconnect.client.POWER_ON_EARLY", 0.1)
    standby.change("PWON")  # Zone 2 turned it on.
    await asyncio.sleep(0.2)
    standby.change("ZMON")
    await asyncio.sleep(0.05)
    before = asyncio.get_running_loop().time()
    async with asyncio.timeout(2):
        await off.set_mute(True)
    assert asyncio.get_running_loop().time() - before >= 0.2


async def test_power_off_holds_nothing(client: Receiver, fake: FakeReceiver) -> None:
    assert await client.set_power(False) is False
    before = asyncio.get_running_loop().time()
    await client.set_mute(True)
    assert asyncio.get_running_loop().time() - before < 0.3


# Speaker presets and level adjust.


async def test_a_preset_switch_returns_after_the_re_read(
    client: Receiver, fake: FakeReceiver
) -> None:
    assert await client.set_speaker_preset(2) == 2
    assert "SPPR 2" in fake.received
    assert fake.received.count("SSLEV ?") == 2
    assert client._refresh_task is not None and client._refresh_task.done()


async def test_the_current_preset_isnt_sent(client: Receiver, fake: FakeReceiver) -> None:
    sent = len(fake.received)
    assert await client.set_speaker_preset(1) == 1
    assert len(fake.received) == sent


def test_the_preset_is_a_select() -> None:
    assert SPEAKER_PRESET.encode_option("preset_2", parse_state("SPPR 1")) == "2"
    assert SPEAKER_PRESET.read(parse_state("SPPR 2")) == "preset_2"


def parse_state(*lines: str):  # type: ignore[no-untyped-def]
    from pydenonconnect import State

    state = State()
    for line in lines:
        state.apply(parse(line))
    return state


async def test_center_level_keeps_half_steps(client: Receiver, fake: FakeReceiver) -> None:
    assert await client.set_setting(number("center_level"), 7.5) == "575"
    assert fake.received[-1] == "PSCLV 575"


async def test_subwoofer_levels_come_from_the_receiver(client: Receiver) -> None:
    found = {setting.key for setting in available_settings(client.state)}
    assert {"subwoofer_level", "subwoofer_2_level"} <= found
    assert number("subwoofer_level").read(client.state) == 2.0  # PSSWL 52
    assert number("subwoofer_2_level").read(client.state) == 5.5  # PSSWL2 555


def test_a_subwoofer_level_of_00_is_off_and_reads_unknown() -> None:
    assert number("subwoofer_level").read(parse_state("PSSWL 00")) is None
    assert number("subwoofer_level").encode(-12) == "38"


# Sound modes, named as the receiver lists them.


async def test_the_mode_list_and_selection_come_from_opsml(music: Receiver) -> None:
    assert music.sound_mode() == "Dolby Audio - Dolby Surround"
    assert music.sound_mode_list() == [
        "Stereo",
        "Dolby Audio - Dolby Surround",
        "DTS Neural:X",
        "Multi Ch Stereo",
        "Rock Arena",
        "Jazz Club",
        "Matrix",
        "Virtual",
    ]


async def test_selecting_a_mode_sends_the_command_that_works(
    music: Receiver, spotify: FakeReceiver
) -> None:
    assert await music.set_sound_mode("DTS Neural:X") == "DTS Neural:X"
    assert "MSDTS SURROUND" in spotify.received
    assert music.state.get("MS") == "NEURAL:X"


async def test_an_unrelated_line_doesnt_confirm_a_mode_change(
    music: Receiver, spotify: FakeReceiver
) -> None:
    spotify.echo_delay["MSDTS SURROUND"] = 0.3
    change = asyncio.create_task(music.set_sound_mode("DTS Neural:X"))
    async with asyncio.timeout(3):
        while "MSDTS SURROUND" not in spotify.received:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    spotify.push("MV31")
    await asyncio.sleep(0.1)
    assert not change.done()
    assert await change == "DTS Neural:X"


async def test_a_mode_change_waits_for_the_list_that_selects_it(
    music: Receiver, spotify: FakeReceiver
) -> None:
    # Live, 2026-12-05: after the re-read asked for the list, the tail of an
    # older one ended first, and the new list came a line every second or more.
    spotify.lag = 0.3
    change = asyncio.create_task(music.set_sound_mode("Multi Ch Stereo"))
    async with asyncio.timeout(3):
        while spotify.received.count("OPSML ?") < 2:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    for line in ("OPSML 070Matrix", "OPSML 081Virtual", "OPSML END"):
        spotify.push(line)
    assert await change == "Multi Ch Stereo"


async def test_a_mode_waits_for_the_list_after_an_input_change(
    music: Receiver, spotify: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Live, 2026-12-06: AirPlay switched the input to HEOS Music, which
    # reported its remembered mode 0.6 s later and the list that selects it
    # 6 s after that. The command for the mode it already had got no echo.
    monkeypatch.setattr("pydenonconnect.client.SOUND_MODE_TIMEOUT", 0.3)
    spotify.change("SIGAME")
    spotify.change_mode("MSSTEREO")
    async with asyncio.timeout(3):
        while music.state.get("MS") != "STEREO":  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    assert music.sound_mode() == "Dolby Audio - Dolby Surround"  # the old list
    assert await music.set_sound_mode("Stereo") == "Stereo"
    assert "MSSTEREO" not in spotify.received


async def test_a_mode_list_that_never_comes_leaves_the_old_selection(
    music: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pydenonconnect.client.SOUND_MODE_TIMEOUT", 0.2)
    monkeypatch.setitem(client_module.REFRESH_ON, "MS", ("CV?",))
    assert await music.set_sound_mode("Stereo") == "Dolby Audio - Dolby Surround"
    assert music.state.get("MS") == "STEREO"


async def test_the_current_mode_isnt_sent(music: Receiver, spotify: FakeReceiver) -> None:
    sent = len(spotify.received)
    assert await music.set_sound_mode("Dolby Audio - Dolby Surround") == (
        "Dolby Audio - Dolby Surround"
    )
    assert len(spotify.received) == sent


async def test_a_mode_not_offered_now_is_refused(music: Receiver) -> None:
    with pytest.raises(SoundModeError, match="not offered"):
        await music.set_sound_mode("Mono Movie")  # Movie group only


async def test_a_mode_with_no_known_command_is_refused(client: Receiver) -> None:
    # Dolby TrueHD input: the native decode mode has no verified command yet.
    assert "Dolby Audio - Dolby TrueHD" in client.sound_mode_list()
    with pytest.raises(SoundModeError, match="no known command"):
        await client.set_sound_mode("Dolby Audio - Dolby TrueHD")


async def test_an_ignored_mode_change_times_out(
    music: Receiver, spotify: FakeReceiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pydenonconnect.client.SOUND_MODE_TIMEOUT", 0.3)
    spotify.ignored.add("MSSTEREO")
    with pytest.raises(CommandTimeoutError):
        await music.set_sound_mode("Stereo")


async def test_next_and_previous_mode(music: Receiver, spotify: FakeReceiver) -> None:
    assert await music.next_sound_mode() == "DTS Neural:X"
    assert await music.previous_sound_mode() == "Dolby Audio - Dolby Surround"
    assert spotify.received.count("MSRIGHT") == 1
    assert spotify.received.count("MSLEFT") == 1


async def test_selecting_a_group_reads_it_back(music: Receiver, spotify: FakeReceiver) -> None:
    # The fake keeps the mode, as when the new group remembers the same one:
    # only the unasked SSSMG line shows the change.
    assert await music.set_sound_mode_group("MOV") == "MOV"
    assert music.sound_mode() == "Dolby Audio - Dolby Surround"
    assert "MSMOVIE" in spotify.received
    sent = len(spotify.received)
    assert await music.set_sound_mode_group("MOV") == "MOV"
    assert len(spotify.received) == sent


async def test_a_group_that_doesnt_change_raises(
    music: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(fake_receiver.GROUPS, "MSGAME", "MUS")
    monkeypatch.setattr("pydenonconnect.client.SOUND_MODE_TIMEOUT", 0.3)
    with pytest.raises(CommandTimeoutError):
        await music.set_sound_mode_group("GAM")


def test_every_listed_command_is_a_sound_mode_command() -> None:
    assert command_for("Stereo") == "MSSTEREO"
    assert command_for("Dolby Atmos/DSur") is None
    assert all(command.startswith("MS") for command in SOUND_MODE_COMMANDS.values())
