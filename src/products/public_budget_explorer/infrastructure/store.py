"""Budgets in Postgres. Row-level security limits every query to one organization, and every query names it."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from psycopg.types.json import Jsonb

from foundation.infrastructure.database import Database, Row
from foundation.infrastructure.jobs import PostgresJobs
from foundation.infrastructure.organization_store import OrganizationStore
from products.public_budget_explorer.domain.answers import AnswerStatus, SavedQuestion
from products.public_budget_explorer.domain.budgets import (
    Amount,
    Budget,
    BudgetInfo,
    Change,
    Comparison,
    Group,
    Kind,
    Measure,
    RejectedRow,
    SavedLine,
    Status,
    Vocabulary,
    YearTotal,
)
from products.public_budget_explorer.domain.loading import Loaded
from products.public_budget_explorer.domain.queries import LineTotal, Query, Table, incomplete

from .queries import AMOUNT, COLUMN, answer, cited

INFO = "id, name, currency, status, line_count, created_by, created_at"
LINE = "id, source_row, fiscal_year, department, program, category, kind, budgeted, actual"
QUESTION = "id, budget_id, question, method, status, query, assumptions, refusal, asked_by, asked_at"
INSERT_BATCH = 5_000


class PostgresBudgets(OrganizationStore):
    async def _count(self, sql: str) -> int:
        row = await self._one(sql)
        return row["n"] if row else 0

    async def lock(self) -> None:
        await self._one("SELECT pg_advisory_xact_lock(hashtextextended('public_budget_explorer:' || %(org)s::text, 0))")

    # Budgets
    async def count_budgets(self) -> int:
        return await self._count("SELECT count(*) AS n FROM public_budget_explorer_budgets WHERE org_id = %(org)s")

    async def count_lines(self) -> int:
        return await self._count(
            "SELECT coalesce(sum(line_count), 0)::int AS n FROM public_budget_explorer_budgets WHERE org_id = %(org)s"
        )

    async def add(self, name: str, currency: str, source: str, actor: str) -> UUID:
        row = await self._one(
            """INSERT INTO public_budget_explorer_budgets (org_id, name, currency, source, created_by)
               VALUES (%(org)s, %(name)s, %(currency)s, %(source)s, %(actor)s) RETURNING id""",
            name=name, currency=currency, source=source, actor=actor,
        )
        assert row is not None  # noqa: S101
        return row["id"]

    async def get(self, budget_id: UUID) -> Budget | None:
        row = await self._one(
            f"""SELECT {INFO}, error, rejected, rejected_count, notes FROM public_budget_explorer_budgets
                WHERE org_id = %(org)s AND id = %(id)s""",  # noqa: S608
            id=budget_id,
        )
        if row is None:
            return None
        return Budget(**{**_info(row), "rejected": [RejectedRow(**r) for r in row["rejected"]]})

    async def page(self, before: UUID | None, limit: int) -> list[BudgetInfo]:
        older = " AND id < %(before)s" if before else ""
        rows = await self._all(
            f"""SELECT {INFO} FROM public_budget_explorer_budgets WHERE org_id = %(org)s{older}
                ORDER BY id DESC LIMIT %(limit)s""",  # noqa: S608
            before=before, limit=limit,
        )
        return [BudgetInfo(**_info(r)) for r in rows]

    async def delete(self, budget_id: UUID) -> bool:
        return await self._changed(
            "DELETE FROM public_budget_explorer_budgets WHERE org_id = %(org)s AND id = %(id)s", id=budget_id
        )

    async def source(self, budget_id: UUID) -> str | None:
        row = await self._one(
            """SELECT source FROM public_budget_explorer_budgets
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'reading'""",
            id=budget_id,
        )
        return row["source"] if row else None

    async def save_lines(self, budget_id: UUID, loaded: Loaded) -> None:
        if not await self._changed(
            """UPDATE public_budget_explorer_budgets SET status = 'ready', source = NULL, line_count = %(lines)s,
                 rejected = %(rejected)s, rejected_count = %(rejected_count)s, notes = %(notes)s
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'reading'""",
            id=budget_id, lines=len(loaded.lines), rejected=Jsonb([asdict(r) for r in loaded.rejected]),
            rejected_count=loaded.rejected_count, notes=loaded.notes,
        ):
            return
        for start in range(0, len(loaded.lines), INSERT_BATCH):
            lines = loaded.lines[start : start + INSERT_BATCH]
            await self._changed(
                """INSERT INTO public_budget_explorer_lines
                     (org_id, budget_id, source_row, fiscal_year, department, program, category, kind, budgeted, actual)
                   SELECT %(org)s, %(budget)s, source_row, fiscal_year, department, program, category, kind, budgeted,
                     actual
                   FROM unnest(%(rows)s::int[], %(years)s::int[], %(departments)s::text[], %(programs)s::text[],
                     %(categories)s::text[], %(kinds)s::text[], %(budgeted)s::bigint[], %(actual)s::bigint[])
                     WITH ORDINALITY AS n(
                       source_row, fiscal_year, department, program, category, kind, budgeted, actual, position)
                   ORDER BY position""",
                budget=budget_id, rows=[x.source_row for x in lines], years=[x.fiscal_year for x in lines],
                departments=[x.department for x in lines], programs=[x.program for x in lines],
                categories=[x.category for x in lines], kinds=[x.kind for x in lines],
                budgeted=[x.budgeted for x in lines], actual=[x.actual for x in lines],
            )

    async def save_failure(self, budget_id: UUID, error: str) -> None:
        await self._changed(
            """UPDATE public_budget_explorer_budgets SET status = 'failed', source = NULL, error = %(error)s
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'reading'""",
            id=budget_id, error=error,
        )

    # Reports
    async def vocabulary(self, budget_id: UUID) -> Vocabulary:
        async def distinct(column: str) -> list[Any]:
            rows = await self._all(
                f"""SELECT DISTINCT {column} AS value FROM public_budget_explorer_lines
                    WHERE org_id = %(org)s AND budget_id = %(budget)s ORDER BY 1""",  # noqa: S608
                budget=budget_id,
            )
            return [r["value"] for r in rows if r["value"] != ""]

        names = {group: await distinct(column) for group, column in COLUMN.items()}
        return Vocabulary(await distinct("fiscal_year"), names["department"], names["program"], names["category"])

    async def year_totals(self, budget_id: UUID) -> list[YearTotal]:
        rows = await self._all(
            """SELECT fiscal_year, kind, sum(budgeted) AS budgeted, sum(actual) AS actual, count(*) AS lines,
                 count(actual) AS lines_with_actual
               FROM public_budget_explorer_lines WHERE org_id = %(org)s AND budget_id = %(budget)s
               GROUP BY fiscal_year, kind ORDER BY fiscal_year, kind""",
            budget=budget_id,
        )
        return [YearTotal(**_whole(r)) for r in rows]

    async def breakdown(
        self, budget_id: UUID, year: int, group: Group, kind: Kind, measure: Measure, limit: int
    ) -> list[Amount]:
        column, amount = COLUMN[group], AMOUNT[measure]
        rows = await self._all(
            f"""SELECT {column} AS name, sum({amount}) AS amount FROM public_budget_explorer_lines
                WHERE org_id = %(org)s AND budget_id = %(budget)s AND fiscal_year = %(year)s AND kind = %(kind)s
                GROUP BY {column} HAVING count({amount}) > 0 ORDER BY amount DESC, name LIMIT %(limit)s""",  # noqa: S608
            budget=budget_id, year=year, kind=kind, limit=limit,
        )
        return [Amount(**_whole(r)) for r in rows]

    async def compare(
        self, budget_id: UUID, years: tuple[int, int], group: Group, kind: Kind, measure: Measure,
        department: str | None, limit: int,
    ) -> Comparison:
        column, amount = COLUMN[group], AMOUNT[measure]
        inside = " AND department = %(department)s" if department else ""
        rows = [_whole(r) for r in await self._all(
            f"""WITH changes AS (
                  SELECT {column} AS name, sum({amount}) FILTER (WHERE fiscal_year = %(from)s) AS a,
                    sum({amount}) FILTER (WHERE fiscal_year = %(to)s) AS b, count(*) AS lines,
                    count(*) - count({amount}) AS blank
                  FROM public_budget_explorer_lines
                  WHERE org_id = %(org)s AND budget_id = %(budget)s AND kind = %(kind)s
                    AND fiscal_year IN (%(from)s, %(to)s){inside}
                  GROUP BY {column}),
                blanks AS (SELECT sum(blank) AS blank, sum(lines) AS lines FROM changes)
                SELECT name, a, b, blanks.blank, blanks.lines,
                  sum(a) OVER () AS all_a, sum(b) OVER () AS all_b, count(*) OVER () AS groups
                FROM changes, blanks WHERE a IS NOT NULL OR b IS NOT NULL
                ORDER BY abs(coalesce(b, 0) - coalesce(a, 0)) DESC, name LIMIT %(limit)s""",  # noqa: S608
            **{"from": years[0], "to": years[1]}, budget=budget_id, kind=kind, department=department, limit=limit,
        )]
        total = Change("", rows[0]["all_a"], rows[0]["all_b"]) if rows else Change("", None, None)
        missing = [year for year, value in zip(years, (total.a, total.b), strict=True) if value is None]
        if missing:
            return Comparison([], None, 0, [f"There are no {measure} figures for {year}." for year in missing])
        blanks = incomplete(measure, rows[0]["blank"], rows[0]["lines"])
        return Comparison([Change(r["name"], r["a"], r["b"]) for r in rows], total, rows[0]["groups"], blanks)

    async def lines(
        self, budget_id: UUID, year: int | None, department: str | None, search: str, after: UUID | None, limit: int
    ) -> list[SavedLine]:
        parts = [
            (year is not None, "fiscal_year = %(year)s"), (bool(department), "department = %(department)s"),
            (bool(search), "strpos(lower(concat_ws(chr(10), department, program, category)), lower(%(search)s)) > 0"),
            (after is not None, "id > %(after)s"),
        ]
        where = "".join(f" AND {condition}" for wanted, condition in parts if wanted)
        rows = await self._all(
            f"""SELECT {LINE} FROM public_budget_explorer_lines
                WHERE org_id = %(org)s AND budget_id = %(budget)s{where} ORDER BY id LIMIT %(limit)s""",  # noqa: S608
            budget=budget_id, year=year, department=department, search=search, after=after, limit=limit,
        )
        return [SavedLine(**r) for r in rows]

    # Answers
    async def run(self, budget_id: UUID, query: Query) -> Table:
        sql, values = answer(budget_id, query)
        cursor = await self._db.execute(sql, {"org": self._org, **values})
        columns = [c.name for c in cursor.description or []]
        rows = [list(_whole(r).values()) for r in await cursor.fetchall()]
        return Table(columns, rows, named=query.shape != "total")

    async def cited(
        self, budget_id: UUID, query: Query, names: Sequence[str] | None, limit: int
    ) -> tuple[list[LineTotal], list[SavedLine]]:
        where, values = cited(budget_id, query, names)
        totals = await self._all(
            f"""SELECT fiscal_year, count(*) AS lines, coalesce(sum(budgeted), 0) AS budgeted,
                  coalesce(sum(actual), 0) AS actual, count(budgeted) AS with_budgeted, count(actual) AS with_actual
                FROM public_budget_explorer_lines WHERE {where} GROUP BY fiscal_year""",  # noqa: S608
            **values,
        )
        lines = await self._all(
            f"SELECT {LINE} FROM public_budget_explorer_lines WHERE {where} ORDER BY id LIMIT %(limit)s",  # noqa: S608
            **values, limit=limit,
        )
        return [LineTotal(**_whole(t)) for t in totals], [SavedLine(**r) for r in lines]

    async def add_question(
        self, budget_id: UUID, question: str, method: Literal["rules", "ai"], actor: str
    ) -> UUID:
        row = await self._one(
            """INSERT INTO public_budget_explorer_questions (org_id, budget_id, question, method, asked_by)
               VALUES (%(org)s, %(budget)s, %(question)s, %(method)s, %(actor)s) RETURNING id""",
            budget=budget_id, question=question, method=method, actor=actor,
        )
        assert row is not None  # noqa: S101
        return row["id"]

    async def keep_questions(self, budget_id: UUID, newest: int) -> None:
        await self._changed(
            """DELETE FROM public_budget_explorer_questions WHERE org_id = %(org)s AND budget_id = %(budget)s
               AND id <= (SELECT id FROM public_budget_explorer_questions
                          WHERE org_id = %(org)s AND budget_id = %(budget)s
                          ORDER BY id DESC OFFSET %(newest)s LIMIT 1)""",
            budget=budget_id, newest=newest,
        )

    async def save_query(self, question_id: UUID, query: Query, assumptions: Sequence[str]) -> bool:
        return await self._changed(
            """UPDATE public_budget_explorer_questions
               SET status = 'ready', query = %(query)s, assumptions = %(assumptions)s
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'working'""",
            id=question_id, query=Jsonb(query.model_dump()), assumptions=list(assumptions),
        )

    async def save_refusal(self, question_id: UUID, reason: str, *, failed: bool) -> bool:
        return await self._changed(
            """UPDATE public_budget_explorer_questions SET status = %(status)s, refusal = %(reason)s
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'working'""",
            id=question_id, status="failed" if failed else "ready", reason=reason,
        )

    async def question(self, question_id: UUID) -> SavedQuestion | None:
        row = await self._one(
            f"SELECT {QUESTION} FROM public_budget_explorer_questions WHERE org_id = %(org)s AND id = %(id)s",  # noqa: S608
            id=question_id,
        )
        return _question(row) if row else None

    async def questions(self, budget_id: UUID, before: UUID | None, limit: int) -> list[SavedQuestion]:
        older = " AND id < %(before)s" if before else ""
        rows = await self._all(
            f"""SELECT {QUESTION} FROM public_budget_explorer_questions
                WHERE org_id = %(org)s AND budget_id = %(budget)s{older} ORDER BY id DESC LIMIT %(limit)s""",  # noqa: S608
            budget=budget_id, before=before, limit=limit,
        )
        return [_question(r) for r in rows]

    async def delete_question(self, question_id: UUID) -> bool:
        return await self._changed(
            "DELETE FROM public_budget_explorer_questions WHERE org_id = %(org)s AND id = %(id)s", id=question_id
        )


def _whole(row: Row) -> Row:
    """Postgres adds bigints up to a numeric. Cents have no fraction, so nothing is lost."""
    return {k: int(v) if isinstance(v, Decimal) else v for k, v in row.items()}


def _info(row: Row) -> Row:
    return {**row, "status": Status(row["status"])}


def _question(row: Row) -> SavedQuestion:
    query = Query.model_validate(row["query"]) if row["query"] else None
    return SavedQuestion(**{**row, "query": query, "status": AnswerStatus(row["status"])})


@dataclass(frozen=True)
class BudgetSession:
    store: PostgresBudgets
    jobs: PostgresJobs


class PostgresBudgetUnits:
    def __init__(self, database: Database):
        self._database = database

    @asynccontextmanager
    async def __call__(self, org_id: UUID) -> AsyncIterator[BudgetSession]:
        async with self._database.transaction(org_id) as connection:
            yield BudgetSession(PostgresBudgets(connection, org_id), PostgresJobs(connection))
