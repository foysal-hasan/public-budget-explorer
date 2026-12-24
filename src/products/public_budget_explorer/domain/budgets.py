"""Budgets, their lines, and the shapes of reports about them. Amounts are integer cents."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

Kind = Literal["expense", "revenue"]
Measure = Literal["budgeted", "actual"]
Group = Literal["department", "program", "category"]
GROUPS: tuple[Group, ...] = ("department", "program", "category")
CURRENCIES = {
    "USD": "$", "EUR": "€", "GBP": "£", "CAD": "CA$", "AUD": "A$", "NZD": "NZ$", "INR": "₹", "BDT": "৳", "ZAR": "R",
    "CHF": "CHF ", "SEK": "SEK ", "NOK": "NOK ", "DKK": "DKK ", "PLN": "PLN ", "BRL": "R$", "MXN": "MX$",
}


class Status(StrEnum):
    READING = "reading"
    READY = "ready"
    FAILED = "failed"


@dataclass(frozen=True)
class Line:
    source_row: int
    fiscal_year: int
    department: str
    program: str
    category: str
    kind: Kind
    budgeted: int | None
    actual: int | None


@dataclass(frozen=True)
class SavedLine(Line):
    id: UUID


@dataclass(frozen=True)
class RejectedRow:
    row: int
    reason: str


@dataclass(frozen=True)
class BudgetInfo:
    id: UUID
    name: str
    currency: str
    status: Status
    line_count: int
    created_by: str
    created_at: datetime


@dataclass(frozen=True)
class Budget(BudgetInfo):
    error: str | None
    rejected: list[RejectedRow]  # The first ones; `rejected_count` has them all.
    rejected_count: int
    notes: list[str]


@dataclass(frozen=True)
class Vocabulary:
    """Every name and year in one budget. Questions can only be about these."""

    years: list[int]
    department: list[str]
    program: list[str]
    category: list[str]

    def names(self, group: Group) -> list[str]:
        return {"department": self.department, "program": self.program, "category": self.category}[group]


@dataclass(frozen=True)
class YearTotal:
    fiscal_year: int
    kind: Kind
    budgeted: int | None
    actual: int | None
    lines: int
    lines_with_actual: int


@dataclass(frozen=True)
class Amount:
    name: str
    amount: int


@dataclass(frozen=True)
class Change:
    name: str
    a: int | None
    b: int | None

    @property
    def change(self) -> int:
        return (self.b or 0) - (self.a or 0)

    @property
    def percent(self) -> float | None:
        return round(self.change / abs(self.a) * 100, 1) if self.a else None

    @property
    def status(self) -> Literal["both", "new", "ended"]:
        return "new" if self.a is None else "ended" if self.b is None else "both"


@dataclass(frozen=True)
class Comparison:
    rows: list[Change]
    total: Change | None  # Empty when a year has no figures.
    groups: int
    warnings: list[str]


def money(cents: int, currency: str) -> str:
    whole, rest = divmod(abs(cents), 100)
    return f"{'-' if cents < 0 else ''}{CURRENCIES[currency]}{whole:,}{f'.{rest:02}' if rest else ''}"
