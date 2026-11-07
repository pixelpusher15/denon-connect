"""Parse a Denon or Marantz protocol spreadsheet into JSONL.

Every Denon and Marantz protocol spreadsheet from FY16 on has a command sheet
with the same core columns: function, COMMAND, parameter, command example,
response example, one column per model, then notes. Older Marantz files name
the columns differently and put the model names above the header row, so
columns are found by header text rather than position.

Needs openpyxl (for .xlsx) and xlrd (for .xls):

    python -I -X utf8 tools/protocol/parse_sheet.py docs/specs/denon-fy21-protocol.xlsx FY21 docs/specs/extracted/fy21.jsonl
"""

from __future__ import annotations

import json
import re
import sys

MODEL = re.compile(r"^(AVR|AVC|DRA|SR|NR|AV|CINEMA)[-\s]?\w*\d", re.IGNORECASE)


def clean(value) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).replace("　", " ").replace("\n", " / ").strip()
    return text or None


def read_sheets(path: str):
    """Yield (title, rows) for each sheet, rows as lists of cleaned strings."""
    if path.lower().endswith(".xlsx"):
        import openpyxl

        workbook = openpyxl.load_workbook(path, data_only=True)
        for sheet in workbook.worksheets:
            yield sheet.title, [[clean(c) for c in row] for row in sheet.iter_rows(values_only=True)]
    else:
        import xlrd

        workbook = xlrd.open_workbook(path)
        for sheet in workbook.sheets():
            rows = [
                [clean(sheet.cell_value(r, c)) for c in range(sheet.ncols)] for r in range(sheet.nrows)
            ]
            yield sheet.name, rows


def find_header(rows: list[list]) -> int | None:
    for index, row in enumerate(rows[:40]):
        text = " ".join(cell for cell in row if cell).lower()
        if "command example" in text and "response" in text:
            return index
    return None


def column(header: list, *names: str) -> int:
    for index, cell in enumerate(header):
        if cell and any(cell.lower().startswith(name) for name in names):
            return index
    raise ValueError(f"no column named {names}")


def model_name(rows: list[list], header_index: int, col: int) -> str | None:
    """Return the model for a column: from the header, or from a row above it."""
    for row in [rows[header_index]] + [rows[i] for i in range(header_index - 1, -1, -1)]:
        cell = row[col] if col < len(row) else None
        if cell:
            first = re.split(r"[\s/]+", cell)[0]
            if MODEL.match(first):
                return first
    return None


def parse(path: str, source: str) -> list[dict]:
    for title, rows in read_sheets(path):
        header_index = find_header(rows)
        if header_index is not None:
            break
    else:
        raise ValueError("no command sheet found")
    header = rows[header_index]
    c_cmd = column(header, "command code", "command")
    c_param = column(header, "parameter")
    c_example = column(header, "command example")
    c_response = column(header, "response")
    c_notes = column(header, "notes")
    models = {}
    for col in range(c_response + 1, c_notes):
        name = model_name(rows, header_index, col)
        if name:
            models[col] = name
    width = max(len(row) for row in rows)
    note_cols = range(c_notes, width)

    area = group = command = description = None
    records = []
    for index in range(header_index + 1, len(rows)):
        row = rows[index] + [None] * (width - len(rows[index]))
        a = row[0]
        b = row[c_cmd - 2] if c_cmd >= 2 else None
        c = row[c_cmd - 1]
        d, e, f, g = row[c_cmd], row[c_param], row[c_example], row[c_response]
        availability = {name: row[col] for col, name in models.items()}
        notes = [row[col] for col in note_cols if row[col]]
        if a:
            area = a
        if b:
            group = b
        if d:
            command = d
        if c:
            description = c
        if not any([e, f, g]) and not any(availability.values()):
            continue
        records.append(
            {
                "source": source,
                "ref": f"row {index + 1}",
                "area": area,
                "group": group,
                "description": description,
                "row_label": c,
                "command": command,
                "parameter": e,
                "command_example": f,
                "response_example": g,
                "availability": availability,
                "notes": notes,
            }
        )
    return records


def main() -> None:
    path, source, out = sys.argv[1:4]
    records = parse(path, source)
    with open(out, "w", encoding="utf8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    models = list(records[0]["availability"]) if records else []
    print(f"{source}: {len(records)} records, models {models}")


if __name__ == "__main__":
    main()
