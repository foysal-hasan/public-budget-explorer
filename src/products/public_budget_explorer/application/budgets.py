"""Adding budgets, reading them in the background, and fixed reports about them."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from uuid import UUID

from foundation.domain.errors import Conflict, InvalidInput, LimitReached, NotFound
from foundation.domain.plans import PLANS
from products.public_budget_explorer.domain.budgets import (
    Amount,
    Budget,
    BudgetInfo,
    Comparison,
    Group,
    Kind,
    Measure,
    SavedLine,
    Status,
    Vocabulary,
    YearTotal,
)
from products.public_budget_explorer.domain.loading import decode_csv, load_csv

from .ports import BudgetStore, BudgetUnits

READ_JOB = "public_budget_explorer.read"
NOT_FOUND = "There is no such budget."
STORAGE_ITEM = 20  # Budget lines that count as one item of a plan's storage.
MAX_GROUPS = 500  # Shown in one report.


async def ready(store: BudgetStore, budget_id: UUID) -> Budget:
    budget = await store.get(budget_id)
    if budget is None:
        raise NotFound(NOT_FOUND)
    if budget.status is not Status.READY:
        raise Conflict("This budget has no lines to look at yet.")
    return budget


class Budgets:
    def __init__(self, units: BudgetUnits):
        self._units = units

    async def add(self, org_id: UUID, name: str, currency: str, data: bytes, actor: str) -> Budget:
        text = decode_csv(data)
        async with self._units(org_id) as unit:
            await unit.store.lock()
            limit = PLANS[await unit.store.plan()].storage_items
            if await unit.store.count_budgets() >= limit:
                raise LimitReached(f"Your plan keeps {limit:,} budgets. Delete one or upgrade.")
            budget_id = await unit.store.add(name.strip()[:120] or "Untitled budget", currency, text, actor)
            await unit.jobs.add(READ_JOB, {"budget_id": str(budget_id)}, org_id)
        return await self.get(org_id, budget_id)

    async def read(self, org_id: UUID, budget_id: UUID) -> None:
        async with self._units(org_id) as unit:
            source = await unit.store.source(budget_id)
        if source is None:
            return
        try:
            loaded = await asyncio.to_thread(load_csv, source)
        except InvalidInput as e:
            await self._fail(org_id, budget_id, e.message)
            return
        async with self._units(org_id) as unit:
            await unit.store.lock()
            limit = PLANS[await unit.store.plan()].storage_items * STORAGE_ITEM
            if await unit.store.count_lines() + len(loaded.lines) <= limit:
                await unit.store.save_lines(budget_id, loaded)
                return
        await self._fail(
            org_id, budget_id,
            f"This file has {len(loaded.lines):,} lines. Your plan keeps {limit:,} in all budgets together.",
        )

    async def give_up(self, org_id: UUID, budget_id: UUID) -> None:
        await self._fail(org_id, budget_id, "The app failed while reading this file.")

    async def _fail(self, org_id: UUID, budget_id: UUID, error: str) -> None:
        async with self._units(org_id) as unit:
            await unit.store.save_failure(budget_id, error)

    async def get(self, org_id: UUID, budget_id: UUID) -> Budget:
        async with self._units(org_id) as unit:
            budget = await unit.store.get(budget_id)
        if budget is None:
            raise NotFound(NOT_FOUND)
        return budget

    async def page(self, org_id: UUID, before: UUID | None, limit: int) -> list[BudgetInfo]:
        async with self._units(org_id) as unit:
            return await unit.store.page(before, limit)

    async def delete(self, org_id: UUID, budget_id: UUID) -> None:
        async with self._units(org_id) as unit:
            if not await unit.store.delete(budget_id):
                raise NotFound(NOT_FOUND)

    # Reports
    async def overview(self, org_id: UUID, budget_id: UUID) -> tuple[list[YearTotal], Vocabulary]:
        async with self._units(org_id) as unit:
            await ready(unit.store, budget_id)
            return await unit.store.year_totals(budget_id), await unit.store.vocabulary(budget_id)

    async def breakdown(
        self, org_id: UUID, budget_id: UUID, year: int, group: Group, kind: Kind, measure: Measure
    ) -> Sequence[Amount]:
        async with self._units(org_id) as unit:
            await ready(unit.store, budget_id)
            return await unit.store.breakdown(budget_id, year, group, kind, measure, MAX_GROUPS)

    async def compare(
        self, org_id: UUID, budget_id: UUID, years: tuple[int, int], group: Group, kind: Kind, measure: Measure,
        department: str | None,
    ) -> Comparison:
        if years[0] == years[1]:
            raise InvalidInput("Choose two different years.")
        async with self._units(org_id) as unit:
            await ready(unit.store, budget_id)
            return await unit.store.compare(budget_id, years, group, kind, measure, department, MAX_GROUPS)

    async def lines(
        self, org_id: UUID, budget_id: UUID, year: int | None, department: str | None, search: str,
        after: UUID | None, limit: int,
    ) -> list[SavedLine]:
        async with self._units(org_id) as unit:
            await ready(unit.store, budget_id)
            return await unit.store.lines(budget_id, year, department, search.strip(), after, limit)
