"""Merge Denon's protocol documents into docs/protocol/catalog.csv.

Reads the per-document JSONL files in docs/specs/extracted/ (made by the
parse_*.py scripts, gitignored with the source documents) and writes one row per
distinct command, keyed on the example string rather than Denon's COMMAND column,
which is wrong on some rows (the BL commands sit under CV).

To add a model year, parse its document to docs/specs/extracted/<source>.jsonl
with the same keys, add it to SOURCES, and run:

    python -I -X utf8 tools/protocol/build_catalog.py

The catalog never carries Denon's own wording: some source documents are
marked confidential. Each description, and each prose note in the response
column, is replaced by our paraphrase from descriptions.csv, keyed by a hash of
the original so the original isn't stored. The build fails if one is missing:
add a row for the hash it prints.
"""

from __future__ import annotations

import collections
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXTRACTED = ROOT / "docs" / "specs" / "extracted"
OUT = ROOT / "docs" / "protocol" / "catalog.csv"
FAMILIES_OUT = ROOT / "docs" / "protocol" / "families.csv"
TIERS = Path(__file__).with_name("tiers.csv")
DESCRIPTIONS = Path(__file__).with_name("descriptions.csv")
SOURCES = ("fy17", "fy18", "fy20", "fy21", "fy23", "mz16", "mz17", "mz18", "mz20", "mz21")
TARGET_MODEL = "AVR-X3700H"

# Commands where the word after the prefix names the feature.
WORD = {"PS", "VS", "PV", "SY", "SS", "Z2PS", "Z3PS"}
PICTURE_MODES = {"OFF", "STD", "MOV", "VVD", "STM", "CTM", "DAY", "NGT"}


def clean(value: str | None) -> str | None:
    """Return a command string without its <CR> and without alternates."""
    if not value:
        return None
    first = re.split(r" / |\n", value)[0]
    text = first.replace("<CR>", "").replace("CR>", "").strip()
    if text.startswith(("(", "（", "|")):  # a note or ditto mark in the example column
        return None
    return re.sub(r"\s+", " ", text) or None


def key_for(row: dict) -> str | None:
    """Return the catalog key: the sent command, or the event for response-only rows."""
    token = clean(row["command_example"])
    if token and token != "-":
        return token
    response = row["response_example"]
    if response and response != "<-":
        return clean(response)
    return None


def kind_of(row: dict, key: str) -> str:
    token = clean(row["command_example"])
    if not token or token == "-":
        return "event"
    return "query" if key.endswith("?") else "command"


def family_of(command: str, key: str) -> str:
    """Group a command into a feature family."""
    if key.startswith("BL"):
        return "BL"
    if key.startswith(("NSA", "NSE")):
        return key[:3]
    if not command:
        match = re.match(r"[A-Z]+\d?", key)
        command = match.group(0) if match else key
    rest = key[len(command) :] if key.startswith(command) else ""
    if command in WORD:
        match = re.match(r"[A-Z]+\d(?= |$|\?)|[A-Z]+", rest)
        word = match.group(0) if match else ""
        word = "MONI" if word.startswith("MONI") else word
        family = command + word
        if command == "PV" and word in PICTURE_MODES:
            return "PV"
        if family == "PSLEE":  # Denon's typo for PSLFE
            return "PSLFE"
        for merged in ("VSASP", "VSSCH", "VSSC", "VSVPM", "SSHOS"):
            if family.startswith(merged):
                return merged
        return family
    if command == "MN":
        return "MNZST" if key.startswith("MNZST") else "MN"
    if command in ("NSA", "NSE"):
        return command
    if command == "MS":
        for prefix in ("MSQUICK", "MSSMART"):
            if key.startswith(prefix):
                return prefix
        return "MS"
    if command in ("Z2", "Z3") and "QUICK" in key:
        return command + "QUICK"
    return command


