"""The receiver client: connect, resync, keep state, and send confirmed commands."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from .connection import Connection, NotConnectedError, _consume
from .parser import LIST_CODES, Event, Zone, parse
from .protocol import PORT, db_to_volume, volume_to_db
from .settings import (
    SPEAKER_PRESET,
    NumberSetting,
    SelectSetting,
    Setting,
    SettingBlockedError,
    SwitchSetting,
)
from .sound_modes import GROUP_COMMANDS, NEXT_MODE, PREVIOUS_MODE, command_for
from .state import ORDERED_LISTS, Change, State

_LOGGER = logging.getLogger(__name__)

# Full sync on connect, in the order of docs/PROTOCOL.md section 4, using the
# query forms the X3700H answered in the captures (section 6).
RESYNC_QUERIES: tuple[tuple[str, ...], ...] = (
    ("PW?", "ZM?", "MV?", "MU?", "SI?", "SV?", "SD?", "MS?", "SSSMG ?", "MSQUICK ?", "SPPR ?"),
    (
        "Z2?",
        "Z2MU?",
        "Z2CS?",
        "Z2CV?",
        "Z2PSBAS ?",
        "Z2PSTRE ?",
        "Z2HPF?",
        "Z2HDA?",
        "Z2SLP?",
        "Z2STBY?",
        "Z2QUICK ?",
        "Z3?",
        "Z3MU?",
    ),
    ("SSFUN ?", "SSSOD ?", "SSQSNZMA ?", "OPSMLALL ?", "OPSML ?"),
    ("SSINFAISSIG ?", "SSINFAISFSV ?", "SSINFAISFOR ?", "SYSDA ?", "SYSMI ?"),
    (
        "SSSPC ?",
        "SSLEV ?",
        "CV?",
        "SSSDE ?",
        "SSCFR ?",
        "SSSWM ?",
        "SSLFL ?",
        "PSSWR ?",
        "PSSWL ?",
        "PSCLV ?",
        "PSLFE ?",
        "PSFRONT?",
    ),
    (
        "PSMULTEQ: ?",
        "PSDYNEQ ?",
        "PSREFLEV ?",
        "PSDYNVOL ?",
        "PSLFC ?",
        "PSCNTAMT ?",
        "PSGEQ ?",
        "PSHEQ ?",
    ),
    (
        "PSTONE CTRL ?",
        "PSBAS ?",
        "PSTRE ?",
        "PSLOM ?",
        "PSCINEMA EQ. ?",
        "PSCES ?",
        "PSNEURAL ?",
        "PSSPV ?",
        "PSSP: ?",
        "PSEFF ?",
        "PSDIC ?",
        "PSDRC ?",
        "PSRSTR ?",
        "PSDEL ?",
        "PSDELAY ?",
        "SSHOS ?",
        "PSIMAX ?",
        "PSIMAXAUD ?",
        "PSIMAXHPF ?",
        "PSIMAXLPF ?",
        "PSIMAXSWM ?",
    ),
    (
        "VSMONI ?",
        "VSASP ?",
        "VSSCH ?",
        "VSVPM ?",
        "VSAUDIO ?",
        "PV?",
        "PVCN ?",
        "PVBR ?",
        "PVST ?",
        "PVDNR ?",
        "PVENH ?",
    ),
    ("DIM ?", "ECO?", "SLP?", "STBY?", "TR?", "BTTX ?", "SSVCTZMA ?", "MNZST?", "MNMEN?"),
)
# The groups above by name, for re-reading part of the state.
CORE, ZONES, LISTS, SIGNAL, SPEAKERS, AUDYSSEY, SURROUND, VIDEO, SYSTEM = RESYNC_QUERIES
# What to re-read when the receiver reports a change made anywhere: the
# remote, the front panel, the app or this library (docs/PROTOCOL.md
# section 4). A speaker preset switch changes every calibration value; an
# input change brings its own stored settings; a sound mode change brings
# its own channels and list. None means a full resync.
REFRESH_ON: dict[str, tuple[str, ...] | None] = {
    "SPPR": None,
    "SI": ("SSSMG ?", *SIGNAL, *SPEAKERS, *AUDYSSEY, *SURROUND, *VIDEO),
    "MS": ("OPSML ?", *SIGNAL, *SPEAKERS),
    "SSINFAISSIG": ("OPSMLALL ?", "OPSML ?"),
    "SSINFAISFSV": ("OPSMLALL ?", "OPSML ?"),
    "SSINFAISFOR": ("OPSMLALL ?", "OPSML ?"),
}
# Wait this long after a trigger before re-reading. The receiver answers
# slowly while it switches mode or input (section 6), and changes that
# arrive together are read once.
REFRESH_DELAY = 1.0
# Commands wait at most this long for re-reads in progress. Live, a volume
# command after an input change went out about 6.5 s after the change, once
# its re-read was answered (docs/PROTOCOL.md section 6, switch-over check). A
# re-read that runs longer, or keeps finding new changes, mustn't hold
# commands back indefinitely.
REREAD_WAIT = 10.0
SETTLE_TIME = 0.5
# How long resync waits for the answer to its last query before giving up.
SYNC_TIMEOUT = 15.0
DEFAULT_COMMAND_TIMEOUT = 2.0
DEFAULT_CONNECT_TIMEOUT = 10.0
RAW_QUIET_TIME = 0.3
# The longest a command may wait in the send queue before it counts as failed.
SEND_TIMEOUT = 30.0
# A sound mode change answers slowly (docs/PROTOCOL.md section 6).
SOUND_MODE_TIMEOUT = 5.0
# After the main zone turns on from standby, the receiver ignores commands
# and queries until it reports PWON, 9 to 14 s later (docs/PROTOCOL.md
# section 6). Hold everything until then, or at most this long.
POWER_ON_TIMEOUT = 20.0
# It can also report PWON at once, before the ZMON echo. A PWON this soon
# after leaving standby is that one, not the end of start-up.
POWER_ON_EARLY = 2.0
# When another zone already had it on, there's no PWON to wait for: hold
# this long instead. Not measured.
POWER_ON_SETTLE = 8.0


class CommandTimeoutError(TimeoutError):
    """The receiver didn't confirm a command. It ignores commands that don't apply."""

    def __init__(self, command: str, timeout: float) -> None:
        super().__init__(f"receiver did not confirm {command!r} within {timeout} s")
        self.command = command


# Why a sound mode can't be selected.
NOT_OFFERED = "sound_mode_not_offered"
NO_COMMAND = "no_sound_mode_command"
_SOUND_MODE_REASONS = {
    NOT_OFFERED: "not offered for the current input and group",
    NO_COMMAND: "no known command",
}


class SoundModeError(ValueError):
    """A sound mode can't be selected: not offered now, or no known command for it."""

    def __init__(self, name: str, reason: str) -> None:
        super().__init__(f"can't select sound mode {name!r}: {_SOUND_MODE_REASONS[reason]}")
        self.name = name
        self.reason = reason


