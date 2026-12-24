"""Request and response shapes. Amounts are integers in hundredths of the budget's currency."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from foundation.api.text import Text
from products.public_budget_explorer.domain.answers import Answer, AnswerStatus, SavedQuestion
from products.public_budget_explorer.domain.budgets import CURRENCIES, Comparison, Kind, Status
from products.public_budget_explorer.domain.queries import Query

Cents = Annotated[int, Field(description="Hundredths of the currency")]


class FromDomain(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class QuestionIn(BaseModel):
    question: Text = Field(
        min_length=3, max_length=500, pattern=r"\S", examples=["How much was spent on Road Repair in 2025?"]
    )
    use_ai: bool = Field(default=False, description="The AI reads the question. It sees the names in the budget")


class CurrencyOut(BaseModel):
    code: str
    sign: str

    @classmethod
    def all(cls) -> list[Self]:
        return [cls(code=code, sign=sign.strip()) for code, sign in CURRENCIES.items()]


class BudgetInfoOut(FromDomain):
    id: UUID
    name: str
    currency: str
    status: Status
    line_count: int
    created_by: str
    created_at: datetime


class RejectedOut(FromDomain):
    row: int
    reason: str


class BudgetOut(BudgetInfoOut):
    error: str | None
    rejected: list[RejectedOut] = Field(description="Rows that were left out, and why. At most 100 are listed")
    rejected_count: int
    notes: list[str]


class YearOut(FromDomain):
    fiscal_year: int
    kind: Kind
    budgeted: Cents | None
    actual: Cents | None
    lines: int
    lines_with_actual: int


class OverviewOut(BaseModel):
    years: list[YearOut]
    departments: list[str]


class AmountOut(FromDomain):
    name: str
    amount: Cents


class ChangeOut(FromDomain):
    name: str
    a: Cents | None
    b: Cents | None
    change: Cents
    percent: float | None
    status: Literal["both", "new", "ended"]


class ComparisonOut(FromDomain):
    rows: list[ChangeOut] = Field(description="The largest changes first. At most 500")
    total: ChangeOut | None = Field(description="Of all groups. Empty when a year has no figures")
    groups: int
    warnings: list[str]
    note: str = "Amounts are not adjusted for inflation."

    @classmethod
    def of(cls, comparison: Comparison) -> Self:
        return cls.model_validate(comparison)


class LineOut(FromDomain):
    id: UUID
    source_row: int = Field(description="The row in the uploaded file")
    fiscal_year: int
    department: str
    program: str
    category: str
    kind: Kind
    budgeted: Cents | None
    actual: Cents | None


class CheckOut(FromDomain):
    ok: bool
    message: str


class QuestionOut(FromDomain):
    id: UUID
    budget_id: UUID
    question: str
    method: Literal["rules", "ai"]
    status: AnswerStatus
    asked_by: str
    asked_at: datetime

    @classmethod
    def of(cls, saved: SavedQuestion) -> Self:
        return cls.model_validate(saved)


class TableOut(FromDomain):
    columns: list[str]
    rows: list[list[str | int | None]]
    named: bool = Field(description="The first column is a name or a year. All other values are amounts")


class AnswerOut(QuestionOut):
    answered: bool
    text: str = Field(description="The answer, or why there is none")
    query: Query | None = Field(description="What was calculated")
    assumptions: list[str]
    table: TableOut | None
    lines: list[LineOut] = Field(description="The first 200 lines behind the answer")
    line_count: int
    check: CheckOut | None = Field(description="Whether the lines add up to the answer")
    warnings: list[str]

    @classmethod
    def full(cls, answer: Answer) -> Self:
        return cls.model_validate({
            **vars(answer.saved), **vars(answer), "lines": answer.lines or [], "warnings": answer.warnings or [],
        })
