"""The receiver client: connect, resync, keep state, and send confirmed commands."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from .connection import Connection, _consume
from .parser import Event, Zone, parse
from .protocol import PORT, db_to_volume, volume_to_db
from .settings import NumberSetting, SelectSetting, Setting, SettingBlockedError, SwitchSetting
from .state import Change, State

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
SETTLE_TIME = 0.5
# How long resync waits for the answer to its last query before giving up.
SYNC_TIMEOUT = 15.0
DEFAULT_COMMAND_TIMEOUT = 2.0
DEFAULT_CONNECT_TIMEOUT = 10.0
RAW_QUIET_TIME = 0.3
# The longest a command may wait in the send queue before it counts as failed.
SEND_TIMEOUT = 30.0


class CommandTimeoutError(TimeoutError):
    """The receiver didn't confirm a command. It ignores commands that don't apply."""

    def __init__(self, command: str, timeout: float) -> None:
        super().__init__(f"receiver did not confirm {command!r} within {timeout} s")
        self.command = command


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
        self._lines = 0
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
        if self._resync_task is not None:
            self._resync_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._resync_task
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
        await self._settled()
        lines_before = self._lines
        last = RESYNC_QUERIES[-1][-1].rstrip("?").strip()
        answered = self._add_waiter(lambda event: event.raw.startswith(last))
        try:
            for group in RESYNC_QUERIES:
                for query in group:
                    _consume(self._connection.send(query))
            await self._connection.drain()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(answered.future), SYNC_TIMEOUT)
        finally:
            self._remove_waiter(answered)
        await asyncio.sleep(SETTLE_TIME)
        # A receiver that answered nothing isn't synced; the connection's
        # watchdog reconnects it.
        if self.connected and self._lines > lines_before:
            self.synced.set()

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
    # returns at once when the state already holds the value.

    async def set_power(self, on: bool, zone: Zone = Zone.MAIN) -> bool:
        if self.state.power(zone) is on:
            return on
        prefix = _zone_prefix(zone, "ZM")
        value = "ON" if on else "OFF"
        event = await self.set_value(f"{prefix}{value}", "ZM", zone, expect=value)
        return event.value == "ON"

    async def set_volume_db(self, db: float, zone: Zone = Zone.MAIN) -> float:
        """Set volume in dB, keeping half steps. Returns the volume the receiver reports.

        Any volume command also unmutes, so an unchanged volume isn't sent.
        """
        volume = db_to_volume(db)
        if self.state.volume_db(zone) == volume_to_db(volume):
            return volume_to_db(volume)
        prefix = _zone_prefix(zone, "MV")
        event = await self.set_value(f"{prefix}{volume}", "MV", zone)
        return volume_to_db(event.value)

    async def set_mute(self, muted: bool, zone: Zone = Zone.MAIN) -> bool:
        if self.state.muted(zone) is muted:
            return muted
        prefix = "MU" if zone is Zone.MAIN else f"{_zone_code(zone)}MU"
        value = "ON" if muted else "OFF"
        event = await self.set_value(f"{prefix}{value}", "MU", zone, expect=value)
        return event.value == "ON"

    async def set_source(self, source: str, zone: Zone = Zone.MAIN) -> str:
        if self.state.source(zone) == source:
            return source
        prefix = "SI" if zone is Zone.MAIN else _zone_code(zone)
        event = await self.set_value(f"{prefix}{source}", "SI", zone, expect=source)
        return event.value

    async def set_setting(self, setting: Setting, value: bool | float | str) -> str:
        """Change a setting and return the value the receiver reports.

        `value` is a bool for a switch, a number for a number setting and an
        option key for a select. Raises SettingBlockedError if the setting
        can't apply now, and CommandTimeoutError if the receiver ignores it.
        """
        encoded = _encode(setting, value, self.state)
        line = setting.command + encoded
        current = setting.raw(self.state)
        if current is not None and setting.read(self.state) == value:
            return current
        reason = setting.blocked(self.state)
        if reason:
            raise SettingBlockedError(setting, reason)
        timeout = self.command_timeout if setting.timeout is None else setting.timeout
        await self._settled()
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
                self._hold_until = asyncio.get_running_loop().time() + setting.settle
        return event.value

    async def _settled(self) -> None:
        """Wait out the settle time of the last slow setting."""
        delay = self._hold_until - asyncio.get_running_loop().time()
        if delay > 0:
            await asyncio.sleep(delay)

    async def set_speaker_preset(self, preset: int) -> int:
        """Switch speaker preset, then resync, because every calibration value changes."""
        event = await self.set_value(f"SPPR {preset}", "SPPR", expect=str(preset))
        await self.resync()
        return int(event.value)

    # Connection callbacks.

    def _on_line(self, line: str) -> None:
        self._lines += 1
        event = parse(line)
        changes = self.state.apply(event)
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
