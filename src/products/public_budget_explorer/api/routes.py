"""HTTP routes. They translate between JSON and the use cases, and nothing else."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, UploadFile

from foundation.api.dependencies import PrincipalDep
from foundation.api.text import Text
from foundation.domain.errors import InvalidInput
from products.public_budget_explorer.application.budgets import Budgets
from products.public_budget_explorer.application.questions import Questions
from products.public_budget_explorer.domain.budgets import CURRENCIES, Group, Kind, Measure

from .schemas import (
    AmountOut,
    AnswerOut,
    BudgetInfoOut,
    BudgetOut,
    ComparisonOut,
    CurrencyOut,
    LineOut,
    OverviewOut,
    QuestionIn,
    QuestionOut,
    YearOut,
)

Limit = Annotated[int, Query(ge=1, le=100)]
Before = Annotated[UUID | None, Query(description="Return entries older than this id")]
Year = Annotated[int, Query(ge=1900, le=2100)]
Name = Annotated[Text | None, Query(max_length=200)]


def build_router(budgets: Budgets, questions: Questions, example: bytes) -> APIRouter:
    router = APIRouter(tags=["Public budget explorer"])

    @router.get("/currencies")
    async def list_currencies(_: PrincipalDep) -> list[CurrencyOut]:
        """The currencies a budget can have. The currency only changes how amounts are shown."""
        return CurrencyOut.all()

    @router.post("/budgets", status_code=202)
    async def add_budget(
        file: Annotated[UploadFile, File()], who: PrincipalDep, name: Annotated[Text, Form(max_length=120)] = "",
        currency: Annotated[str, Form(max_length=3)] = "USD",
    ) -> BudgetOut:
        """A CSV of up to 5 MB with a department column, and a year column with budgeted or actual amounts, or one
        column per year. It is read in the background: read the budget until its status is no longer `reading`."""
        if currency not in CURRENCIES:
            raise InvalidInput(f"Choose one of these currencies: {', '.join(CURRENCIES)}.")
        data = await file.read()
        found = await budgets.add(who.org_id, name or file.filename or "", currency, data, who.actor)
        return BudgetOut.model_validate(found)

    @router.post("/budgets/example", status_code=202)
    async def add_example(who: PrincipalDep) -> BudgetOut:
        """The invented budget of a city, to try the product with."""
        name = "Example: City of Larkmoor (invented)"
        return BudgetOut.model_validate(await budgets.add(who.org_id, name, "USD", example, who.actor))

    @router.get("/budgets")
    async def list_budgets(who: PrincipalDep, before: Before = None, limit: Limit = 50) -> list[BudgetInfoOut]:
        return [BudgetInfoOut.model_validate(b) for b in await budgets.page(who.org_id, before, limit)]

    @router.get("/budgets/{budget_id}")
    async def get_budget(budget_id: UUID, who: PrincipalDep) -> BudgetOut:
        return BudgetOut.model_validate(await budgets.get(who.org_id, budget_id))

    @router.delete("/budgets/{budget_id}", status_code=204)
    async def delete_budget(budget_id: UUID, who: PrincipalDep) -> None:
        """Deletes its lines and questions too."""
        await budgets.delete(who.org_id, budget_id)

    @router.get("/budgets/{budget_id}/overview")
    async def overview(budget_id: UUID, who: PrincipalDep) -> OverviewOut:
        """Budgeted and actual totals of every year, and the names of the departments."""
        years, names = await budgets.overview(who.org_id, budget_id)
        return OverviewOut(years=[YearOut.model_validate(y) for y in years], departments=names.department)

    @router.get("/budgets/{budget_id}/breakdown")
    async def breakdown(
        budget_id: UUID, year: Year, who: PrincipalDep, group: Group = "department", kind: Kind = "expense",
        measure: Measure = "budgeted",
    ) -> list[AmountOut]:
        """The 500 largest amounts of one year."""
        found = await budgets.breakdown(who.org_id, budget_id, year, group, kind, measure)
        return [AmountOut.model_validate(a) for a in found]

    @router.get("/budgets/{budget_id}/comparison")
    async def compare(
        budget_id: UUID, year_from: Year, year_to: Year, who: PrincipalDep, group: Group = "department",
        kind: Kind = "expense", measure: Measure = "budgeted", department: Name = None,
    ) -> ComparisonOut:
        """The change of each group between two years, the largest first."""
        years = year_from, year_to
        return ComparisonOut.of(
            await budgets.compare(who.org_id, budget_id, years, group, kind, measure, department)
        )

    @router.get("/budgets/{budget_id}/lines")
    async def list_lines(
        budget_id: UUID, who: PrincipalDep, year: Year | None = None, department: Name = None,
        search: Annotated[Text, Query(max_length=100)] = "",
        after: Annotated[UUID | None, Query(description="Return lines that come after this id")] = None,
        limit: Limit = 50,
    ) -> list[LineOut]:
        """The lines of the file with their row numbers. `search` looks in all three names."""
        found = await budgets.lines(who.org_id, budget_id, year, department, search, after, limit)
        return [LineOut.model_validate(x) for x in found]

    @router.post("/budgets/{budget_id}/questions", status_code=201)
    async def ask(budget_id: UUID, body: QuestionIn, who: PrincipalDep) -> AnswerOut:
        """Without AI the answer is in the reply. With AI, read the question until its status is no longer
        `working`. The newest 200 questions of a budget are kept."""
        return AnswerOut.full(
            await questions.ask(who.org_id, budget_id, body.question.strip(), body.use_ai, who.actor)
        )

    @router.get("/budgets/{budget_id}/questions")
    async def list_questions(
        budget_id: UUID, who: PrincipalDep, before: Before = None, limit: Limit = 50
    ) -> list[QuestionOut]:
        return [QuestionOut.of(q) for q in await questions.page(who.org_id, budget_id, before, limit)]

    @router.get("/questions/{question_id}")
    async def get_answer(question_id: UUID, who: PrincipalDep) -> AnswerOut:
        return AnswerOut.full(await questions.get(who.org_id, question_id))

    @router.delete("/questions/{question_id}", status_code=204)
    async def delete_question(question_id: UUID, who: PrincipalDep) -> None:
        await questions.delete(who.org_id, question_id)

    return router
