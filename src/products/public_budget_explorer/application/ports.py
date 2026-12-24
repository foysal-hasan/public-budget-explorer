"""Storage the budgets need. Each unit of work belongs to one organization."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from typing import Literal, Protocol
from uuid import UUID

from foundation.application.ports import JobQueue
from products.public_budget_explorer.domain.answers import SavedQuestion
from products.public_budget_explorer.domain.budgets import (
    Amount,
    Budget,
    BudgetInfo,
    Comparison,
    Group,
    Kind,
    Measure,
    SavedLine,
    Vocabulary,
    YearTotal,
)
from products.public_budget_explorer.domain.loading import Loaded
from products.public_budget_explorer.domain.queries import LineTotal, Query, Table


class BudgetStore(Protocol):
    async def plan(self) -> str: ...
    async def lock(self) -> None:
        """Serialize changes that are checked against the plan's limits."""

    async def count_budgets(self) -> int: ...
    async def count_lines(self) -> int: ...
    async def add(self, name: str, currency: str, source: str, actor: str) -> UUID: ...
    async def get(self, budget_id: UUID) -> Budget | None: ...
    async def page(self, before: UUID | None, limit: int) -> list[BudgetInfo]: ...
    async def delete(self, budget_id: UUID) -> bool: ...
    async def source(self, budget_id: UUID) -> str | None:
        """The uploaded text, while it waits to be read."""

    async def save_lines(self, budget_id: UUID, loaded: Loaded) -> None:
        """Only while the budget is being read. The uploaded text is removed."""

    async def save_failure(self, budget_id: UUID, error: str) -> None:
        """Only while the budget is being read. The uploaded text is removed."""

    async def vocabulary(self, budget_id: UUID) -> Vocabulary: ...
    async def year_totals(self, budget_id: UUID) -> list[YearTotal]: ...
    async def breakdown(
        self, budget_id: UUID, year: int, group: Group, kind: Kind, measure: Measure, limit: int
    ) -> list[Amount]:
        """Largest first."""

    async def compare(
        self, budget_id: UUID, years: tuple[int, int], group: Group, kind: Kind, measure: Measure,
        department: str | None, limit: int,
    ) -> Comparison:
        """The largest changes first. The total covers all groups."""

    async def lines(
        self, budget_id: UUID, year: int | None, department: str | None, search: str, after: UUID | None, limit: int
    ) -> list[SavedLine]: ...

    async def run(self, budget_id: UUID, query: Query) -> Table: ...
    async def cited(
        self, budget_id: UUID, query: Query, names: Sequence[str] | None, limit: int
    ) -> tuple[list[LineTotal], list[SavedLine]]:
        """Totals of all lines behind an answer, and the first of these lines. `names` limits the groups."""

    async def add_question(
        self, budget_id: UUID, question: str, method: Literal["rules", "ai"], actor: str
    ) -> UUID: ...
    async def keep_questions(self, budget_id: UUID, newest: int) -> None: ...
    async def save_query(self, question_id: UUID, query: Query, assumptions: Sequence[str]) -> bool:
        """Only while the question is being read."""

    async def save_refusal(self, question_id: UUID, reason: str, *, failed: bool) -> bool:
        """Only while the question is being read. `failed` means that nobody could read it."""

    async def question(self, question_id: UUID) -> SavedQuestion | None: ...
    async def questions(self, budget_id: UUID, before: UUID | None, limit: int) -> list[SavedQuestion]: ...
    async def delete_question(self, question_id: UUID) -> bool: ...


class BudgetUnit(Protocol):
    @property
    def store(self) -> BudgetStore: ...
    @property
    def jobs(self) -> JobQueue: ...


class BudgetUnits(Protocol):
    def __call__(self, org_id: UUID) -> AbstractAsyncContextManager[BudgetUnit]: ...