@dataclass(slots=True)
class _Waiter:
    matches: Callable[[Event], bool]
    future: asyncio.Future[Event]
    lines: list[str] = field(default_factory=list)
    # A setter's waiter counts lines only once its command is written.
    armed: bool = True


class Receiver:
    """A Denon or Marantz receiver over its IP control protocol.

    Push based: state updates arrive on the telnet connection and listeners
    are called with what changed. Setters return only after the receiver
    echoes the change, and raise CommandTimeoutError otherwise.
    """

    def __init__(
        self,
        host: str,
        port: int = PORT,
        *,
        command_timeout: float = DEFAULT_COMMAND_TIMEOUT,
        connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
        spacing: float | None = None,
    ) -> None:
        self.host = host
        self.state = State()
        self.command_timeout = command_timeout
        self._connection = Connection(
            host,
            port,
            self._on_line,
            self._on_connected,
            self._on_disconnected,
            spacing=spacing,
            connect_timeout=connect_timeout,
        )
        self._listeners: list[Callable[[list[Change]], None]] = []
        self._connection_listeners: list[Callable[[bool], None]] = []
        self._waiters: list[_Waiter] = []
        self._resync_task: asyncio.Task[None] | None = None
        # Commands wait until this loop time while the receiver settles.
        self._hold_until = 0.0
        # And until this time after the main zone turns on,
        self._power_hold_until = 0.0
        # or until PWON, when it was turned on from standby,
        self._awaiting_power = False
        # counting from this time.
        self._power_started = 0.0
        # When the receiver last reported leaving standby.
        self._left_standby = float("-inf")
        # Wakes _settled when a hold ends early.
        self._hold_ended = asyncio.Event()
        self._lines = 0
        # Re-reads waiting to run: queries, or every query when full.
        self._pending: set[str] = set()
        self._pending_full = False
        self._refresh_task: asyncio.Task[None] | None = None
        # Ordered lists already asked for again after one ended part-sent.
        self._requeried: set[str] = set()
        self.synced = asyncio.Event()

    @property
    def connected(self) -> bool:
        return self._connection.connected.is_set()

    async def connect(self, timeout: float = 30.0) -> None:
        """Connect and wait for the first full resync. Closes again on failure."""
        self._connection.start()
        try:
            await asyncio.wait_for(self.synced.wait(), timeout)
        except BaseException:
            await self.close()
            raise

    async def close(self) -> None:
        for task in (self._resync_task, self._refresh_task):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._pending.clear()
        self._pending_full = False
        await self._connection.stop()
        self.synced.clear()
        self._fail_waiters()

    def add_listener(self, listener: Callable[[list[Change]], None]) -> Callable[[], None]:
        """Call `listener` with each batch of changes. Returns a function that removes it."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def add_connection_listener(self, listener: Callable[[bool], None]) -> Callable[[], None]:
        """Call `listener` with True on connect and False on disconnect."""
        self._connection_listeners.append(listener)
        return lambda: self._connection_listeners.remove(listener)

    async def resync(self) -> None:
        """Query everything again, for example after a speaker preset switch.

        Done once the last query is answered. The receiver answers in order,
        but a busy one (in standby, just after power on) lags seconds behind,
        so a fixed wait after sending would miss the late replies.
        """
        lines_before = self._lines
        await self._query([query for group in RESYNC_QUERIES for query in group])
        await asyncio.sleep(SETTLE_TIME)
        # A receiver that answered nothing isn't synced; the connection's
        # watchdog reconnects it.
        if self.connected and self._lines > lines_before:
            self.synced.set()

    async def _query(self, queries: list[str]) -> None:
        """Send queries in order and wait, up to SYNC_TIMEOUT, for the last one's answer."""
        await self._settled(reread=False)
        answered = self._add_waiter(_answers(queries[-1]))
        try:
            for query in queries:
                _consume(self._connection.send(query))
            await self._connection.drain()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(answered.future), SYNC_TIMEOUT)
        finally:
            self._remove_waiter(answered)

    async def wait_refreshed(self) -> None:
        """Wait until every re-read the receiver's changes started has finished.

        Raises NotConnectedError if the client closes meanwhile.
        """
        while (task := self._refresh_task) is not None and not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                current = asyncio.current_task()
                if not task.cancelled() or (current is not None and current.cancelling()):
                    raise
                raise NotConnectedError("closed while re-reading") from None

    def _refresh(self, queries: tuple[str, ...] | None) -> None:
        """Re-read `queries` soon, or everything if None. Repeated calls combine."""
        if queries is None:
            self._pending_full = True
        else:
            self._pending.update(queries)
        if self._refresh_task is None or self._refresh_task.done():
            self._refresh_task = asyncio.create_task(self._run_refresh())

    async def _run_refresh(self) -> None:
        try:
            while self._pending or self._pending_full:
                await asyncio.sleep(REFRESH_DELAY)
                full, pending = self._pending_full, self._pending
                self._pending_full, self._pending = False, set()
                if full:
                    await self.resync()
                else:
                    # In resync order, which the receiver answers in.
                    await self._query(
                        [q for group in RESYNC_QUERIES for q in group if q in pending]
                    )
        except ConnectionError as error:
            _LOGGER.debug("re-read interrupted: %s", error)
            self._pending.clear()
            self._pending_full = False

    async def send_command(
        self, command: str, wait_for: str | None = None, timeout: float | None = None
    ) -> list[str]:
        """Send a raw line. If `wait_for` is given, return the lines starting with it.

        Collects matching lines until none arrives for a short time, so list
        replies come back whole. Raises CommandTimeoutError if none arrives.
        """
        timeout = self.command_timeout if timeout is None else timeout
        await self._settled()
        if wait_for is None:
            await self._written(command)
            return []
        prefix = wait_for
        waiter = self._add_waiter(lambda event: event.raw.startswith(prefix))
        try:
            await self._written(command)
            await asyncio.wait_for(asyncio.shield(waiter.future), timeout)
            while True:
                count = len(waiter.lines)
                await asyncio.sleep(RAW_QUIET_TIME)
                if len(waiter.lines) == count:
                    return list(waiter.lines)
        except TimeoutError:
            raise CommandTimeoutError(command, timeout) from None
        finally:
            self._remove_waiter(waiter)

    async def set_value(
        self,
        command: str,
        code: str,
        zone: Zone = Zone.MAIN,
        timeout: float | None = None,
        key: str | None = None,
        expect: str | None = None,
        *,
        hold: bool = True,
    ) -> Event:
        """Send a setter and wait for the receiver to report `code` for `zone`.

        For keyed codes such as CV, `key` picks the entry to wait for, and
        `expect` the value. Only lines that arrive after the command is
        written count: an older line for the same code, such as the previous
        sound mode the receiver reports first (docs/PROTOCOL.md section 1.1),
        doesn't confirm it. `hold` waits out a settling receiver first.
        """
        timeout = self.command_timeout if timeout is None else timeout
        if hold:
            await self._settled()
        waiter = self._add_waiter(
            lambda event: (
                event.code == code
                and event.zone == zone
                and (key is None or event.key == key)
                and (expect is None or event.value == expect)
            ),
            armed=False,
        )
        try:
            await self._written(command)
            waiter.armed = True
            return await asyncio.wait_for(waiter.future, timeout)
        except TimeoutError:
            raise CommandTimeoutError(command, timeout) from None
        finally:
            self._remove_waiter(waiter)

    async def _written(self, command: str) -> None:
        """Queue a command and wait until it's on the wire, within SEND_TIMEOUT."""
        sent = self._connection.send(command)
        try:
            await asyncio.wait_for(asyncio.shield(sent), SEND_TIMEOUT)
        except TimeoutError:
            _consume(sent)
            raise CommandTimeoutError(command, SEND_TIMEOUT) from None

    # Typed setters for the core controls.

    # The receiver ignores a command that sets the value it already has: no
    # echo, so the setter would time out (docs/PROTOCOL.md section 1.1, seen
    # live for power, mute, volume, input and settings). Each setter below
    # waits out any hold or re-read first, since a power-on or an input
    # change can bring new values, then returns without sending when the
    # state already holds the value. It then sends without settling again:
    # nothing awaits in between, and a second wait would restart the cap.

    async def set_power(self, on: bool, zone: Zone = Zone.MAIN) -> bool:
        await self._settled()
        if self.state.power(zone) is on:
            return on
        prefix = _zone_prefix(zone, "ZM")
        value = "ON" if on else "OFF"
        event = await self.set_value(f"{prefix}{value}", "ZM", zone, expect=value, hold=False)
        return event.value == "ON"

    async def set_volume_db(self, db: float, zone: Zone = Zone.MAIN) -> float:
        """Set volume in dB, keeping half steps. Returns the volume the receiver reports.

        Any volume command also unmutes, so an unchanged volume isn't sent.
        """
        volume = db_to_volume(db)
        await self._settled()
        if self.state.volume_db(zone) == volume_to_db(volume):
            return volume_to_db(volume)
        prefix = _zone_prefix(zone, "MV")
        event = await self.set_value(f"{prefix}{volume}", "MV", zone, hold=False)
        return volume_to_db(event.value)

    async def set_mute(self, muted: bool, zone: Zone = Zone.MAIN) -> bool:
        await self._settled()
        if self.state.muted(zone) is muted:
            return muted
        prefix = "MU" if zone is Zone.MAIN else f"{_zone_code(zone)}MU"
        value = "ON" if muted else "OFF"
        event = await self.set_value(f"{prefix}{value}", "MU", zone, expect=value, hold=False)
        return event.value == "ON"

    async def set_source(self, source: str, zone: Zone = Zone.MAIN) -> str:
        await self._settled()
        if self.state.source(zone) == source:
            return source
        prefix = "SI" if zone is Zone.MAIN else _zone_code(zone)
        event = await self.set_value(f"{prefix}{source}", "SI", zone, expect=source, hold=False)
        return event.value

    async def set_setting(self, setting: Setting, value: bool | float | str) -> str:
        """Change a setting and return the value the receiver reports.

        `value` is a bool for a switch, a number for a number setting and an
        option key for a select. Raises SettingBlockedError if the setting
        can't apply now, and CommandTimeoutError if the receiver ignores it.
        """
        # Settle first: an input change brings the input's own values, such as
        # lip sync, and the gates read the state too. Nothing below awaits
        # before the command is queued, so no other hold can start meanwhile.
        await self._settled()
        encoded = _encode(setting, value, self.state)
        line = setting.command + encoded
        current = setting.raw(self.state)
        if current is not None and setting.read(self.state) == value:
            return current
        reason = setting.blocked(self.state)
        if reason:
            raise SettingBlockedError(setting, reason)
        timeout = self.command_timeout if setting.timeout is None else setting.timeout
        if setting.settle:
            # Hold every other command from now: one sent while the receiver
            # is switching can stop it answering (docs/PROTOCOL.md section 6).
            loop = asyncio.get_running_loop()
            self._hold_until = loop.time() + SEND_TIMEOUT + timeout + setting.settle
        try:
            event = await self.set_value(
                line,
                setting.code,
                timeout=timeout,
                zone=setting.zone,
                key=setting.map_key or None,
                expect=encoded,
                hold=False,
            )
        except CommandTimeoutError as error:
            if setting.unconfirmed:
                raise SettingBlockedError(setting, setting.unconfirmed, line) from error
            raise
        finally:
            if setting.settle:
                # Even after a timeout the receiver may still be switching.
                # Commands waiting for the longer hold look again.
                self._hold_until = asyncio.get_running_loop().time() + setting.settle
                self._hold_ended.set()
        trigger = REFRESH_ON.get(setting.code, ()) if setting.zone is Zone.MAIN else ()
        if trigger != ():
            # Return once the receiver's new values are read, not before.
            self._refresh(trigger)
            await self.wait_refreshed()
        return event.value

    async def _settled(self, reread: bool = True) -> None:
        """Wait out the settle time of the last slow setting, or a power-on.

        Commands (`reread`) also wait for any re-read in progress, for at
        most REREAD_WAIT. One starts when the receiver reports an input, sound
        mode or preset change, as its start-up report after a power-on does.
        While it switches, the receiver ignores a command sent at once, and
        while it answers the re-read it confirms one in 4 s or more
        (docs/PROTOCOL.md section 6). The re-read's own queries mustn't wait
        for themselves.

        Returns only when the holds and the re-read are clear together, so a
        hold that starts during the re-read is waited out too.
        """
        loop = asyncio.get_running_loop()
        reread_until: float | None = None
        while True:
            delay = max(self._hold_until, self._power_hold_until) - loop.time()
            if delay > 0:
                self._hold_ended.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._hold_ended.wait(), delay)
                continue
            task = self._refresh_task
            if not reread or task is None or task.done():
                return
            # Counted from this command's own wait: one re-read task can run
            # for long, held by a power-on and extended by later changes.
            if reread_until is None:
                reread_until = loop.time() + REREAD_WAIT
            remaining = reread_until - loop.time()
            if remaining <= 0:
                return
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.wait_refreshed(), remaining)

    async def set_speaker_preset(self, preset: int) -> int:
        """Switch speaker preset and return once every value is read again.

        A preset carries its own calibration: levels, distances, crossovers,
        subwoofer count (docs/PROTOCOL.md section 6).
        """
        return int(await self.set_setting(SPEAKER_PRESET, f"preset_{preset}"))

    # Sound modes. The receiver names the modes it offers now in OPSML, and
    # reports the active one with a status string in MS that often differs
    # from both the name and the command (docs/PROTOCOL.md section 3.4).

    def sound_mode(self) -> str | None:
        """The selected mode's name, as the receiver lists it."""
        return next((mode.name for mode in self.state.sound_modes() if mode.selected), None)

    def sound_mode_list(self) -> list[str]:
        """The names of the modes the receiver offers for the current input and group.

        Each name once: with no signal the receiver lists placeholder slots
        under the same name (docs/PROTOCOL.md section 6).
        """
        return list(dict.fromkeys(mode.name for mode in self.state.sound_modes()))

    async def set_sound_mode(self, name: str) -> str | None:
        """Select a mode by its name. Returns the mode selected after the change.

        Raises SoundModeError if the receiver doesn't offer the mode now or
        no command for it is known, and CommandTimeoutError if it ignores it.

        Waits first for any hold or re-read in progress. After an input
        change the receiver reports the input's remembered mode (MS) seconds
        before the list that selects it, and it doesn't echo a command for
        the mode it already has (docs/PROTOCOL.md section 6, switch-over
        check). After a power-on the list is the standby one until then.
        """
        await self._settled()
        if name == self.sound_mode():
            return name
        if name not in self.sound_mode_list():
            raise SoundModeError(name, NOT_OFFERED)
        command = command_for(name)
        if command is None:
            raise SoundModeError(name, NO_COMMAND)
        await self._change_mode(command, expect=name, settled=True)
        return self.sound_mode()

    async def set_sound_mode_group(self, group: str) -> str:
        """Select a sound mode group: MOV, MUS, GAM or PUR.

        The receiver reports the new group unasked, but SSSMG is read back
        too: the group is the change asked for, not the mode.
        """
        await self._settled()
        if self.state.get("SSSMG") == group:
            return group
        command = GROUP_COMMANDS[group]
        # Confirmed by the group report: the group's remembered mode may be
        # the mode already selected, and then MS doesn't change.
        await self._change_mode(
            command,
            ("SSSMG ?",),
            confirm=lambda event: (
                (event.code, event.zone, event.value) == ("SSSMG", Zone.MAIN, group)
            ),
            settled=True,
        )
        if self.state.get("SSSMG") != group:
            raise CommandTimeoutError(command, SOUND_MODE_TIMEOUT)
        return group

    async def next_sound_mode(self) -> str | None:
        await self._change_mode(NEXT_MODE)
        return self.sound_mode()

    async def previous_sound_mode(self) -> str | None:
        await self._change_mode(PREVIOUS_MODE)
        return self.sound_mode()

    async def _change_mode(
        self,
        command: str,
        extra: tuple[str, ...] = (),
        expect: str | None = None,
        confirm: Callable[[Event], bool] | None = None,
        *,
        settled: bool = False,
    ) -> None:
        """Send a sound mode command, wait for the new mode, then for the new mode list.

        The receiver may report the old mode first and then the new one (FY23
        rule F), so the first MS line confirms only if its value changed;
        `confirm` replaces that test. The mode list follows slowly, a line
        every second or more (docs/PROTOCOL.md section 6), so this waits for
        a whole list that selects `expect`, or for any whole list when
        `expect` is None, up to SOUND_MODE_TIMEOUT. `settled` says the
        caller has just waited out holds and re-reads.
        """
        if not settled:
            await self._settled()
        # Read after settling: an input change brings its remembered mode.
        old = self.state.get("MS")
        seen = 0

        def new_mode(event: Event) -> bool:
            nonlocal seen
            if event.code != "MS" or event.zone is not Zone.MAIN:
                return False
            seen += 1
            return event.value != old or seen > 1

        waiter = self._add_waiter(confirm or new_mode, armed=False)
        try:
            await self._written(command)
            waiter.armed = True
            await asyncio.wait_for(waiter.future, SOUND_MODE_TIMEOUT)
        except TimeoutError:
            raise CommandTimeoutError(command, SOUND_MODE_TIMEOUT) from None
        finally:
            self._remove_waiter(waiter)
        listed = self._add_waiter(
            lambda event: (
                event.code == "OPSML"
                and event.end
                and self.state.list_whole("OPSML")
                and (expect is None or self.sound_mode() == expect)
            )
        )
        try:
            trigger = REFRESH_ON["MS"]
            assert trigger is not None
            self._refresh((*trigger, *extra))
            await self.wait_refreshed()
            if not listed.future.done():
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(asyncio.shield(listed.future), SOUND_MODE_TIMEOUT)
        finally:
            self._remove_waiter(listed)

    # Connection callbacks.

    def _on_line(self, line: str) -> None:
        self._lines += 1
        event = parse(line)
        before = self.state.get(event.code, event.zone) if event.code else None
        changes = self.state.apply(event)
        if event.code in ("PW", "ZM"):
            self._track_power_on(event, before)
        for waiter in list(self._waiters):
            if waiter.armed and waiter.matches(event):
                waiter.lines.append(line)
                if not waiter.future.done():
                    waiter.future.set_result(event)
        if changes:
            for listener in list(self._listeners):
                try:
                    listener(changes)
                except Exception:
                    _LOGGER.exception("listener failed")
        self._check_refresh(event, bool(changes), before)

    def _track_power_on(self, event: Event, before: str | None) -> None:
        """Hold commands while the receiver starts up, here or anywhere else.

        Any zone turning on from standby starts it up: Zone 2 shows the same
        early and late PWON and the same ignored commands as the main zone
        (docs/PROTOCOL.md section 6, Zone 2 check).
        """
        now = asyncio.get_running_loop().time()
        if (event.code, event.value) == ("PW", "STANDBY") or (
            (event.code, event.zone, event.value) == ("ZM", Zone.MAIN, "OFF")
        ):
            # Turned off before it finished starting up: nothing to wait for.
            if self._awaiting_power or self._power_hold_until > now:
                self._end_power_hold()
            return
        if event.code == "PW":
            if before == "STANDBY":
                self._left_standby = now
            if self._awaiting_power and now - self._power_started >= POWER_ON_EARLY:
                # Reported unasked once it has started up.
                self._end_power_hold()
            return
        if (before, event.value) != ("OFF", "ON"):
            return
        recent = now - self._left_standby < POWER_ON_EARLY
        if recent or self.state.get("PW") != "ON":
            # From standby: hold until the late PWON.
            self._awaiting_power = True
            self._power_started = self._left_standby if recent else now
            self._power_hold_until = self._power_started + POWER_ON_TIMEOUT
        elif event.zone is Zone.MAIN:
            # Another zone had it on: there's no PWON to wait for.
            self._power_hold_until = now + POWER_ON_SETTLE

    def _end_power_hold(self) -> None:
        self._awaiting_power = False
        self._power_hold_until = 0.0
        self._hold_ended.set()

    def _check_refresh(self, event: Event, changed: bool, before: str | None) -> None:
        """Start a re-read when the receiver reports a change that moves other values.

        Not before the first sync, and not for a code's first report.
        """
        if event.code in ORDERED_LISTS:
            if not event.end or event.zone is not Zone.MAIN or not self.synced.is_set():
                return
            if not self.state.list_whole(event.code):
                # Only its tail arrived, or two versions mixed: ask once more.
                if event.code not in self._requeried:
                    self._requeried.add(event.code)
                    self._refresh((f"{event.code} ?",))
                return
            self._requeried.discard(event.code)
            if event.code == "OPSMLALL" and changed:
                # Pushed whole every few seconds while playing; re-read the
                # current list only when the full list really changed.
                self._refresh(("OPSML ?",))
            return
        if not changed or before is None or event.zone is not Zone.MAIN:
            return
        if event.code in REFRESH_ON and self.synced.is_set():
            self._refresh(REFRESH_ON[event.code])

    def _on_connected(self) -> None:
        if self._resync_task is not None:
            self._resync_task.cancel()
        self._resync_task = asyncio.create_task(self._resync_after_connect())
        self._notify_connection(True)

    async def _resync_after_connect(self) -> None:
        try:
            await self.resync()
        except ConnectionError as error:
            _LOGGER.debug("resync interrupted: %s", error)

    def _on_disconnected(self) -> None:
        self.synced.clear()
        self.state.reset_partial_lists()
        self._fail_waiters()
        self._notify_connection(False)

    def _notify_connection(self, connected: bool) -> None:
        for listener in list(self._connection_listeners):
            try:
                listener(connected)
            except Exception:
                _LOGGER.exception("connection listener failed")

    def _add_waiter(self, matches: Callable[[Event], bool], *, armed: bool = True) -> _Waiter:
        waiter = _Waiter(matches, asyncio.get_running_loop().create_future(), armed=armed)
        self._waiters.append(waiter)
        return waiter

    def _remove_waiter(self, waiter: _Waiter) -> None:
        if waiter in self._waiters:
            self._waiters.remove(waiter)

    def _fail_waiters(self) -> None:
        for waiter in self._waiters:
            if not waiter.future.done():
                waiter.future.set_exception(ConnectionError("connection lost"))
                # Mark it retrieved: a waiter nobody awaits any more mustn't log.
                waiter.future.exception()


def _answers(query: str) -> Callable[[Event], bool]:
    """Match the line that completes the answer to `query`: a list's END, else its code."""
    stem = query.rstrip("?").strip()
    code = parse(stem).code
    if code is None:
        return lambda event: event.raw.startswith(stem)
    if code in LIST_CODES:
        return lambda event: event.code == code and event.end
    return lambda event: event.code == code


def _encode(setting: Setting, value: bool | float | str, state: State) -> str:
    if isinstance(setting, SwitchSetting) and isinstance(value, bool):
        return setting.encode(value)
    if isinstance(setting, SelectSetting) and isinstance(value, str):
        return setting.encode_option(value, state)
    if isinstance(setting, NumberSetting) and isinstance(value, int | float):
        return setting.encode(value)
    raise TypeError(f"{value!r} doesn't suit {setting.key}")


def _zone_code(zone: Zone) -> str:
    return {Zone.ZONE2: "Z2", Zone.ZONE3: "Z3"}[zone]


def _zone_prefix(zone: Zone, main: str) -> str:
    """Return the command prefix: "ZM" or "MV" for the main zone, "Z2" for Zone 2."""
    return main if zone is Zone.MAIN else _zone_code(zone)
