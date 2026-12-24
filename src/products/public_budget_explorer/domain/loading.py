"""Reads budget CSVs in long or wide layout into clean lines. Every row that is left out has a reason."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import get_args

from foundation.domain.errors import InvalidInput

from .budgets import CURRENCIES, GROUPS, Kind, Line, Measure, RejectedRow

ALIASES = {
    "fiscal_year": {"fiscal year", "year", "fy", "budget year", "financial year"},
    "department": {"department", "dept", "agency", "department name", "service", "directorate", "ministry"},
    "program": {"program", "programme", "division", "program name", "activity", "service area", "project"},
    "category": {
        "category", "account", "expense type", "object", "account type", "line item", "description", "subjective",
    },
    "kind": {"kind", "type", "revenue or expense", "revenue/expense", "account category"},
    "budgeted": {"budgeted", "budget", "adopted budget", "approved budget", "adopted", "budget amount", "amount"},
    "actual": {"actual", "actuals", "actual amount", "spent", "outturn", "expenditure"},
}
MEASURES: tuple[Measure, ...] = get_args(Measure)
_YEAR = r"((?:19|20)\d\d(?:\s?[-/]\s?\d{2,4})?)"
_WORD = r"(budget(?:ed)?|adopted|approved|actuals?|outturn)"
WIDE = re.compile(rf"(?:fy\s?)?{_YEAR}\s?{_WORD}?", re.I)
WIDE_REVERSED = re.compile(rf"{_WORD}\s?(?:fy\s?)?{_YEAR}", re.I)
YEAR = re.compile(r"(?:FY\s?)?((?:19|20)\d\d)(?:\s?[-/]\s?(\d{4}|\d{2}))?", re.I)
TOTAL = re.compile(r"(?:grand |sub-? ?)?totals?\b", re.I)
_SIGNS = sorted({*CURRENCIES, *(sign.strip() for sign in CURRENCIES.values()), "kr", "zł"}, key=len, reverse=True)
_SIGN = f"(?:{'|'.join(map(re.escape, _SIGNS))})?"
# One minus or one pair of brackets, on either side of the currency.
MONEY = re.compile(rf"(\(?)(-?){_SIGN}(\(?)(-?)([\d.,]+){_SIGN}(-?)(\)?){_SIGN}", re.I | re.A)
AMOUNT = re.compile(r"(?:\d{1,3}(?:,\d{2,3})*,\d{3}|\d{1,13})?(?:\.\d{1,30})?")
REVENUE = {"revenue", "revenues", "income", "receipts", "rev", "r"}
EXPENSE = {"expense", "expenses", "expenditure", "expenditures", "spending", "exp", "e", ""}
BLANK = {"", "-", "--", "n/a", "–", "—"}
MAX_NAME, MAX_LINES, MAX_REJECTED, MAX_YEARS = 200, 100_000, 100, 60
MAX_CENTS = 10**15  # Ten trillion, so sums stay exact everywhere.


@dataclass(frozen=True)
class Loaded:
    lines: list[Line]
    rejected: list[RejectedRow]
    rejected_count: int
    notes: list[str]


@dataclass(frozen=True)
class _Columns:
    single: dict[str, int]  # Our name for a column, and its position.
    yearly: list[tuple[int, int, Measure]]  # Position, year and measure, when each year has its own column.
    notes: list[str]


def decode_csv(data: bytes) -> str:
    """UTF-8, or the encoding that spreadsheets on Windows use."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    if "\x00" in text or not text.strip():
        raise InvalidInput("The file is empty or is not a CSV in UTF-8.")
    return text


def parse_money(text: str) -> int | None:
    """Cents, or None for a blank. Accepts $1,200.50, (300), -300, £-300 and 300-."""
    raw = text.strip().replace("\u2212", "-")
    if raw.lower() in BLANK:
        return None
    if len(raw) > 60:
        raise ValueError(f"“{raw[:40]}…” is not an amount")
    match = MONEY.fullmatch("".join(raw.split()))
    opened, minus, digits = (match[1] + match[3], match[2] + match[4] + match[6], match[5]) if match else ("", "", "")
    balanced = match is not None and len(opened) == len(match[7]) and len(minus) <= 1
    if not balanced or not any(c.isdigit() for c in digits) or not AMOUNT.fullmatch(digits):
        raise ValueError(f"“{raw}” is not an amount like 1,200.50")
    if re.fullmatch(r"\d{1,3}\.\d{3}", digits):
        raise ValueError(f"“{raw}” could mean two amounts. Write 1200 or 1.20")
    cents = int((Decimal(digits.replace(",", "")) * 100).to_integral_value(ROUND_HALF_UP))
    if cents > MAX_CENTS:
        raise ValueError(f"“{raw}” is too large")
    return -cents if opened or minus else cents


def parse_year(text: str) -> int:
    """FY2025 and 2025 give 2025. A range such as 2024-25 gives the year it ends, 2025."""
    match = YEAR.fullmatch(_clean(text)[:30])
    if match:
        start, end = int(match[1]), match[2]
        if end is None:
            return start
        if int(end) in (start + 1, (start + 1) % 100):
            return start + 1
    raise ValueError(f"“{text.strip()[:30]}” is not a fiscal year")


