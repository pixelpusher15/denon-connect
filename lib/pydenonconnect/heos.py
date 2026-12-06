"""A small client for the HEOS CLI: now playing and transport for the receiver's own player.

The HEOS CLI is a second protocol on TCP port 1255 that carries network audio
(docs/protocol/HEOS.md). This client follows one player, the receiver's own,
reads what it plays and sends it transport commands. It never signs in,
groups, browses or edits the queue, and it leaves volume and mute to the
telnet connection.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime

_LOGGER = logging.getLogger(__name__)

HEOS_PORT = 1255
LINE_END = b"\r\n"

BACKOFF_START = 1.0
BACKOFF_MAX = 60.0
CONNECT_TIMEOUT = 10.0
# The spec gives no idle timeout. With no line for this long, send a heart
# beat; with no reply to it within the command timeout, reconnect.
IDLE_TIME = 60.0
# The CLI sleeps until the first connection and can fail early commands while
# it finds the players (docs/protocol/HEOS.md section 1), so get_players is
# tried this many times.
PLAYERS_ATTEMPTS = 5
PLAYERS_RETRY_DELAY = 1.0
# A line longer than this means the other end isn't a HEOS CLI.
MAX_LINE = 65536

UNDER_PROCESS = "command under process"
REPEAT_MODES = ("off", "on_all", "on_one")

# The spec encodes exactly these three characters inside values, in commands
# and in every field of a response (spec section 3.1 and 3.2).
_ENCODED = re.compile("%(25|26|3D)", re.IGNORECASE)
_DECODED = {"25": "%", "26": "&", "3D": "="}


class HeosError(Exception):
    """The HEOS CLI answered a command with result=fail."""

    def __init__(self, text: str, *, command: str = "", eid: int | None = None) -> None:
        detail = f" (error {eid})" if eid is not None else ""
        super().__init__(f"HEOS {command or 'command'} failed: {text}{detail}")
        self.eid = eid
        self.text = text
        self.command = command


class HeosNotConnectedError(HeosError):
    """There's no connection to the HEOS CLI, or the receiver's player isn't known yet."""

    def __init__(self, text: str, *, command: str = "") -> None:
        super().__init__(text, command=command)


@dataclass(frozen=True, slots=True)
class NowPlaying:
    """What the receiver's HEOS player is doing, as the CLI reports it."""

    state: str | None = None
    media_type: str | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    station: str | None = None
    image_url: str | None = None
    source_id: int | None = None
    duration: float | None = None
    position: float | None = None
    position_updated: datetime | None = None
    repeat: str | None = None
    shuffle: bool | None = None


@dataclass(frozen=True, slots=True)
class _Media:
    """The fields of NowPlaying that come from get_now_playing_media."""

    media_type: str | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    station: str | None = None
    image_url: str | None = None
    source_id: int | None = None

    def apply(self, now_playing: NowPlaying) -> NowPlaying:
        return replace(
            now_playing,
            media_type=self.media_type,
            title=self.title,
            artist=self.artist,
            album=self.album,
            station=self.station,
            image_url=self.image_url,
            source_id=self.source_id,
        )


def decode(value: str) -> str:
    """Undo the CLI's encoding of `%`, `&` and `=`, and leave anything else alone."""
    return _ENCODED.sub(lambda match: _DECODED[match.group(1).upper()], value)


def encode(value: str) -> str:
    """Encode `%`, `&` and `=` the way the CLI expects inside a value."""
    return value.replace("%", "%25").replace("&", "%26").replace("=", "%3D")


def parse_message(message: str) -> dict[str, str]:
    """Split a `message` string such as `pid=1&state=play` into decoded fields.

    A part without `=` becomes a key with an empty value. The spec's own
    examples have a stray `&&`, so empty parts are skipped.
    """
    result: dict[str, str] = {}
    for part in message.split("&"):
        if part:
            key, _, value = part.partition("=")
            result[decode(key).strip()] = decode(value)
    return result


def build_command(command: str, params: Mapping[str, str | int] | None = None) -> str:
    """Return the command line, without its line end, for `group/command` and its arguments."""
    line = f"heos://{command}"
    if params:
        line += "?" + "&".join(f"{key}={encode(str(value))}" for key, value in params.items())
    if not all(" " <= char <= "~" for char in line):
        raise ValueError(f"not a valid HEOS command: {line!r}")
    return line


