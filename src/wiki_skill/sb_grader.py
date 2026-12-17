# SPDX-License-Identifier: CC-BY-SA-4.0
"""SpreadsheetBench grader: `compare_workbooks` and its range parsing, adapted from the official
evaluation code of SpreadsheetBench (https://github.com/RUCKBReasoning/SpreadsheetBench), licensed
CC BY-SA 4.0 (full text: LICENSES/CC-BY-SA-4.0.txt). Changes: ported to one function `grade` that returns
(score, first difference) and opens each workbook once; cell comparison and range parsing keep the
official semantics. This file is distributed under CC BY-SA 4.0, not the repository's Apache-2.0."""
from __future__ import annotations

import datetime
from pathlib import Path

import openpyxl

# --- grader (official evaluation.py semantics) -----------------------------------------------

def _transform(v):
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    if isinstance(v, datetime.time):
        return str(v)[:-3]
    if isinstance(v, datetime.datetime):
        delta = v - datetime.datetime(1899, 12, 30)
        return round(delta.days + delta.seconds / 86400.0, 0)
    if isinstance(v, str):
        try:
            return round(float(v), 2)
        except ValueError:
            return v
    return v


def _same(v1, v2) -> bool:
    v1, v2 = _transform(v1), _transform(v2)
    if v1 in ("", None) and v2 in ("", None):
        return True
    return type(v1) is type(v2) and v1 == v2


# Range parsing ported verbatim from the official grader (not openpyxl's range_boundaries): four
# Verified-400 positions are malformed ("A:G", "BD2:308", spaces after commas, commas inside a sheet
# name) and the official verdict on them is whatever this parser + its bare `except` produce.
def _col_name2num(name: str) -> int:
    num = 0
    for c in name:
        num = num * 26 + (ord(c) - ord("A") + 1)
    return num


def _col_num2name(n: int) -> str:
    name = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        name = chr(65 + rem) + name
    return name


def _split_ref(ref: str) -> tuple[int, int]:
    col = "".join(ch for ch in ref if not ch.isdigit())
    row = "".join(ch for ch in ref if ch.isdigit())
    return _col_name2num(col), int(row)  # int("") raises on whole-column refs, as in the original


def _cells(cell_range: str) -> list[str]:
    if ":" not in cell_range:
        return [cell_range]
    start, end = cell_range.split(":")
    (c1, r1), (c2, r2) = _split_ref(start), _split_ref(end)
    return [f"{_col_num2name(c)}{r}" for c in range(c1, c2 + 1) for r in range(r1, r2 + 1)]


def grade(golden: Path, output: Path, answer_position: str) -> tuple[float, str]:
    """1.0 iff every cell of every range in `answer_position` matches the golden workbook; otherwise
    0.0 and the first difference (the feedback the trace records). A range without a sheet name
    refers to the golden file's first sheet, as in the official grader."""
    if not output.exists():
        return 0.0, "File not exist"
    try:
        wb_gt = openpyxl.load_workbook(golden, data_only=True)
        wb_out = openpyxl.load_workbook(output, data_only=True)
    except Exception as e:  # noqa: BLE001 — any unreadable output is a failed answer, not a crash
        return 0.0, f"unreadable output: {e}"[:300]
    try:
        for part in answer_position.split(","):
            sheet, rng = part.split("!") if "!" in part else (wb_gt.sheetnames[0], part)
            sheet, rng = sheet.strip("'"), rng.strip("'")
            if sheet not in wb_out:
                return 0.0, f"worksheet not found: {sheet}"
            ws_gt, ws_out = wb_gt[sheet], wb_out[sheet]
            for ref in _cells(rng):
                if not _same(ws_gt[ref].value, ws_out[ref].value):
                    return 0.0, f"{sheet}!{ref}: expected {ws_gt[ref].value!r}, got {ws_out[ref].value!r}"
    except Exception as e:  # noqa: BLE001 — the official evaluation() scores any grader exception as 0
        return 0.0, f"grader error: {type(e).__name__}: {e}"[:300]
    return 1.0, ""
