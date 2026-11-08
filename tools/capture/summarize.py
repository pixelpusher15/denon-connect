"""Summarize which queries a receiver answers across several captured states.

Reads redacted fixtures and writes one row per query: in how many states it
was answered within the wait window, whether its reply ever arrived at all
(late replies included), and one example reply.

    python -I -X utf8 tools/capture/summarize.py tests/fixtures/x3700h docs/protocol/x3700h-queries.csv
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from capture import answers, prefix_of


def main() -> None:
    root, out = Path(sys.argv[1]), Path(sys.argv[2])
    states = sorted(p for p in root.iterdir() if (p / "queries.csv").exists())
    rows: dict[str, dict] = {}
    for state in states:
        with (state / "queries.csv").open(encoding="utf8", newline="") as handle:
            results = list(csv.DictReader(handle))
        queries = [r["query"] for r in results]
        prefixes = [prefix_of(q) for q in queries]
        received = [
            json.loads(line)["line"]
            for line in (state / "session.jsonl").read_text(encoding="utf8").splitlines()
            if json.loads(line)["dir"] == "rx"
        ]
        for result in results:
            row = rows.setdefault(
                result["query"],
                {
                    "query": result["query"],
                    "answered_in": [],
                    "reply_seen_in": [],
                    "example_reply": "",
                },
            )
            if result["answered"] == "True":
                row["answered_in"].append(state.name)
                row["example_reply"] = row["example_reply"] or result["first_reply"].rstrip()
            late = [line for line in received if answers(line, result["query"], prefixes)]
            if late:
                row["reply_seen_in"].append(state.name)
                row["example_reply"] = row["example_reply"] or late[0].rstrip()
    with out.open("w", encoding="utf8", newline="\n") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["query", "answered", "reply_seen", "states", "example_reply"])
        for row in rows.values():
            writer.writerow(
                [
                    row["query"],
                    len(row["answered_in"]),
                    len(row["reply_seen_in"]),
                    len(states),
                    row["example_reply"],
                ]
            )
    never = [r["query"] for r in rows.values() if not r["reply_seen_in"]]
    print(
        f"{len(rows)} queries over {len(states)} states; {len(never)} never answered: {' '.join(never)}"
    )


if __name__ == "__main__":
    main()