@dataclass(frozen=True, slots=True)
class _Reply:
    message: dict[str, str]
    payload: object


@dataclass(slots=True)
class _Pending:
    command: str
    pid: str | None
    future: asyncio.Future[_Reply]


class HeosClient:
    """The receiver's own player over the HEOS CLI.

    Call `start` to connect in the background; the client reconnects with
    backoff until `close`. `available` is true while connected and the
    receiver's player is known. Listeners are called after any change to
    `now_playing` or to `available`. A listener that raises is logged and
    never stops the client.
    """

    def __init__(
        self,
        host: str,
        *,
        serial: str | None = None,
        port: int = HEOS_PORT,
        command_timeout: float = 5.0,
    ) -> None:
        self.host = host
        self.port = port
        self.serial = serial
        self.command_timeout = command_timeout
        self._runner: asyncio.Task[None] | None = None
        self._writer: asyncio.StreamWriter | None = None
        # Counts connections, so a command queued in one is never sent in the next.
        self._session = 0
        self._pid: int | None = None
        self._now_playing = NowPlaying()
        self._listeners: list[Callable[[], None]] = []
        self._lock = asyncio.Lock()
        self._pending: _Pending | None = None
        self._last_line = 0.0
        self._heard = False
        # Work the read loop hands to the session's worker, which may wait on replies.
        self._wake = asyncio.Event()
        self._want_players = False
        self._want_media = False

    @property
    def available(self) -> bool:
        return self._writer is not None and self._pid is not None

    @property
    def pid(self) -> int | None:
        return self._pid

    @property
    def now_playing(self) -> NowPlaying:
        return self._now_playing

    def start(self) -> None:
        """Start connecting in the background. An unreachable host is retried, never raised."""
        if self._runner is None:
            self._runner = asyncio.create_task(self._run(), name=f"heos {self.host}")

    async def close(self) -> None:
        runner, self._runner = self._runner, None
        if runner is not None:
            runner.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await runner

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call `listener` after any change. Returns a function that removes it."""
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    # Transport. Each returns once the CLI answers with success.

    async def play(self) -> None:
        await self._player_command("player/set_play_state", {"state": "play"})

    async def pause(self) -> None:
        await self._player_command("player/set_play_state", {"state": "pause"})

    async def stop(self) -> None:
        await self._player_command("player/set_play_state", {"state": "stop"})

    async def next_track(self) -> None:
        await self._player_command("player/play_next")

    async def previous_track(self) -> None:
        await self._player_command("player/play_previous")

    async def set_play_mode(
        self, *, repeat: str | None = None, shuffle: bool | None = None
    ) -> None:
        """Set repeat, shuffle or both. A value left out keeps the current one.

        The command takes both values (spec section 4.2.14), so when one is
        left out and not yet known, the current mode is read first.
        """
        if repeat is not None and repeat not in REPEAT_MODES:
            raise ValueError(f"repeat must be one of {REPEAT_MODES}, not {repeat!r}")
        if repeat is None and shuffle is None:
            return
        current_repeat = self._now_playing.repeat
        current_shuffle = self._now_playing.shuffle
        if (repeat is None and current_repeat is None) or (
            shuffle is None and current_shuffle is None
        ):
            mode = (await self._player_command("player/get_play_mode")).message
            current_repeat = mode.get("repeat") or None
            current_shuffle = _on_off(mode.get("shuffle"))
        new_repeat = current_repeat if repeat is None else repeat
        new_shuffle = current_shuffle if shuffle is None else shuffle
        if new_repeat is None or new_shuffle is None:
            raise HeosError("the current play mode is unknown", command="player/set_play_mode")
        await self._player_command(
            "player/set_play_mode",
            {"repeat": new_repeat, "shuffle": "on" if new_shuffle else "off"},
        )
        # No repeat or shuffle event follows a change made over the CLI
        # itself (docs/protocol/HEOS.md), so a success reply updates it here.
        with self._changes():
            self._now_playing = replace(self._now_playing, repeat=new_repeat, shuffle=new_shuffle)

    async def _player_command(
        self, command: str, params: Mapping[str, str | int] | None = None
    ) -> _Reply:
        pid = self._pid
        if not self.available or pid is None:
            raise HeosNotConnectedError(
                f"the HEOS player on {self.host} isn't available", command=command
            )
        return await self._command(self._session, command, {"pid": pid, **(params or {})})

    async def _command(
        self, session: int, command: str, params: Mapping[str, str | int] | None = None
    ) -> _Reply:
        """Send one command and return its reply. One command is in flight at a time.

        Raises HeosError for result=fail, HeosNotConnectedError when the
        connection is gone or was replaced, and TimeoutError with no reply.
        """
        line = build_command(command, params)
        async with self._lock:
            writer = self._writer
            if writer is None or session != self._session:
                raise HeosNotConnectedError(
                    f"not connected to HEOS on {self.host}", command=command
                )
            future: asyncio.Future[_Reply] = asyncio.get_running_loop().create_future()
            future.add_done_callback(_retrieve)
            pid = params.get("pid") if params else None
            pending = _Pending(command, None if pid is None else str(pid), future)
            self._pending = pending
            try:
                async with asyncio.timeout(self.command_timeout):
                    try:
                        writer.write(line.encode("ascii") + LINE_END)
                        await writer.drain()
                    except OSError as error:
                        raise HeosNotConnectedError(
                            f"lost HEOS connection to {self.host}", command=command
                        ) from error
                    return await future
            except TimeoutError:
                raise TimeoutError(
                    f"no reply to {command} from HEOS on {self.host} within "
                    f"{self.command_timeout} s"
                ) from None
            finally:
                if self._pending is pending:
                    self._pending = None

    # The connection.

    async def _run(self) -> None:
        backoff = BACKOFF_START
        while True:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port), CONNECT_TIMEOUT
                )
            except (OSError, TimeoutError, ValueError) as error:
                _LOGGER.debug("HEOS connect to %s failed: %s", self.host, error)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, BACKOFF_MAX)
                continue
            heard = await self._run_session(reader, writer)
            # Start the backoff over only after a session the CLI talked in;
            # one that accepts and closes at once backs off like a failure.
            backoff = BACKOFF_START if heard else min(backoff * 2, BACKOFF_MAX)
            await asyncio.sleep(backoff)

    async def _run_session(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> bool:
        """Run one connected session. Returns whether the CLI sent anything."""
        self._session += 1
        session = self._session
        self._writer = writer
        self._last_line = 0.0
        self._heard = False
        self._want_players = self._want_media = False
        self._wake.clear()
        _LOGGER.debug("connected to HEOS on %s:%s", self.host, self.port)
        tasks = {
            asyncio.create_task(self._read(reader)),
            asyncio.create_task(self._watch(session)),
            asyncio.create_task(self._work(session)),
        }
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if not task.cancelled() and task.exception() is not None:
                    _LOGGER.warning("HEOS connection to %s failed: %s", self.host, task.exception())
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            with self._changes():
                self._writer = None
                self._pid = None
                self._now_playing = NowPlaying()
            pending, self._pending = self._pending, None
            if pending is not None and not pending.future.done():
                pending.future.set_exception(
                    HeosNotConnectedError(
                        f"lost HEOS connection to {self.host}", command=pending.command
                    )
                )
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()
        _LOGGER.debug("lost HEOS connection to %s, reconnecting", self.host)
        return self._heard

    async def _read(self, reader: asyncio.StreamReader) -> None:
        loop = asyncio.get_running_loop()
        buffer = b""
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                return
            buffer += chunk
            *lines, buffer = buffer.split(b"\n")
            if len(buffer) > MAX_LINE:
                raise ConnectionError(f"no line end in {len(buffer)} bytes")
            for raw in lines:
                line = raw.decode("utf8", errors="replace").strip()
                if line:
                    self._last_line = loop.time()
                    self._heard = True
                    self._on_line(line)

    async def _watch(self, session: int) -> None:
        """End the session when the CLI doesn't answer a heart beat after a quiet spell."""
        loop = asyncio.get_running_loop()
        started = loop.time()
        while True:
            idle = loop.time() - max(self._last_line, started)
            if idle < IDLE_TIME:
                await asyncio.sleep(IDLE_TIME - idle)
                continue
            try:
                await self._command(session, "system/heart_beat")
            except (TimeoutError, HeosNotConnectedError) as error:
                raise ConnectionError(f"no heart beat from HEOS on {self.host}") from error
            except HeosError:
                pass  # A failed heart beat still shows the CLI is there.

    async def _work(self, session: int) -> None:
        """Start up, then do the work events ask for, one job at a time."""
        await self._start_up(session)
        while True:
            await self._wake.wait()
            self._wake.clear()
            if self._want_players:
                self._want_players = False
                await self._guard(self._resolve(session))
            if self._want_media:
                self._want_media = False
                await self._guard(self._refresh_media(session))

    async def _guard(self, job: Awaitable[None]) -> None:
        try:
            await job
        except (HeosError, TimeoutError) as error:
            _LOGGER.debug("HEOS update from %s failed: %s", self.host, error)

    async def _start_up(self, session: int) -> None:
        """Read the player in the order the spec suggests, then turn on events."""
        await self._try(session, "system/register_for_change_events", {"enable": "off"})
        await self._resolve(session)
        await self._command(session, "system/register_for_change_events", {"enable": "on"})

    async def _resolve(self, session: int) -> None:
        """Find the receiver's player and, when it's new, read everything about it."""
        pid = self._choose(await self._get_players(session))
        if pid is None:
            _LOGGER.debug("no HEOS player on %s matches the receiver", self.host)
            with self._changes():
                self._pid = None
                self._now_playing = NowPlaying()
            return
        if pid == self._pid:
            return
        state = (await self._try(session, "player/get_play_state", {"pid": pid})).message
        media = await self._fetch_media(session, pid)
        mode = (await self._try(session, "player/get_play_mode", {"pid": pid})).message
        with self._changes():
            self._pid = pid
            self._now_playing = media.apply(
                NowPlaying(
                    state=state.get("state") or None,
                    repeat=mode.get("repeat") or None,
                    shuffle=_on_off(mode.get("shuffle")),
                )
            )

    async def _get_players(self, session: int) -> list[Mapping[str, object]]:
        """Return the player records, retrying while the CLI is still waking up."""
        for attempt in range(1, PLAYERS_ATTEMPTS + 1):
            last = attempt == PLAYERS_ATTEMPTS
            try:
                reply = await self._command(session, "player/get_players")
            except HeosError as error:
                if last or isinstance(error, HeosNotConnectedError):
                    raise
                _LOGGER.debug("HEOS get_players on %s failed, retrying: %s", self.host, error)
            else:
                payload = reply.payload if isinstance(reply.payload, list) else []
                players = [player for player in payload if isinstance(player, Mapping)]
                if players or last:
                    return players
            await asyncio.sleep(PLAYERS_RETRY_DELAY)
        raise AssertionError("unreachable")  # pragma: no cover

    def _choose(self, players: list[Mapping[str, object]]) -> int | None:
        """Pick the receiver's pid: by serial, else by IP, else the only player."""
        candidates = [
            (pid, player) for player in players if (pid := _int(player.get("pid"))) is not None
        ]
        if self.serial:
            for pid, player in candidates:
                if _text(player.get("serial")) == self.serial.strip():
                    return pid
        for pid, player in candidates:
            if _text(player.get("ip")) == self.host:
                return pid
        if len(candidates) == 1:
            return candidates[0][0]
        return None

    async def _fetch_media(self, session: int, pid: int) -> _Media:
        """Return the media fields; all None when the CLI has nothing or refuses."""
        reply = await self._try(session, "player/get_now_playing_media", {"pid": pid})
        return _media(reply.payload)

    async def _refresh_media(self, session: int) -> None:
        pid = self._pid
        if pid is None:
            return
        try:
            media = await self._fetch_media(session, pid)
        except TimeoutError:
            media = _Media()
        # Only this worker changes the pid while connected, so it's still ours.
        current = self._now_playing
        updated = media.apply(current)
        if updated != current:
            # A new item: the old progress doesn't apply to it.
            updated = replace(updated, duration=None, position=None, position_updated=None)
        with self._changes():
            self._now_playing = updated

    async def _try(
        self, session: int, command: str, params: Mapping[str, str | int] | None = None
    ) -> _Reply:
        """Send a command, turning a fail reply into an empty one."""
        try:
            return await self._command(session, command, params)
        except HeosError as error:
            if isinstance(error, HeosNotConnectedError):
                raise
            _LOGGER.debug("HEOS on %s refused %s: %s", self.host, command, error)
            return _Reply({}, None)

    # Lines from the CLI.

    def _on_line(self, line: str) -> None:
        try:
            data = json.loads(line)
        except ValueError:
            _LOGGER.debug("ignoring a HEOS line that isn't JSON: %r", line[:200])
            return
        heos = data.get("heos") if isinstance(data, dict) else None
        if not isinstance(heos, dict) or not isinstance(heos.get("command"), str):
            _LOGGER.debug("ignoring a HEOS line without a command: %r", line[:200])
            return
        command = heos["command"].strip()
        message = heos.get("message")
        message = message if isinstance(message, str) else ""
        if command.startswith("event/"):
            self._on_event(command.removeprefix("event/"), parse_message(message))
        else:
            self._on_reply(command, heos.get("result"), message, data.get("payload"))

    def _on_reply(self, command: str, result: object, message: str, payload: object) -> None:
        pending = self._pending
        if pending is None or pending.future.done() or command != pending.command:
            _LOGGER.debug("ignoring an unexpected HEOS reply to %s", command)
            return
        if result != "fail" and message.strip().startswith(UNDER_PROCESS):
            return  # Provisional: the real reply follows with the same command.
        fields = parse_message(message)
        if pending.pid is not None and fields.get("pid", pending.pid) != pending.pid:
            _LOGGER.debug("ignoring a HEOS reply to %s for another player", command)
            return
        if result == "fail":
            pending.future.set_exception(
                HeosError(
                    fields.get("text") or "command failed",
                    command=command,
                    eid=_int(fields.get("eid")),
                )
            )
        else:
            pending.future.set_result(_Reply(fields, payload))

    def _on_event(self, name: str, fields: dict[str, str]) -> None:
        if name == "players_changed":
            self._want_players = True
            self._wake.set()
            return
        if self._pid is None or _int(fields.get("pid")) != self._pid:
            return
        current = self._now_playing
        updated = current
        if name == "player_state_changed":
            updated = replace(current, state=fields.get("state") or None)
        elif name == "player_now_playing_changed":
            self._want_media = True
            self._wake.set()
        elif name == "player_now_playing_progress":
            updated = _progress(current, fields)
        elif name == "repeat_mode_changed" and fields.get("repeat"):
            updated = replace(current, repeat=fields["repeat"])
        elif name == "shuffle_mode_changed":
            shuffle = _on_off(fields.get("shuffle"))
            if shuffle is not None:
                updated = replace(current, shuffle=shuffle)
        with self._changes():
            self._now_playing = updated

    # Listeners.

    @contextlib.contextmanager
    def _changes(self) -> Iterator[None]:
        """Notify listeners if `available` or `now_playing` changed inside the block."""
        before = (self.available, self._now_playing)
        yield
        if (self.available, self._now_playing) != before:
            for listener in list(self._listeners):
                try:
                    listener()
                except Exception:
                    _LOGGER.exception("HEOS listener failed")


