"""Turn raw captures into redacted test fixtures.

Raw captures in local/captures/ hold the receiver's serial number, MAC
addresses, UPnP UUIDs, friendly name and renamed sources. This finds all of
those in the captures themselves, replaces them, writes the result to
tests/fixtures/<model>/<state>/, and fails if any trace is left.

    python -I -X utf8 tools/capture/make_fixtures.py x3700h local/captures/*-atmos local/captures/*-dtsx
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILES = ("session.jsonl", "queries.csv", "meta.json", "deviceinfo.xml", "aios_device.xml")
# Denon's own input names. Anything else in an SSFUN line is a user's rename.
DEFAULT_NAMES = {
    "AUX",
    "AUX1",
    "AUX2",
    "Blu-ray",
    "Bluetooth",
    "CBL/SAT",
    "CD",
    "CD (Audio In)",
    "DVD",
    "Game",
    "HEOS Music",
    "Media Player",
    "Online Music",
    "Phono",
    "TV Audio",
    "Tuner",
    "8K",
}
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
MAC = re.compile(r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])")
# What redaction leaves behind; anything else shaped like these is a leak.
FAKE_MAC = re.compile(r"02[:-]00[:-]00[:-]00[:-]00[:-][0-9a-f]{2}", re.IGNORECASE)
FAKE_UUID = "00000000-0000-0000-0000-"
ALLOWED_IPS = {"192.0.2.1", "127.0.0.1", "0.0.0.0", "239.255.255.250"}
IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def find_secrets(captures: list[Path]) -> dict[str, str]:
    """Return every sensitive string in the captures, mapped to its replacement."""
    secrets: dict[str, str] = {}
    macs: set[str] = set()
    uuids: set[str] = set()
    for capture in captures:
        for name in ("aios_device.xml", "deviceinfo.xml"):
            path = capture / name
            if not path.exists():
                continue
            text = path.read_text(encoding="utf8", errors="replace")
            for serial in re.findall(r"<serialNumber>([^<]+)</serialNumber>", text):
                secrets[serial.strip()] = "XXXXXXXXXXXXX"
            for friendly in re.findall(r"<friendlyName>([^<]+)</friendlyName>", text):
                secrets[friendly.strip()] = "Denon Receiver"
            macs.update(MAC.findall(text))
            macs.update(
                ":".join(m[i : i + 2] for i in range(0, 12, 2))
                for m in re.findall(r"<MacAddress>([0-9A-Fa-f]{12})</MacAddress>", text)
            )
            uuids.update(UUID.findall(text))
        session = (capture / "session.jsonl").read_text(encoding="utf8")
        macs.update(MAC.findall(session))
        uuids.update(UUID.findall(session))
        for line in session.splitlines():
            entry = json.loads(line)
            match = re.match(r"SSFUN(\S+) (.+)$", entry["line"])
            if match and match.group(2).strip() not in DEFAULT_NAMES and match.group(1) != "END":
                secrets[match.group(2).strip()] = f"Renamed {match.group(1)}"
    for index, mac in enumerate(sorted({m.upper().replace("-", ":") for m in macs}), start=1):
        fake = f"02:00:00:00:00:{index:02X}"
        bare, fake_bare = mac.replace(":", ""), fake.replace(":", "")
        dashed, fake_dashed = mac.replace(":", "-"), fake.replace(":", "-")
        for form, replacement in ((mac, fake), (bare, fake_bare), (dashed, fake_dashed)):
            secrets[form] = replacement
            secrets[form.lower()] = replacement.lower()
    for index, uuid in enumerate(sorted({u.lower() for u in uuids}), start=1):
        secrets[uuid] = f"00000000-0000-0000-0000-{index:012d}"
    return secrets


def redact(text: str, secrets: dict[str, str]) -> str:
    # Longest first, so a MAC inside a UUID can't be half replaced.
    for secret in sorted(secrets, key=len, reverse=True):
        text = text.replace(secret, secrets[secret])
    return IPV4.sub("192.0.2.1", text)


def state_of(capture: Path) -> str:
    """Return the state label from a folder named <date>-<time>-<state>."""
    return capture.name.split("-", 2)[2]


def main() -> None:
    model, *paths = sys.argv[1:]
    captures = [Path(p) for p in paths]
    secrets = find_secrets(captures)
    out_root = ROOT / "tests" / "fixtures" / model
    for capture in captures:
        out = out_root / state_of(capture)
        out.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            source = capture / name
            if source.exists():
                text = source.read_text(encoding="utf8", errors="replace")
                (out / name).write_text(redact(text, secrets), encoding="utf8", newline="\n")
    leaks = []
    for path in out_root.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf8").lower()
            leaks += [f"{path.name}: {s[:4]}…" for s in secrets if s.lower() in text]
            leaks += [
                f"{path.name}: IPv4 {ip}" for ip in IPV4.findall(text) if ip not in ALLOWED_IPS
            ]
            # Values the collection above never found still fail by their shape.
            leaks += [
                f"{path.name}: MAC {m[-2:]}" for m in MAC.findall(text) if not FAKE_MAC.fullmatch(m)
            ]
            leaks += [
                f"{path.name}: UUID …{u[-2:]}"
                for u in UUID.findall(text)
                if not u.startswith(FAKE_UUID)
            ]
    if leaks:
        sys.exit("Redaction failed, nothing should be committed:\n" + "\n".join(sorted(set(leaks))))
    print(
        f"{len(captures)} captures written to {out_root}; {len(secrets)} sensitive strings replaced, none left"
    )


if __name__ == "__main__":
    main()
