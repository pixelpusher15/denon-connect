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

from pydenonconnect.parser import op_entry, parse
from pydenonconnect.protocol import db_to_volume, volume_to_db

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


# Sound mode commands -> (display name, what MS then reports), from the
# X3700H with a PCM 2.0 input (docs/PROTOCOL.md section 3.4).
SOUND_MODES = {
    "MSSTEREO": ("Stereo", "STEREO"),
    "MSDOLBY DIGITAL": ("Dolby Audio - Dolby Surround", "DOLBY AUDIO-DSUR"),
    "MSDTS SURROUND": ("DTS Neural:X", "NEURAL:X"),
    "MSMCH STEREO": ("Multi Ch Stereo", "MCH STEREO"),
    "MSMONO MOVIE": ("Mono Movie", "MONO MOVIE"),
    "MSVIRTUAL": ("Virtual", "VIRTUAL"),
    "MSROCK ARENA": ("Rock Arena", "ROCK ARENA"),
    "MSJAZZ CLUB": ("Jazz Club", "JAZZ CLUB"),
    "MSMATRIX": ("Matrix", "MATRIX"),
    "MSVIDEO GAME": ("Video Game", "VIDEO GAME"),
    "MSDIRECT": ("Direct", "DIRECT"),
    "MSPURE DIRECT": ("Pure Direct", "PURE DIRECT"),
}
# Volume step commands: the line prefix of the zone's volume, and the step in dB.
VOLUME_STEPS = {
    "MVUP": ("MV", 0.5),
    "MVDOWN": ("MV", -0.5),
    # Zone 2 steps 1 dB (live check, 2026-12-06); Zone 3 is assumed the same.
    "Z2UP": ("Z2", 1.0),
    "Z2DOWN": ("Z2", -1.0),
    "Z3UP": ("Z3", 1.0),
    "Z3DOWN": ("Z3", -1.0),
}

GROUPS = {"MSMOVIE": "MOV", "MSMUSIC": "MUS", "MSGAME": "GAM"}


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
    for query in ("OPSML ?", "OPSMLALL ?"):
        if replies.get(query):
            replies[query] = _whole_list(query, replies[query])
    return {query: lines for query, lines in replies.items() if lines}


def _whole_list(query: str, lines: list[str]) -> list[str]:
    """Put a sound mode list in index order, one line per index, then END.

    Crediting lines to the latest query can start a list part way through,
    and a list the receiver re-sends can repeat an index with a new flag.
    """
    code = _prefix(query)
    grouped = code == "OPSMLALL"
    entries: dict[int, str] = {}
    for line in lines:
        if line != f"{code} END":
            entries.setdefault(op_entry(line.removeprefix(f"{code} "), grouped)[1], line)
    return [entries[index] for index in sorted(entries)] + [f"{code} END"]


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
        # Report the old mode before the new one, as FY23 rule F allows. The
        # X3700H reported only the new mode (docs/PROTOCOL.md section 3.4).
        self.report_old_mode = True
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

    def change(self, line: str) -> None:
        """Change a value as the remote or front panel would: report it and keep it."""
        self._remember(line)
        self.push(line)

    def change_mode(self, command: str) -> None:
        """Change the sound mode as an input change would: report it and list it as selected."""
        self.change(self._select_mode(command))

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
        echo = self._step_volume(line) if line in VOLUME_STEPS else line
        lines = [echo]
        if line in GROUPS:
            # The X3700H reports only the group's mode, which here is the
            # current one, and the new group unasked (docs/PROTOCOL.md 3.4).
            echo = self._select_mode(line)
            lines = [echo, *self.replies["SSSMG ?"]]
        elif line.startswith("MS") and not line.startswith("MSQUICK"):
            # FY23 rule F: a sound mode change reports the old mode first.
            old = self.replies.get("MS?", [])[:1] if self.report_old_mode else []
            echo = self._select_mode(line)
            lines = [*old, echo]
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

        That holds for a sound mode too, although Denon's FY23 rule E says
        re-selecting the current mode returns it: in Dolby Surround the X3700H
        didn't echo `MSDOLBY DIGITAL` (docs/PROTOCOL.md section 6). Groups and
        next and previous weren't tried, so they always answer.
        """
        if line in SOUND_MODES:
            return self.replies.get("MS?", [])[:1] == [f"MS{SOUND_MODES[line][1]}"]
        if line.startswith("MS"):
            return False
        return any(line in lines for lines in self.replies.values())

    def _select_mode(self, command: str) -> str:
        """Select a sound mode or group and return the MS line the receiver reports."""
        if command in GROUPS:
            self.replies["SSSMG ?"] = [f"SSSMG {GROUPS[command]}"]
            return self.replies.get("MS?", ["MSSTEREO"])[0]
        listed = self.replies.get("OPSML ?", [])
        entries = sorted(line for line in listed if line != "OPSML END")
        modes = [op_entry(line.removeprefix("OPSML "), grouped=False) for line in entries]
        current = next((i for i, (_, _, selected, _) in enumerate(modes) if selected), 0)
        if command in ("MSRIGHT", "MSLEFT"):
            index = (current + (1 if command == "MSRIGHT" else -1)) % len(modes)
            name = modes[index][3]
            reported = next(
                (status for mode, status in SOUND_MODES.values() if mode == name), name.upper()
            )
        else:
            name, reported = SOUND_MODES.get(command, (command[2:].title(), command[2:]))
        self.replies["OPSML ?"] = [
            f"OPSML {index:02d}{int(mode == name)}{mode}" for _, index, _, mode in modes
        ] + ["OPSML END"]
        return f"MS{reported}"

    def _step_volume(self, line: str) -> str:
        """Answer MVUP and MVDOWN the way the receiver does: with the new volume.

        Zone 2 answers Z2UP and Z2DOWN the same way.
        """
        prefix, step = VOLUME_STEPS[line]
        zone = parse(f"{prefix}50").zone
        current = next(
            (
                event.value
                for event in map(
                    parse, (*self.replies.get("MV?", []), *self.replies.get(f"{prefix}?", []))
                )
                if (event.zone, event.code) == (zone, "MV")
            ),
            "50",
        )
        return f"{prefix}{db_to_volume(volume_to_db(current) + step)}"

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