def _progress(current: NowPlaying, fields: Mapping[str, str]) -> NowPlaying:
    """Apply a progress event: milliseconds on the wire, seconds here."""
    position = _seconds(fields.get("cur_pos"))
    duration = _seconds(fields.get("duration"))
    updated = current
    if duration is not None:
        updated = replace(updated, duration=duration)
    if position is not None and position != current.position:
        updated = replace(updated, position=position, position_updated=datetime.now(UTC))
    return updated


def _media(payload: object) -> _Media:
    """Return the media fields of a now-playing payload, all None if it has none."""
    data: Mapping[str, object] = payload if isinstance(payload, Mapping) else {}
    return _Media(
        media_type=_text(data.get("type")),
        title=_text(data.get("song")),
        artist=_text(data.get("artist")),
        album=_text(data.get("album")),
        station=_text(data.get("station")),
        image_url=_text(data.get("image_url")),
        source_id=_int(data.get("sid")),
    )


def _text(value: object) -> str | None:
    """Return a decoded string field, or None when it's missing or empty."""
    if not isinstance(value, str):
        return None
    decoded = decode(value).strip()
    return decoded or None


def _int(value: object) -> int | None:
    """Accept a whole number as a JSON number or a string: pids come both ways."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        with contextlib.suppress(ValueError):
            return int(value.strip())
    return None


def _seconds(value: str | None) -> float | None:
    milliseconds = _int(value)
    return None if milliseconds is None else milliseconds / 1000


def _on_off(value: str | None) -> bool | None:
    return {"on": True, "off": False}.get(value or "")


def _retrieve(future: asyncio.Future[_Reply]) -> None:
    """Retrieve a reply future's error so it's never logged as never retrieved."""
    if not future.cancelled():
        future.exception()
