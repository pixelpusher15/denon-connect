"""A fake HEOS CLI that speaks the protocol as the spec and the live check describe.

One player by default, shaped like the AVR-X3700H's record: the pid is a bare
JSON number, the record has an `ip` field and a serial, and lineout is 0
(docs/protocol/HEOS.md, live check). Every value is made up.

It answers the player commands the client uses, sends events only to
connections that registered for them, and can fail a command with an error
id, answer "command under process" first, stay silent, ignore a command and
drop connections.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import dataclass, field
from typing import Any

from pydenonconnect.heos import decode, encode

PID = 101
SERIAL = "FAKESERIAL01"


def player(
    pid: Any = PID, serial: str | None = SERIAL, ip: str | None = "127.0.0.1"
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "name": "Fake Receiver ",
        "pid": pid,
        "model": "Denon AVR-X3700H",
        "version": "1.0.0",
        "network": "wired",
        "lineout": 0,
    }
    if ip is not None:
        record["ip"] = ip
    if serial is not None:
        record["serial"] = serial
    return record


def song() -> dict[str, Any]:
    return {
        "type": "song",
        "song": "Test Song",
        "album": "Test Album",
        "artist": "Test Artist",
        "image_url": "http://127.0.0.1/art.jpg",
        "album_id": "1",
        "mid": "1",
        "qid": 1,
        "sid": 1024,
    }


@dataclass
class _Client:
    writer: asyncio.StreamWriter
    events: bool = False


@dataclass
class _Failure:
    eid: int
    text: str
    # How many more times to fail; None for always.
    times: int | None = None


@dataclass
class FakeHeos:
    players: list[dict[str, Any]] = field(default_factory=lambda: [player()])
    state: str = "play"
    media: dict[str, Any] = field(default_factory=song)
    repeat: str = "off"
    shuffle: str = "off"
    # Every command line received, in order.
    received: list[str] = field(default_factory=list)
    # Commands (such as "player/play_next") that are never answered.
    ignored: set[str] = field(default_factory=set)
    # Commands answered with "command under process" before the real reply.
    under_process: set[str] = field(default_factory=set)
    under_process_delay: float = 0.05
    # Answer nothing at all, like a CLI that has stopped talking.
    silent: bool = False
    connections: int = 0
    port: int = 0
    _failures: dict[str, _Failure] = field(default_factory=dict)
    _clients: list[_Client] = field(default_factory=list)
    _server: asyncio.Server | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        await self.drop()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def drop(self) -> None:
        """Close every client connection."""
        for client in self._clients:
            client.writer.close()
            with contextlib.suppress(OSError, ConnectionError):
                await client.writer.wait_closed()
        self._clients.clear()

    def fail(self, command: str, eid: int, text: str, times: int | None = None) -> None:
        """Answer `command` with result=fail, `times` times or always."""
        self._failures[command] = _Failure(eid, text, times)

    def event(self, name: str, **fields: Any) -> None:
        """Send `event/<name>` to every connection registered for events."""
        message = "&".join(f"{key}={encode(str(value))}" for key, value in fields.items())
        heos: dict[str, Any] = {"command": f"event/{name}"}
        if fields:
            heos["message"] = message
        for client in self._clients:
            if client.events:
                _write(client.writer, json.dumps({"heos": heos}).encode() + b"\r\n")

    def send_raw(self, data: bytes) -> None:
        """Send bytes as they are to every connection."""
        for client in self._clients:
            _write(client.writer, data)

    @property
    def commands(self) -> list[str]:
        """The `group/command` part of every line received."""
        return [line.removeprefix("heos://").partition("?")[0] for line in self.received]

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        client = _Client(writer)
        self._clients.append(client)
        self.connections += 1
        buffer = b""
        try:
            while chunk := await reader.read(1024):
                buffer += chunk
                *lines, buffer = buffer.split(b"\r\n")
                for raw in lines:
                    self._respond(raw.decode("utf8"), client)
                await writer.drain()
        except (ConnectionError, OSError):
            pass

    def _respond(self, line: str, client: _Client) -> None:
        self.received.append(line)
        if self.silent:
            return
        command, _, query = line.removeprefix("heos://").partition("?")
        params: dict[str, str] = {}
        for part in query.split("&"):
            if part:
                key, _, value = part.partition("=")
                params[key] = decode(value)
        if command in self.ignored:
            return
        echo = "&".join(f"{key}={encode(value)}" for key, value in params.items())
        failure = self._failures.get(command)
        if failure is not None:
            if failure.times is not None:
                failure.times -= 1
                if failure.times <= 0:
                    del self._failures[command]
            message = f"eid={failure.eid}&text={encode(failure.text)}"
            self._reply(client, command, "fail", f"{message}&{echo}" if echo else message)
            return
        if command in self.under_process:
            self._reply(client, command, "success", "command under process")
            loop = asyncio.get_running_loop()
            loop.call_later(self.under_process_delay, self._answer, client, command, params, echo)
            return
        self._answer(client, command, params, echo)

    def _answer(self, client: _Client, command: str, params: dict[str, str], echo: str) -> None:
        pids = {str(record.get("pid")) for record in self.players}
        if (
            command.startswith("player/")
            and command != "player/get_players"
            and (params.get("pid") not in pids)
        ):
            self._reply(client, command, "fail", f"eid=2&text=ID not valid&{echo}")
            return
        pid = params.get("pid", "")
        if command == "system/register_for_change_events":
            client.events = params.get("enable") == "on"
            self._reply(client, command, "success", echo)
        elif command == "system/heart_beat":
            self._reply(client, command, "success", "")
        elif command == "player/get_players":
            self._reply(client, command, "success", "", self.players)
        elif command == "player/get_play_state":
            self._reply(client, command, "success", f"pid={pid}&state={self.state}")
        elif command == "player/get_now_playing_media":
            self._reply(client, command, "success", f"pid={pid}", self.media)
        elif command == "player/get_play_mode":
            message = f"pid={pid}&repeat={self.repeat}&shuffle={self.shuffle}"
            self._reply(client, command, "success", message)
        elif command == "player/set_play_state":
            self.state = params["state"]
            self._reply(client, command, "success", echo)
            self.event("player_state_changed", pid=pid, state=self.state)
        elif command in ("player/play_next", "player/play_previous"):
            self._reply(client, command, "success", echo)
        elif command == "player/set_play_mode":
            self.repeat, self.shuffle = params["repeat"], params["shuffle"]
            self._reply(client, command, "success", echo)
            self.event("repeat_mode_changed", pid=pid, repeat=self.repeat)
            self.event("shuffle_mode_changed", pid=pid, shuffle=self.shuffle)
        else:
            self._reply(client, command, "fail", f"eid=1&text=Command not recognized.&{echo}")

    def _reply(
        self, client: _Client, command: str, result: str, message: str, payload: Any = None
    ) -> None:
        reply: dict[str, Any] = {"heos": {"command": command, "result": result, "message": message}}
        if payload is not None:
            reply["payload"] = payload
        _write(client.writer, json.dumps(reply, ensure_ascii=False).encode() + b"\r\n")


def _write(writer: asyncio.StreamWriter, data: bytes) -> None:
    if not writer.is_closing():
        writer.write(data)
