"""Record a receiver's replies to every known query, without changing anything.

Connects to the receiver's telnet port, listens, then sends every query from
docs/protocol/catalog.csv and every query written in docs/PROTOCOL.md. It
refuses to send any line that doesn't end in "?", so it can't change a
setting. It also reads the two setup XML files over HTTP.

Everything is written to local/captures/<time>-<state>/, which is gitignored:
the raw files hold the receiver's serial, MAC and source names. Redact before
turning a capture into a test fixture.

    python -I -X utf8 tools/capture/capture.py <receiver-ip> --state atmos
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import re
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "docs" / "protocol" / "catalog.csv"
PROTOCOL = ROOT / "docs" / "PROTOCOL.md"
OUT = ROOT / "local" / "captures"

QUERY = re.compile(r"[A-Z0-9][A-Z0-9 :.+/\-]*\?")
HTTP_FILES = {
    "deviceinfo.xml": "http://{host}:8080/goform/Deviceinfo.xml",
    "aios_device.xml": "http://{host}:60006/upnp/desc/aios_device/aios_device.xml",
}
# The first queries to send: core state first, as in PROTOCOL.md section 4.
FIRST = ["PW?", "ZM?", "MV?", "MU?", "SI?", "SV?", "SD?", "MS?"]


def load_queries() -> list[str]:
    """Return every query we know, core state first, without duplicates."""
    found = list(FIRST)
    with CATALOG.open(encoding="utf8", newline="") as handle:
        found += [row["key"] for row in csv.DictReader(handle) if row["kind"] == "query"]
    text = PROTOCOL.read_text(encoding="utf8").replace("\\", "")
    found += re.findall(r"`([A-Z0-9][A-Z0-9 :.+/\-]*\?)`", text)
    queries = []
    for query in found:
        query = query.strip()
        if QUERY.fullmatch(query) and query not in queries:
            queries.append(query)
    return queries


def prefix_of(query: str) -> str:
    """Return the start a reply to this query should have."""
    return query.rstrip("?").rstrip().rstrip(":")


def answers(line: str, query: str, prefixes: list[str]) -> bool:
    """Return whether a line answers a query.

    A line belongs to the longest query prefix it starts with, so VSSCH4K
    answers VSSCH ? and not VSSC ?.
    """
    own = prefix_of(query)
    if not line.startswith(own):
        return False
    return not any(len(p) > len(own) and line.startswith(p) for p in prefixes)


class Capture:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.start = time.monotonic()
        self.lines: list[dict] = []
        self.log = (path / "session.jsonl").open("w", encoding="utf8")

    def record(self, direction: str, line: str) -> None:
        entry = {"t": round(time.monotonic() - self.start, 3), "dir": direction, "line": line}
        self.lines.append(entry)
        self.log.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self.log.flush()

    async def read(self, reader: asyncio.StreamReader) -> None:
        buffer = b""
        while True:
            chunk = await reader.read(4096)
            if not chunk:
                self.record("eof", "")
                return
            buffer += chunk
            *complete, buffer = buffer.split(b"\r")
            for raw in complete:
                line = raw.decode("utf8", errors="backslashreplace").strip("\n")
                if line:
                    self.record("rx", line)


async def send_all(
    host: str, port: int, state: str, spacing: float, wait: float, listen: float
) -> Path:
    path = OUT / f"{datetime.now():%Y%m%d-%H%M%S}-{state}"
    path.mkdir(parents=True, exist_ok=False)
    capture = Capture(path)
    queries = load_queries()
    prefixes = [prefix_of(q) for q in queries]
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=10)
    reading = asyncio.create_task(capture.read(reader))

    await asyncio.sleep(2)  # Unsolicited lines first.
    results = []
    for query in queries:
        if not QUERY.fullmatch(query):  # Never send anything that isn't a query.
            raise RuntimeError(f"refusing to send {query!r}")
        sent_at = len(capture.lines)
        capture.record("tx", query)
        writer.write(query.encode("ascii") + b"\r")
        await writer.drain()
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            await asyncio.sleep(0.02)
            if any(
                e["dir"] == "rx" and answers(e["line"], query, prefixes)
                for e in capture.lines[sent_at:]
            ):
                break
        await asyncio.sleep(spacing)
        window = [e["line"] for e in capture.lines[sent_at:] if e["dir"] == "rx"]
        matching = [line for line in window if answers(line, query, prefixes)]
        results.append(
            {
                "query": query,
                "answered": bool(matching),
                "first_reply": matching[0] if matching else "",
                "reply_lines": len(matching),
                "other_lines": len(window) - len(matching),
            }
        )
        print(f"{'answered' if matching else 'silent  '}  {query}")

    await asyncio.sleep(listen)  # Late list items and events.
    writer.close()
    reading.cancel()
    capture.log.close()

    with (path / "queries.csv").open("w", encoding="utf8", newline="") as handle:
        writer_csv = csv.DictWriter(handle, fieldnames=list(results[0]), lineterminator="\n")
        writer_csv.writeheader()
        writer_csv.writerows(results)
    for name, url in HTTP_FILES.items():
        try:
            with urllib.request.urlopen(url.format(host=host), timeout=10) as response:
                (path / name).write_bytes(response.read())
        except OSError as error:
            print(f"could not read {name}: {error}")
    answered = sum(r["answered"] for r in results)
    meta = {
        "state": state,
        "captured": datetime.now().isoformat(timespec="seconds"),
        "queries_sent": len(results),
        "answered": answered,
        "lines_received": sum(1 for e in capture.lines if e["dir"] == "rx"),
    }
    (path / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf8")
    print(f"\n{answered} of {len(results)} queries answered; saved to {path}")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("host", help="receiver IP address")
    parser.add_argument("--state", required=True, help="short label, e.g. atmos, standby, preset2")
    parser.add_argument("--port", type=int, default=23)
    parser.add_argument(
        "--spacing", type=float, default=0.1, help="seconds between queries (minimum 0.05)"
    )
    parser.add_argument("--wait", type=float, default=0.4, help="seconds to wait for each reply")
    parser.add_argument(
        "--listen", type=float, default=10, help="seconds to keep listening at the end"
    )
    parser.add_argument(
        "--list", action="store_true", help="print the queries and exit without connecting"
    )
    args = parser.parse_args()
    if args.list:
        print("\n".join(load_queries()))
        return
    if not re.fullmatch(r"[a-z0-9-]+", args.state):
        parser.error("--state must be lowercase letters, digits and dashes")
    asyncio.run(
        send_all(args.host, args.port, args.state, max(args.spacing, 0.05), args.wait, args.listen)
    )


if __name__ == "__main__":
    main()
