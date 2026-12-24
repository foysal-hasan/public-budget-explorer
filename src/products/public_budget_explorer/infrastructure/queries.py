"""Turns a checked query into SQL. Column names come only from the tables below, and every value is a parameter."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from products.public_budget_explorer.domain.budgets import Group, Measure
from products.public_budget_explorer.domain.queries import Query

COLUMN: dict[Group, str] = {"department": "department", "program": "program", "category": "category"}
AMOUNT: dict[Measure, str] = {"budgeted": "budgeted", "actual": "actual"}

type Statement = tuple[str, dict[str, object]]


def _where(budget_id: UUID, query: Query) -> Statement:
    parts = ["org_id = %(org)s", "budget_id = %(budget)s", "kind = %(kind)s", "fiscal_year = ANY(%(years)s)"]
    values: dict[str, object] = {"budget": budget_id, "kind": query.kind, "years": query.years}
    for group, names in query.filters.items():
        if names:
            parts.append(f"{COLUMN[group]} = ANY(%({COLUMN[group]}s)s)")
            values[f"{COLUMN[group]}s"] = names
    if query.shape == "variance":
        parts.append("budgeted IS NOT NULL AND actual IS NOT NULL")
    return " AND ".join(parts), values


def answer(budget_id: UUID, query: Query) -> Statement:
    where, values = _where(budget_id, query)
    group, amount = COLUMN[query.group], AMOUNT[query.measure]
    lines = f"FROM public_budget_explorer_lines WHERE {where}"
    values |= {"limit": query.limit}
    if query.shape == "total":
        return f"SELECT sum({amount}) AS {amount} {lines}", values
    if query.shape == "trend":
        return (
            f"SELECT fiscal_year, sum({amount}) AS {amount} {lines} GROUP BY fiscal_year ORDER BY fiscal_year",
            values,
        )
    direction = "ASC" if query.order == "smallest" else "DESC"
    if query.shape == "rank":
        return (
            f"""SELECT {group}, sum({amount}) AS {amount} {lines} GROUP BY {group} HAVING count({amount}) > 0
                ORDER BY sum({amount}) {direction}, {group} LIMIT %(limit)s""",
            values,
        )
    if query.shape == "variance":
        side = "<" if query.order == "smallest" else ">"
        return (
            f"""SELECT {group}, sum(budgeted) AS budgeted, sum(actual) AS actual,
                  sum(actual) - sum(budgeted) AS difference {lines}
                GROUP BY {group} HAVING sum(actual) - sum(budgeted) {side} 0
                ORDER BY difference {direction}, {group} LIMIT %(limit)s""",
            values,
        )
    first, second = sorted(query.years)
    order = "abs(change) DESC" if query.order is None else f"change {direction}"
    return (
        f"""SELECT * FROM (
              SELECT {group}, sum({amount}) FILTER (WHERE fiscal_year = %(first)s) AS "{int(first)}",
                sum({amount}) FILTER (WHERE fiscal_year = %(second)s) AS "{int(second)}",
                coalesce(sum({amount}) FILTER (WHERE fiscal_year = %(second)s), 0)
                  - coalesce(sum({amount}) FILTER (WHERE fiscal_year = %(first)s), 0) AS change
              {lines} GROUP BY {group} HAVING count({amount}) > 0) changes
            ORDER BY {order}, {group} LIMIT %(limit)s""",  # noqa: S608
        values | {"first": first, "second": second},
    )


def cited(budget_id: UUID, query: Query, names: Sequence[str] | None) -> Statement:
    """The condition that finds the lines behind an answer."""
    where, values = _where(budget_id, query)
    if names is None:
        return where, values
    return f"{where} AND {COLUMN[query.group]} = ANY(%(cited)s)", values | {"cited": list(names)}
