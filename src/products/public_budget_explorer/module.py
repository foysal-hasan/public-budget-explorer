"""Connects the parts of the public budget explorer and hands them to the service."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from foundation.infrastructure.jobs import Job
from foundation.services import ProductModule, Services

from .api.routes import build_router
from .application.budgets import READ_JOB, Budgets
from .application.questions import ASK_JOB, PRODUCT, Questions
from .infrastructure.store import PostgresBudgetUnits

DATA = Path(__file__).parent / "data"


def create(services: Services) -> ProductModule:
    units = PostgresBudgetUnits(services.database)
    budgets, questions = Budgets(units), Questions(units, services.model)

    async def read(job: Job) -> None:
        await budgets.read(_org(job), UUID(job.payload["budget_id"]))

    async def read_failed(job: Job) -> None:
        await budgets.give_up(_org(job), UUID(job.payload["budget_id"]))

    async def ask(job: Job) -> None:
        await questions.read(_org(job), UUID(job.payload["question_id"]))

    async def ask_failed(job: Job) -> None:
        await questions.give_up(_org(job), UUID(job.payload["question_id"]))

    return ProductModule(
        slug=PRODUCT,
        name="Public budget explorer",
        summary="Load a public budget, compare years and ask questions, with the source lines behind every number.",
        router=build_router(budgets, questions, (DATA / "example.csv").read_bytes()),
        jobs={READ_JOB: read, ASK_JOB: ask},
        failed_jobs={READ_JOB: read_failed, ASK_JOB: ask_failed},
    )


def _org(job: Job) -> UUID:
    if job.org_id is None:
        raise ValueError(f"{job.kind} needs an organization")
    return job.org_id
