"""One persistent telnet connection with a spaced send queue and reconnects."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable

from .protocol import LINE_END, MIN_SPACING, POWER_ON_COMMANDS, POWER_ON_WAIT

_LOGGER = logging.getLogger(__name__)

BACKOFF_START = 1.0
BACKOFF_MAX = 60.0
# With no line for this long, send PROBE; with still nothing after
# PROBE_TIMEOUT, treat the connection as dead. A receiver that stops talking
# keeps the socket open (docs/PROTOCOL.md section 6, All Zone Stereo).
IDLE_TIME = 60.0
PROBE_TIMEOUT = 10.0
PROBE = "PW?"
# A line longer than this means the other end isn't a receiver.
MAX_LINE = 4096


class NotConnectedError(ConnectionError):
    """A command was sent while the receiver wasn't connected."""


def check_line(line: str) -> None:
    """Refuse a line the protocol can't carry: printable ASCII only, no CR or LF.

    A CR inside a line would send two commands (docs/specs FY23 rules).
    """
    if not line or not all(" " <= char <= "~" for char in line):
        raise ValueError(f"not a valid command line: {line!r}")


class Connection:
    """Keep a connection open, reconnecting with backoff, and pass on every line.

    Callbacks run in the event loop: `on_line` for each received line,
    `on_connected` once the socket is up, `on_disconnected` when it drops.
    A callback that raises is logged and never stops the connection.
    """

    def __init__(
        self,
        host: str,
        port: int,
        on_line: Callable[[str], None],
        on_connected: Callable[[], None],
        on_disconnected: Callable[[], None],
        *,
        spacing: float | None = None,
        connect_timeout: float = 10.0,
    ) -> None:
        self.host = host
        self.port = port
        self._on_line = on_line
        self._on_connected = on_connected
        self._on_disconnected = on_disconnected
        self._spacing = MIN_SPACING if spacing is None else max(spacing, MIN_SPACING)
        self._connect_timeout = connect_timeout
        self._queue: asyncio.Queue[tuple[str, asyncio.Future[None]]] = asyncio.Queue()
        self._runner: asyncio.Task[None] | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._last_line = 0.0
        self.connected = asyncio.Event()

    def start(self) -> None:
        if self._runner is None:
            self._runner = asyncio.create_task(self._run(), name=f"denon {self.host}")

    async def stop(self) -> None:
        runner, self._runner = self._runner, None
        if runner is not None:
            runner.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await runner
        self.connected.clear()
        await self._close_writer()
        self._empty_queue()

    def send(self, line: str) -> asyncio.Future[None]:
        """Queue a line and return a future that completes once it's written.

        Raises ValueError for a line the protocol can't carry, and
        NotConnectedError while disconnected.
        """
        check_line(line)
        if not self.connected.is_set():
            raise NotConnectedError(f"not connected to {self.host}")
        written: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._queue.put_nowait((line, written))
        return written

    async def drain(self) -> None:
        """Wait until every queued line has been written."""
        await self._queue.join()

    async def _run(self) -> None:
        backoff = BACKOFF_START
        while True:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port), self._connect_timeout
                )
            except (OSError, TimeoutError) as error:
                _LOGGER.debug("connect to %s failed: %s", self.host, error)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, BACKOFF_MAX)
                continue
            heard = await self._session(reader, writer)
            # Start the backoff over only after a session the receiver talked
            # in; one that accepts and closes at once backs off like a failure.
            backoff = BACKOFF_START if heard else min(backoff * 2, BACKOFF_MAX)
            await asyncio.sleep(backoff)

    async def _session(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> bool:
        """Run one connected session. Returns whether the receiver sent anything."""
        self._writer = writer
        self._empty_queue()
        self._last_line = 0.0
        self.connected.set()
        _LOGGER.info("connected to %s:%s", self.host, self.port)
        _call(self._on_connected)
        tasks = {
            asyncio.create_task(self._read(reader)),
            asyncio.create_task(self._write(writer)),
            asyncio.create_task(self._watch()),
        }
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if not task.cancelled() and task.exception() is not None:
                    _LOGGER.warning("connection to %s failed: %s", self.host, task.exception())
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.connected.clear()
            await self._close_writer()
            self._empty_queue()
        _LOGGER.warning("lost connection to %s, reconnecting", self.host)
        _call(self._on_disconnected)
        return self._last_line > 0

    async def _read(self, reader: asyncio.StreamReader) -> None:
        buffer = b""
        while True:
            chunk = await reader.read(4096)
            if not chunk:
                return
            buffer += chunk
            *lines, buffer = buffer.split(LINE_END)
            if len(buffer) > MAX_LINE:
                raise ConnectionError(f"no line end in {len(buffer)} bytes")
            for raw in lines:
                line = raw.decode("utf8", errors="replace").strip("\n")
                if line:
                    self._last_line = asyncio.get_running_loop().time()
                    _call(self._on_line, line)

    async def _write(self, writer: asyncio.StreamWriter) -> None:
        while True:
            line, written = await self._queue.get()
            try:
                writer.write(line.encode("ascii") + LINE_END)
                await writer.drain()
                if not written.done():
                    written.set_result(None)
            except BaseException as error:
                if not written.done():
                    written.set_exception(NotConnectedError(str(error) or "write failed"))
                raise
            finally:
                self._queue.task_done()
            await asyncio.sleep(POWER_ON_WAIT if line in POWER_ON_COMMANDS else self._spacing)

    async def _watch(self) -> None:
        """End the session when the receiver stays silent even when asked."""
        loop = asyncio.get_running_loop()
        started = loop.time()
        while True:
            last = max(self._last_line, started)
            idle = loop.time() - last
            if idle < IDLE_TIME:
                await asyncio.sleep(IDLE_TIME - idle)
                continue
            _consume(self.send(PROBE))
            await asyncio.sleep(PROBE_TIMEOUT)
            if self._last_line <= last:
                raise ConnectionError(f"no reply from {self.host} in {IDLE_TIME + PROBE_TIMEOUT} s")

    async def _close_writer(self) -> None:
        writer, self._writer = self._writer, None
        if writer is not None:
            writer.close()
            with contextlib.suppress(OSError, ConnectionError):
                await writer.wait_closed()

    def _empty_queue(self) -> None:
        while not self._queue.empty():
            _, written = self._queue.get_nowait()
            if not written.done():
                written.set_exception(NotConnectedError(f"connection to {self.host} lost"))
            self._queue.task_done()


def _call(callback: Callable[..., None], *args: str) -> None:
    try:
        callback(*args)
    except Exception:
        _LOGGER.exception("callback failed")


def _consume(future: asyncio.Future[None]) -> None:
    """Retrieve a send future's error so it isn't logged as never retrieved."""
    future.add_done_callback(lambda done: done.cancelled() or done.exception())
