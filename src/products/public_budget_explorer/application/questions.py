"""Questions about a budget. Fixed rules or the AI turn one into a query. The answer cites its lines and is checked."""

from __future__ import annotations

import asyncio
from uuid import UUID

from foundation.application.ports import LanguageModel
from foundation.domain.errors import LimitReached, NotFound, Unavailable
from products.public_budget_explorer.domain.ai_planning import INSTRUCTIONS, Draft, build_prompt, verify
from products.public_budget_explorer.domain.answers import Answer, AnswerStatus, SavedQuestion
from products.public_budget_explorer.domain.planner import Plan, Refusal, plan
from products.public_budget_explorer.domain.queries import check, not_comparable, sentence, warnings

from .budgets import ready
from .ports import BudgetStore, BudgetUnits

PRODUCT = "public-budget-explorer"
ASK_JOB = "public_budget_explorer.ask"
NO_QUESTION = "There is no such question."
KEPT = 200  # The newest questions of each budget.
SHOWN = 200  # Lines that come with an answer.


class Questions:
    def __init__(self, units: BudgetUnits, model: LanguageModel):
        self._units, self._model = units, model

    async def ask(self, org_id: UUID, budget_id: UUID, question: str, use_ai: bool, actor: str) -> Answer:
        async with self._units(org_id) as unit:
            await ready(unit.store, budget_id)
            question_id = await unit.store.add_question(budget_id, question, "ai" if use_ai else "rules", actor)
            await unit.store.keep_questions(budget_id, KEPT)
            if use_ai:
                await unit.jobs.add(ASK_JOB, {"question_id": str(question_id)}, org_id)
            else:
                found = await asyncio.to_thread(plan, question, await unit.store.vocabulary(budget_id))
                await _save(unit.store, question_id, found)
            return await _answer(unit.store, question_id)

    async def read(self, org_id: UUID, question_id: UUID) -> None:
        async with self._units(org_id) as unit:
            saved = await unit.store.question(question_id)
            if saved is None or saved.status is not AnswerStatus.WORKING:
                return
            vocabulary, account = await unit.store.vocabulary(saved.budget_id), await unit.store.plan()
        try:
            draft = await self._model.structured(
                org_id=org_id, plan=account, product=PRODUCT, system=INSTRUCTIONS,
                prompt=build_prompt(saved.question, vocabulary), schema=Draft,
            )
        except (LimitReached, Unavailable) as e:
            await self._fail(org_id, question_id, e.message)
            return
        async with self._units(org_id) as unit:
            await _save(unit.store, question_id, verify(draft, vocabulary))

    async def give_up(self, org_id: UUID, question_id: UUID) -> None:
        await self._fail(org_id, question_id, "The app failed while the AI was reading this question.")

    async def _fail(self, org_id: UUID, question_id: UUID, error: str) -> None:
        async with self._units(org_id) as unit:
            await unit.store.save_refusal(question_id, error, failed=True)

    async def get(self, org_id: UUID, question_id: UUID) -> Answer:
        async with self._units(org_id) as unit:
            return await _answer(unit.store, question_id)

    async def page(self, org_id: UUID, budget_id: UUID, before: UUID | None, limit: int) -> list[SavedQuestion]:
        async with self._units(org_id) as unit:
            await ready(unit.store, budget_id)
            return await unit.store.questions(budget_id, before, limit)

    async def delete(self, org_id: UUID, question_id: UUID) -> None:
        async with self._units(org_id) as unit:
            if not await unit.store.delete_question(question_id):
                raise NotFound(NO_QUESTION)


async def _save(store: BudgetStore, question_id: UUID, found: Plan | Refusal) -> None:
    if isinstance(found, Plan):
        await store.save_query(question_id, found.query, found.assumptions)
    else:
        await store.save_refusal(question_id, found.reason, failed=False)


async def _answer(store: BudgetStore, question_id: UUID) -> Answer:
    saved = await store.question(question_id)
    if saved is None:
        raise NotFound(NO_QUESTION)
    query = saved.query
    if query is None:
        return Answer(saved, saved.refusal or "", answered=False)
    budget = await ready(store, saved.budget_id)
    if query.shape == "compare":
        totals = [t for t in await store.year_totals(saved.budget_id) if t.kind == query.kind]
        if reason := not_comparable(query, totals):
            return Answer(saved, reason, answered=True)
    table = await store.run(saved.budget_id, query)
    # A list of groups may be shortened, so only lines of the groups in the answer are cited.
    names = [str(row[0]) for row in table.rows] if query.shape in ("rank", "variance", "compare") else None
    cited, lines = await store.cited(saved.budget_id, query, names, SHOWN)
    return Answer(
        saved, sentence(query, table, budget.currency), answered=True, table=table, lines=lines,
        line_count=sum(t.lines for t in cited), check=check(query, table, cited), warnings=warnings(query, cited),
    )