def _clean(text: str) -> str:
    return " ".join(text.split())


def load_csv(text: str) -> Loaded:
    first = text.lstrip().split("\n", 1)[0]
    reader = csv.reader(io.StringIO(text.lstrip(), newline=""), delimiter=max(",;\t|", key=first.count))
    skipped = text[: len(text) - len(text.lstrip())].count("\n")
    lines: list[Line] = []
    rejected: list[RejectedRow] = []
    try:
        columns = _read_header(next(reader))
        for cells in reader:
            if not any(c.strip() for c in cells):
                continue
            row = reader.line_num + skipped
            try:
                lines += _read_row(cells, columns, row)
            except ValueError as e:
                rejected.append(RejectedRow(row, str(e)))
            if len(lines) > MAX_LINES:
                raise InvalidInput(f"The file has more than {MAX_LINES:,} lines.")
    except csv.Error as e:
        raise InvalidInput(f"The CSV could not be read: {e}.") from e
    if not lines:
        why = f" First problem: row {rejected[0].row}, {rejected[0].reason}." if rejected else ""
        raise InvalidInput("No usable budget lines were found." + why)
    notes = [*columns.notes, *_repeated(lines)]
    return Loaded(lines, rejected[:MAX_REJECTED], len(rejected), notes)


def _read_header(cells: Sequence[str]) -> _Columns:
    names = [_clean(c.replace("_", " ")).lower() for c in cells]
    single: dict[str, int] = {}
    yearly: dict[tuple[int, Measure], int] = {}
    ignored = []
    for i, name in enumerate(names):
        target = next((t for t, aliases in ALIASES.items() if name in aliases and t not in single), None)
        column = _yearly_column(name)
        if target:
            single[target] = i
        elif column and column not in yearly:
            yearly[column] = i
        else:
            ignored.append(name[:50] or f"column {i + 1}")
    if "department" not in single:
        raise InvalidInput(f"No department column was found. The file has: {', '.join(names)[:500]}.")
    if "fiscal_year" in single:
        if not set(MEASURES) & set(single):
            raise InvalidInput("No amount column was found. Name it “budgeted” or “actual”.")
        ignored += [names[i] for i in yearly.values()]
        yearly = {}
    elif not yearly:
        raise InvalidInput("No year was found. Add a “fiscal year” column, or one column per year: “2025 Budget”.")
    else:
        ignored += [names[single.pop(m)] for m in MEASURES if m in single]
    if len(yearly) > MAX_YEARS:
        raise InvalidInput(f"The file has more than {MAX_YEARS} columns with years.")
    notes = [f"Ignored columns: {', '.join(ignored)[:500]}."] if ignored else []
    if "kind" not in single:
        notes.append("There is no revenue or expense column, so every line was read as an expense.")
    return _Columns(single, [(i, year, measure) for (year, measure), i in yearly.items()], notes)


def _yearly_column(name: str) -> tuple[int, Measure] | None:
    if match := WIDE.fullmatch(name):
        year, word = match[1], match[2] or ""
    elif match := WIDE_REVERSED.fullmatch(name):
        word, year = match[1], match[2]
    else:
        return None
    try:
        return parse_year(year), "actual" if word.startswith(("actual", "outturn")) else "budgeted"
    except ValueError as e:
        raise InvalidInput(f"In a column heading, {e}.") from e


def _read_row(cells: Sequence[str], columns: _Columns, row: int) -> list[Line]:
    def cell(name: str) -> str:
        i = columns.single.get(name)
        return cells[i] if i is not None and i < len(cells) else ""

    names: dict[str, str] = {group: _clean(cell(group)) for group in GROUPS}
    if any(TOTAL.match(name) for name in names.values()):
        raise ValueError("it looks like a total, which would be counted twice")
    if not names["department"]:
        raise ValueError("the department is blank")
    if any(len(name) > MAX_NAME for name in names.values()):
        raise ValueError(f"a name is longer than {MAX_NAME} characters")
    kind = _kind(cell("kind"))
    amounts: dict[int, dict[Measure, int | None]] = {}
    if columns.yearly:
        for i, year, measure in columns.yearly:
            amounts.setdefault(year, {})[measure] = parse_money(cells[i] if i < len(cells) else "")
    else:
        amounts[parse_year(cell("fiscal_year"))] = {m: parse_money(cell(m)) for m in MEASURES}
    found = [
        Line(row, year, **names, kind=kind, budgeted=a.get("budgeted"), actual=a.get("actual"))
        for year, a in amounts.items() if any(v is not None for v in a.values())
    ]
    if not found:
        raise ValueError("it has no amount")
    return found


def _kind(text: str) -> Kind:
    word = _clean(text).lower()
    if word in REVENUE:
        return "revenue"
    if word in EXPENSE:
        return "expense"
    raise ValueError(f"“{text.strip()[:50]}” is not revenue or expense")


def _repeated(lines: Sequence[Line]) -> list[str]:
    different = {(x.fiscal_year, x.department, x.program, x.category, x.kind, x.budgeted, x.actual) for x in lines}
    count = len(lines) - len(different)
    if not count:
        return []
    return [f"{count:,} lines are identical to another line. They were kept: check the source file."]
