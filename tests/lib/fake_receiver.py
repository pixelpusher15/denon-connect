"""A fake receiver that replays a recorded capture.

It answers each query with the lines the real receiver sent for it in the
fixture, echoes commands it accepts (and updates later answers to match),
ignores the commands it's told to ignore, and can drop connections.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path

from pydenonconnect.parser import parse
from pydenonconnect.protocol import db_to_volume, volume_to_db

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _prefix(query: str) -> str:
    return query.rstrip("?").rstrip().rstrip(":")


def load_replies(state_dir: Path) -> dict[str, list[str]]:
    """Return each query's reply lines from a capture's session log.

    A line answers a query when it starts with the query's prefix and with no
    longer prefix of another query, so VSSCH4K answers VSSCH ? only.
    """
    path = state_dir / "session.jsonl"
    entries = [json.loads(line) for line in path.read_text("utf8").splitlines()]
    prefixes = [_prefix(e["line"]) for e in entries if e["dir"] == "tx"]
    replies: dict[str, list[str]] = {}
    sent: list[str] = []
    for entry in entries:
        if entry["dir"] == "tx":
            sent.append(entry["line"])
            replies[entry["line"]] = []
            continue
        if entry["dir"] != "rx":
            continue
        # Long lists keep arriving after the next query goes out, so credit a
        # line to the latest query it answers, not just the latest query.
        line = entry["line"]
        for query in reversed(sent):
            own = _prefix(query)
            longer = any(len(p) > len(own) and line.startswith(p) for p in prefixes)
            if line.startswith(own) and not longer:
                if line not in replies[query]:
                    replies[query].append(line)
                break
    return {query: lines for query, lines in replies.items() if lines}


class FakeReceiver:
    def __init__(self, state: str, model: str = "x3700h") -> None:
        self.replies = load_replies(FIXTURES / model / state)
        self.ignored: set[str] = set()
        self.received: list[str] = []
        # Loop time each line in `received` arrived, to check command spacing.
        self.received_at: list[float] = []
        # Seconds every query reply is held back, in order, like a busy receiver.
        self.lag = 0.0
        # Seconds the echo of a command is held back, such as All Zone Stereo.
        self.echo_delay: dict[str, float] = {}
        # Answer nothing at all, like a receiver that has stopped talking.
        self.silent = False
        self._server: asyncio.Server | None = None
        self._writers: list[asyncio.StreamWriter] = []
        self.port = 0

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        await self.drop()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def drop(self) -> None:
        """Close every client connection, as the real receiver might."""
        for writer in self._writers:
            writer.close()
            with contextlib.suppress(OSError, ConnectionError):
                await writer.wait_closed()
        self._writers.clear()

    def push(self, line: str) -> None:
        """Send an unsolicited line to every client."""
        for writer in self._writers:
            writer.write(line.encode() + b"\r")

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.append(writer)
        buffer = b""
        try:
            while chunk := await reader.read(1024):
                buffer += chunk
                *lines, buffer = buffer.split(b"\r")
                for raw in lines:
                    self._respond(raw.decode("ascii"), writer)
                await writer.drain()
        except (ConnectionError, OSError):
            pass

    def _respond(self, line: str, writer: asyncio.StreamWriter) -> None:
        self.received.append(line)
        self.received_at.append(asyncio.get_running_loop().time())
        if self.silent:
            return
        if line.endswith("?"):
            replies = b"".join(reply.encode() + b"\r" for reply in self.replies.get(line, []))
            if self.lag:
                asyncio.get_running_loop().call_later(self.lag, _write, writer, replies)
            else:
                writer.write(replies)
            return
        if line in self.ignored or self._already_set(line):
            return
        echo = self._step_volume(line) if line in ("MVUP", "MVDOWN") else line
        lines = [echo]
        if line.startswith("MS") and not line.startswith("MSQUICK"):
            # FY23 rule F: a sound mode change reports the old mode first.
            lines = [*self.replies.get("MS?", [])[:1], echo]
        data = b"".join(item.encode() + b"\r" for item in lines)
        delay = self.echo_delay.get(line, 0.0)
        loop = asyncio.get_running_loop()
        # Events go to every client, not only the sender.
        for client in list(self._writers):
            if delay:
                loop.call_later(delay, _write, client, data)
            else:
                client.write(data)
        self._remember(echo)

    def _already_set(self, line: str) -> bool:
        """The receiver doesn't echo a command for the value it already has.

        Sound modes are the exception: Denon's FY23 rule E says re-selecting
        the current mode still returns the mode.
        """
        if line.startswith("MS"):
            return False
        return any(line in lines for lines in self.replies.values())

    def _step_volume(self, line: str) -> str:
        """Answer MVUP and MVDOWN the way the receiver does: with the new volume."""
        current = next(iter(self.replies.get("MV?", ["MV50"])))
        db = volume_to_db(parse(current).value) + (0.5 if line == "MVUP" else -0.5)
        return f"MV{db_to_volume(db)}"

    def _remember(self, echo: str) -> None:
        """Make later queries return the new value."""
        new = parse(echo)
        for lines in self.replies.values():
            for index, old in enumerate(lines):
                previous = parse(old)
                if (previous.zone, previous.code, previous.key) == (new.zone, new.code, new.key):
                    lines[index] = echo


def _write(writer: asyncio.StreamWriter, data: bytes) -> None:
    if not writer.is_closing():
        writer.write(data)
