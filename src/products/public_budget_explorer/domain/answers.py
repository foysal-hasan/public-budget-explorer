"""Saved questions, and answers with the lines behind them."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from .budgets import SavedLine
from .queries import Check, Query, Table


class AnswerStatus(StrEnum):
    WORKING = "working"
    READY = "ready"
    FAILED = "failed"


@dataclass(frozen=True)
class SavedQuestion:
    """Keeps the query, not its result: the lines of a budget never change, so it can be run again."""

    id: UUID
    budget_id: UUID
    question: str
    method: Literal["rules", "ai"]
    status: AnswerStatus
    query: Query | None
    assumptions: list[str]
    refusal: str | None
    asked_by: str
    asked_at: datetime


@dataclass(frozen=True)
class Answer:
    saved: SavedQuestion
    text: str
    answered: bool
    table: Table | None = None
    lines: list[SavedLine] | None = None
    line_count: int = 0
    check: Check | None = None
    warnings: list[str] | None = None