def load() -> tuple[dict, list[str]]:
    merged: dict[str, dict] = {}
    models: list[str] = []
    for source in SOURCES:
        path = EXTRACTED / f"{source}.jsonl"
        for line in path.read_text(encoding="utf8").splitlines():
            row = json.loads(line)
            for model in row["availability"]:
                if model not in models:
                    models.append(model)
            key = key_for(row)
            if key is None:
                continue
            entry = merged.setdefault(
                key,
                {
                    "key": key,
                    "kind": kind_of(row, key),
                    "family": family_of((row["command"] or "").strip(), key),
                    "area": row["area"],
                    "group": row["group"],
                    "description": row["row_label"] or row["description"],
                    "parameter": row["parameter"],
                    "response": None,
                    "sources": [],
                    "availability": {},
                },
            )
            # A row that can be sent outranks a row that only shows it as a response.
            if kind_of(row, key) != "event":
                entry["kind"] = kind_of(row, key)
            if source.upper() not in entry["sources"]:
                entry["sources"].append(source.upper())
            response = row["response_example"]
            if response and response != "<-" and not entry["response"]:
                entry["response"] = clean(response)
            for model, value in row["availability"].items():
                if value and value.strip():
                    entry["availability"].setdefault(model, value.strip())
            # The newest document's wording wins.
            entry["area"] = row["area"] or entry["area"]
            entry["group"] = row["group"] or entry["group"]
            entry["description"] = row["row_label"] or row["description"] or entry["description"]
    return merged, models


def text_id(text: str) -> str:
    """The key of a source text in descriptions.csv."""
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def load_paraphrases() -> dict[str, str]:
    with DESCRIPTIONS.open(encoding="utf8", newline="") as handle:
        return {row["id"]: row["description"] for row in csv.DictReader(handle)}


def ours(text: str | None, paraphrases: dict[str, str], missing: set[str]) -> str | None:
    """Return our wording for a text from Denon's documents."""
    if not text:
        return text
    found = paraphrases.get(text_id(text))
    if found is None:
        missing.add(text_id(text))
        return ""
    return found


def write_catalog(merged: dict) -> None:
    paraphrases = load_paraphrases()
    missing: set[str] = set()
    fields = [
        "key",
        "kind",
        "family",
        "area",
        "group",
        "description",
        "response",
        "sources",
        "x3700h",
        "models",
        "conditional_models",
    ]
    with OUT.open("w", encoding="utf8", newline="\n") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(fields)
        for entry in sorted(merged.values(), key=lambda e: (e["family"], e["key"])):
            available = entry["availability"]
            short = lambda m: m.replace("AVR-", "")  # noqa: E731
            yes = [short(m) for m, v in available.items() if v.startswith("X")]
            conditional = [f"{short(m)}{v}" for m, v in available.items() if v.startswith("@")]
            writer.writerow(
                [
                    entry["key"],
                    entry["kind"],
                    entry["family"],
                    entry["area"],
                    # Short headings stay; a long one is Denon's prose too.
                    ours(entry["group"], paraphrases, missing)
                    if len((entry["group"] or "").split()) > 4
                    else entry["group"],
                    ours(entry["description"], paraphrases, missing),
                    # Responses are command strings, except a few prose notes.
                    ours(entry["response"], paraphrases, missing)
                    if (entry["response"] or "").startswith("※")  # a note mark
                    else entry["response"],
                    " ".join(entry["sources"]),
                    available.get(TARGET_MODEL, ""),
                    " ".join(yes),
                    " ".join(conditional),
                ]
            )
    if missing:
        sys.exit(
            f"{len(missing)} texts have no paraphrase in {DESCRIPTIONS.name}: "
            + " ".join(sorted(missing))
        )


def write_families(merged: dict) -> list[dict]:
    tiers = {}
    if TIERS.exists():
        with TIERS.open(encoding="utf8", newline="") as handle:
            tiers = {row["family"]: row for row in csv.DictReader(handle)}
    grouped: dict[str, list[dict]] = collections.defaultdict(list)
    for entry in merged.values():
        grouped[entry["family"]].append(entry)
    rows = []
    for family, entries in sorted(grouped.items()):
        target = sum(
            1 for e in entries if e["availability"].get(TARGET_MODEL, "").startswith(("X", "@"))
        )
        sources = sorted({s for e in entries for s in e["sources"]})
        tier = tiers.get(family, {})
        rows.append(
            {
                "family": family,
                "feature": tier.get("feature", ""),
                "platform": tier.get("platform", ""),
                "tier": tier.get("tier", ""),
                "commands": len(entries),
                "on_x3700h": target,
                "sources": " ".join(sources),
                "note": tier.get("note", ""),
            }
        )
    with FAMILIES_OUT.open("w", encoding="utf8", newline="\n") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return rows


def main() -> None:
    merged, models = load()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    write_catalog(merged)
    families = write_families(merged)
    print(f"{len(merged)} commands, {len(families)} families, {len(models)} models")
    untiered = [f["family"] for f in families if not f["tier"]]
    print(f"families without a tier: {len(untiered)}")


if __name__ == "__main__":
    main()
