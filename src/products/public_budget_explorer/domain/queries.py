"""A question as data. Every part comes from a fixed list or is a name or year of the budget, so neither a customer
nor the AI ever writes SQL. The store turns a query into SQL with parameters."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .budgets import GROUPS, Group, Kind, Measure, Vocabulary, YearTotal, money

Shape = Literal["total", "rank", "variance", "compare", "trend"]
Order = Literal["largest", "smallest"]
MAX_ROWS = 50
Names = Annotated[list[str], Field(max_length=50)]


class Query(BaseModel):
    """`total`: one sum. `rank`: a sum for each group. `variance`: groups that went over budget (largest first) or
    under it (smallest first). `compare`: each group in two years, by growth, by cuts, or by size of change when there
    is no order. `trend`: a sum for each year."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    shape: Shape
    kind: Kind
    measure: Measure
    group: Group
    years: Annotated[list[int], Field(min_length=1, max_length=100)]
    departments: Names = []
    programs: Names = []
    categories: Names = []
    order: Order | None = None
    limit: Annotated[int, Field(ge=1, le=MAX_ROWS)] = MAX_ROWS

    @property
    def filters(self) -> dict[Group, list[str]]:
        """Names in one list widen the search, and different lists narrow it."""
        return {"department": self.departments, "program": self.programs, "category": self.categories}


@dataclass(frozen=True)
class Table:
    """`columns` start with the name of the group or year, if there is one. All other values are cents."""

    columns: list[str]
    rows: list[list[str | int | None]]
    named: bool  # The first column is a name or a year, not an amount.


@dataclass(frozen=True)
class LineTotal:
    """What the cited lines of one year add up to. Counted apart from the answer, to check it."""

    fiscal_year: int
    lines: int
    budgeted: int
    actual: int
    with_budgeted: int
    with_actual: int


@dataclass(frozen=True)
class Check:
    ok: bool
    message: str


def problem(query: Query, vocabulary: Vocabulary) -> str | None:
    """Why this budget cannot answer the query, or None."""
    if missing := [str(y) for y in query.years if y not in vocabulary.years]:
        years = ", ".join(map(str, vocabulary.years))
        return f"There is no data for {', '.join(missing)}. Years in this budget: {years}."
    for group in GROUPS:
        known = set(vocabulary.names(group))
        if unknown := [name for name in query.filters[group] if name not in known]:
            return f"There is no {group} named {', '.join(f'“{name}”' for name in unknown)}."
    if query.shape == "compare" and len(set(query.years)) != 2:
        return "Name two different years to compare."
    if query.shape == "variance" and query.order is None:
        return "Say whether to look for spending over or under the budget."
    return None


def not_comparable(query: Query, totals: Sequence[YearTotal]) -> str | None:
    """Missing is not zero: without any figures for a year there is no change to report."""
    known = {t.fiscal_year for t in totals if getattr(t, query.measure) is not None}
    if query.shape != "compare" or not (missing := [y for y in query.years if y not in known]):
        return None
    return f"The years cannot be compared: there are no {query.measure} {query.kind} amounts for {missing[0]}."


def sentence(query: Query, table: Table, currency: str) -> str:
    """The result in words, with values from the table only."""
    years = " and ".join(map(str, query.years))
    named = [name for names in query.filters.values() for name in names]
    subject = " and ".join(named) or f"all {query.kind} lines"
    subject = subject[0].upper() + subject[1:]
    amounts = [[_cents(v) for v in row[table.named :]] for row in table.rows]
    if not amounts or all(v is None for row in amounts for v in row):
        if query.shape == "variance":
            side = "over" if query.order == "largest" else "under"
            return f"No {query.group} was {side} budget in {years}, among lines that have both figures."
        return f"There are no {query.measure} amounts for {subject} in {years}."

    def cash(value: int | None) -> str:
        return "no figure" if value is None else money(value, currency)

    first, name = amounts[0], str(table.rows[0][0] or f"(no {query.group} named)")
    if query.shape == "total":
        return f"{subject}: {cash(first[0])} {query.measure} in {years}."
    if query.shape == "rank":
        rank = "lowest" if query.order == "smallest" else "highest"
        return f"{name} has the {rank} {query.measure} {query.kind} in {years}: {cash(first[0])}."
    if query.shape == "variance":
        side = "over" if query.order == "largest" else "under"
        return f"{name} was {side} budget by the most in {years}: {cash(abs(first[2] or 0))}."
    if query.shape == "compare":
        return _comparison(query, amounts, name, subject, currency)
    known = [(row[0], values[0]) for row, values in zip(table.rows, amounts, strict=True) if values[0] is not None]
    (start, before), (end, after) = known[0], known[-1]
    return f"{subject} went from {cash(before)} in {start} to {cash(after)} in {end} ({query.measure})."


def _comparison(
    query: Query, amounts: Sequence[Sequence[int | None]], name: str, subject: str, currency: str
) -> str:
    years = sorted(query.years)
    before, after, change = amounts[0]
    if 1 < len(amounts) < query.limit:
        start, end = (sum(row[i] or 0 for row in amounts) for i in (0, 1))
        return (
            f"{subject}: {money(start, currency)} in {years[0]} and {money(end, currency)} in {years[1]}, a change of "
            f"{money(end - start, currency)} ({query.measure}). {name} is first in the list below, with a change of "
            f"{money(change or 0, currency)}."
        )
    then, now = (money(v, currency) if v is not None else f"no {query.measure} amount" for v in (before, after))
    return (
        f"{name} is first in the list: {then} in {years[0]} and {now} in {years[1]}, a change of "
        f"{money(change or 0, currency)}."
    )


def _cents(value: str | int | None) -> int | None:
    return value if isinstance(value, int) else None


def check(query: Query, table: Table, totals: Sequence[LineTotal]) -> Check | None:
    """Do the cited lines add up to the amounts in the answer?"""
    lines = sum(t.lines for t in totals)
    if not lines or not table.rows:
        return None
    sums = [sum(_cents(row[i]) or 0 for row in table.rows) for i in range(table.named, len(table.columns))]
    if query.shape == "compare":
        by_year = {t.fiscal_year: getattr(t, query.measure) for t in totals}
        right = sums[:2] == [by_year.get(year, 0) for year in sorted(query.years)]
    elif query.shape == "variance":
        right = sums[:2] == [sum(t.budgeted for t in totals), sum(t.actual for t in totals)]
    else:
        right = sums[0] == sum(getattr(t, query.measure) for t in totals)
    if right:
        return Check(True, f"The {lines:,} cited lines add up to the amounts in the answer.")
    return Check(False, "The cited lines do not add up to the amounts in the answer. Do not rely on it.")


def warnings(query: Query, totals: Sequence[LineTotal]) -> list[str]:
    if query.shape == "variance":
        return []
    lines = sum(t.lines for t in totals)
    blank = lines - sum(t.with_budgeted if query.measure == "budgeted" else t.with_actual for t in totals)
    return incomplete(query.measure, blank, lines)


def incomplete(measure: Measure, blank: int, lines: int) -> list[str]:
    if not 0 < blank < lines:
        return []
    return [f"Lines without {measure} figures: {blank:,} of {lines:,}. Sums may be too low."]
