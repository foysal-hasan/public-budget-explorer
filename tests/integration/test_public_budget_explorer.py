import asyncio
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx
import pytest

import products.public_budget_explorer.module as module
from foundation.domain.errors import Unavailable
from foundation.domain.plans import PLANS
from foundation.infrastructure.jobs import MAX_ATTEMPTS
from products.public_budget_explorer.application import questions
from tests.conftest import World
from tests.members import join

pytestmark = [pytest.mark.anyio, pytest.mark.integration]
BASE = "/api/v1/public-budget-explorer"
SMALL = b"""Fiscal Year,Department,Program,Category,Type,Budgeted,Actual
2024,Parks,Pools,Salaries,Expense,100,110
2024,Parks,Trees,Salaries,Expense,50,40
2024,Roads,Repair,Materials,Expense,300,290.50
2025,Parks,Pools,Salaries,Expense,120,
2025,Roads,Repair,Materials,Expense,250,
2025,Roads,Bridges,Materials,Expense,80,
2024,Finance,Taxes,Property Tax,Revenue,500,505
"""
SAMPLE = Path(module.__file__).parent / "data" / "example.csv"
LABELS = json.loads((Path(__file__).parents[1] / "budget_questions.json").read_text())["questions"]
DRAFT = {
    "can_answer": True, "reason": "", "shape": "total", "kind": "expense", "measure": "budgeted", "group": "department",
    "years": [2025], "departments": ["Roads"], "programs": [], "categories": [], "order": None, "limit": 50,
    "assumptions": ["Read “streets” as Roads."],
}


async def add(world: World, client: httpx.AsyncClient, data: bytes = SMALL, **form: str) -> dict[str, Any]:
    response = await client.post(f"{BASE}/budgets", files={"file": ("small.csv", data)}, data=form)
    assert response.status_code == 202 and response.json()["status"] == "reading", response.text
    await world.work()
    return (await client.get(f"{BASE}/budgets/{response.json()['id']}")).json()


async def ask(client: httpx.AsyncClient, budget: dict[str, Any], question: str, **more: Any) -> dict[str, Any]:
    body = {"question": question, **more}
    response = await client.post(f"{BASE}/budgets/{budget['id']}/questions", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def test_reports(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    budget = await add(world, client, name="Larkmoor", currency="GBP")
    assert (budget["status"], budget["line_count"], budget["name"]) == ("ready", 7, "Larkmoor")
    url = f"{BASE}/budgets/{budget['id']}"
    overview = (await client.get(f"{url}/overview")).json()
    assert overview["departments"] == ["Finance", "Parks", "Roads"]
    assert [(y["fiscal_year"], y["kind"], y["actual"]) for y in overview["years"]] == [
        (2024, "expense", 44050), (2024, "revenue", 50500), (2025, "expense", None)
    ]
    assert (await client.get(f"{url}/breakdown?year=2024")).json()[0] == {"name": "Roads", "amount": 30000}
    years = "year_from=2024&year_to=2025"
    compared = (await client.get(f"{url}/comparison?{years}&group=program")).json()
    assert {r["name"]: r["status"] for r in compared["rows"]} == {
        "Pools": "both", "Trees": "ended", "Repair": "both", "Bridges": "new"
    }
    assert compared["total"]["change"] == sum(r["change"] for r in compared["rows"]) == 0 and compared["groups"] == 4
    inside = (await client.get(f"{url}/comparison?{years}&department=Parks")).json()
    assert (inside["total"]["a"], inside["total"]["b"], inside["total"]["percent"]) == (15000, 12000, -20.0)
    missing = (await client.get(f"{url}/comparison?{years}&measure=actual")).json()
    assert missing["total"] is None and "2025" in missing["warnings"][0] and missing["rows"] == []
    assert (await client.get(f"{url}/comparison?year_from=2024&year_to=2024")).status_code == 422
    assert (await client.get(f"{url}/comparison?{years}&group=id;DROP")).status_code == 422
    assert compared["warnings"] == []
    partly = await add(world, client, SMALL.replace(b"Expense,120,", b"Expense,120,130"))
    actual = f"{BASE}/budgets/{partly['id']}/comparison?{years}&measure=actual"
    found = (await client.get(actual)).json()
    assert found["warnings"] == ["Lines without actual figures: 2 of 6. Sums may be too low."]
    assert found["groups"] == 2 and found["total"]["b"] == 13000
    first = (await client.get(f"{url}/lines?limit=4")).json()
    rest = (await client.get(f"{url}/lines?limit=4&after={first[-1]['id']}")).json()
    assert [x["source_row"] for x in first + rest] == [2, 3, 4, 5, 6, 7, 8]
    assert len((await client.get(f"{url}/lines?search=POOL&year=2024")).json()) == 1
    assert (await client.get(f"{url}/lines?search=%25")).json() == []


async def test_answers_cite_lines_that_add_up(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    budget = await add(world, client)
    answer = await ask(client, budget, "How much was spent on Parks in 2024?")
    assert answer["text"] == "Parks: $150 actual in 2024." and answer["table"]["rows"] == [[15000]]
    assert answer["check"]["ok"] and [x["source_row"] for x in answer["lines"]] == [2, 3]
    assert answer["query"]["departments"] == ["Parks"]
    changed = await ask(client, budget, "What changed between 2024 and 2025?")
    assert {r[0]: r[3] for r in changed["table"]["rows"]} == {"Parks": -3000, "Roads": 3000} and changed["check"]["ok"]
    top = await ask(client, budget, "top 1 department by budget in 2024")
    assert top["table"]["rows"] == [["Roads", 30000]] and top["line_count"] == 1 and top["check"]["ok"]
    over = await ask(client, budget, "Which program was over budget in 2024?")
    assert over["table"]["rows"] == [["Pools", 10000, 11000, 1000]] and over["check"]["ok"]
    nobody = await ask(client, budget, "Which department was over budget in 2024?")
    assert "No department was over budget" in nobody["text"] and nobody["answered"]
    trend = await ask(client, budget, "Roads budget each year")
    assert trend["table"]["rows"] == [[2024, 30000], [2025, 33000]] and trend["check"]["ok"]


async def test_missing_figures_are_not_zero(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    budget = await add(world, client)
    assert "no actual amounts" in (await ask(client, budget, "How much was spent on Parks in 2025?"))["text"]
    compared = await ask(client, budget, "Compare spending in 2024 and 2025")
    assert "cannot be compared" in compared["text"] and compared["table"] is None
    refused = await ask(client, budget, "How much was spent on ferrets in 2024?")
    assert "ferrets" in refused["text"] and not refused["answered"] and refused["query"] is None


def expected(label: dict[str, Any], rows: list[dict[str, str]]) -> Any:
    """Computed from the CSV in plain Python, without SQL and without the product's code."""
    rows = [r for r in rows if r["Type"] == label.get("kind", "Expense")
            and all(r[k] == v for k, v in label["where"].items())]
    if label["type"] == "total":
        return sum(round(float(r[label["measure"]]) * 100) for r in rows)
    if label["type"] == "change":
        before, after = (
            sum(round(float(r[label["measure"]]) * 100) for r in rows if r["Fiscal Year"] == y) for y in label["years"]
        )
        return after - before
    groups: dict[str, float] = defaultdict(float)
    for r in rows:
        variance = label["type"] == "variance"
        groups[r[label["group"]]] += (
            float(r["Actual"]) - float(r["Budgeted"]) if variance else float(r[label["measure"]])
        )
    return (min if label.get("order") == "min" else max)(groups, key=lambda name: groups[name])


async def test_labelled_questions_have_no_wrong_answers(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    budget = (await client.post(f"{BASE}/budgets/example")).json()
    await world.work()
    rows = list(csv.DictReader(SAMPLE.read_text().splitlines()))
    right = 0
    for label in LABELS:
        answer = await ask(client, budget, label["q"])
        if label["type"] == "refuse" or not answer["answered"]:
            assert not answer["answered"], label["q"]
            continue
        assert answer["check"]["ok"], label["q"]
        found = answer["table"]["rows"]
        got = {"total": found[0][0], "change": sum(r[-1] for r in found if isinstance(r[-1], int))}
        assert got.get(label["type"], found[0][0]) == expected(label, rows), label["q"]
        right += 1
    assert right == 13  # Of 15. The other two use words that are not in the data.


async def test_the_ai_only_fills_in_a_query(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    budget = await add(world, client)
    injected, declined = {"departments": ["x' OR '1'='1"]}, {"can_answer": False, "reason": "No."}
    world.model.answers = [DRAFT, DRAFT | injected, DRAFT | declined]
    asked = [await ask(client, budget, "Money for streets in 2025?", use_ai=True) for _ in range(3)]
    assert {a["status"] for a in asked} == {"working"}
    await world.work()
    good, wrong, refused = [(await client.get(f"{BASE}/questions/{a['id']}")).json() for a in asked]
    assert good["text"] == "Roads: $330 budgeted in 2025." and good["check"]["ok"] and good["method"] == "ai"
    assert good["assumptions"] == ["Read “streets” as Roads."]
    assert not wrong["answered"] and "no department named" in wrong["text"] and wrong["table"] is None
    assert not refused["answered"] and "No." in refused["text"]
    assert "Property Tax" in world.model.prompts[0] and "290" not in world.model.prompts[0]  # Names, not amounts.


async def test_without_ai_the_question_says_why(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    budget = await add(world, client)
    for answers, message in (([], "not switched on"), ([Unavailable("The AI service is busy.")], "busy")):
        world.model.answers = list(answers)
        asked = await ask(client, budget, "Money for streets?", use_ai=True)
        await world.work()
        after = (await client.get(f"{BASE}/questions/{asked['id']}")).json()
        assert after["status"] == "failed" and message in after["text"] and not after["answered"]


async def test_a_stale_job_changes_nothing_and_a_failing_one_is_reported(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    budget = await add(world, client)
    world.model.answers = [RuntimeError("bug")] * MAX_ATTEMPTS
    url = f"{BASE}/questions/{(await ask(client, budget, 'Money for streets?', use_ai=True))['id']}"
    for _ in range(MAX_ATTEMPTS):
        assert await world.worker.run_one()
        async with world.services.database.transaction() as db:
            await db.execute("UPDATE jobs SET run_at = now() WHERE failed_at IS NULL")
    assert "app failed" in (await client.get(url)).json()["text"]
    world.model.answers = [DRAFT]
    async with world.services.database.transaction() as db:
        await db.execute("UPDATE jobs SET failed_at = NULL, run_at = now(), attempts = 0")
    await world.work()
    assert (await client.get(url)).json()["status"] == "failed"


async def test_bad_files_and_input(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    failed = await add(world, client, b"a,b\n1,2\n")
    assert failed["status"] == "failed" and "No department column" in failed["error"]
    url = f"{BASE}/budgets/{failed['id']}"
    for path in ("overview", "breakdown?year=2024", "lines", "questions"):
        assert (await client.get(f"{url}/{path}")).status_code == 409
    assert (await client.post(f"{url}/questions", json={"question": "Total budget"})).status_code == 409
    empty = {"file": ("x.csv", b"")}
    assert (await client.post(f"{BASE}/budgets", files=empty)).status_code == 422
    unknown = await client.post(f"{BASE}/budgets", files={"file": ("x.csv", SMALL)}, data={"currency": "XXX"})
    assert unknown.status_code == 422 and len((await client.get(f"{BASE}/currencies")).json()) > 5
    budget = await add(world, client)
    for question in ("a", " " * 9, "x" * 501, "abc\x00"):
        body = {"question": question}
        assert (await client.post(f"{BASE}/budgets/{budget['id']}/questions", json=body)).status_code == 422


async def test_colleagues_share_budgets_and_questions(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client = await world.sign_up("sam@example.com")
    kim, budget = await join(world, client, "kim@example.com"), await add(world, client)
    monkeypatch.setattr(questions, "KEPT", 3)
    asked = [await ask(kim, budget, f"Budget for Roads in {year}?") for year in (2024, 2025, 2024, 2025)]
    listed = (await client.get(f"{BASE}/budgets/{budget['id']}/questions")).json()
    assert [q["id"] for q in listed] == [a["id"] for a in reversed(asked[1:])]
    assert listed[0]["asked_by"] == "kim@example.com"
    older = (await client.get(f"{BASE}/budgets/{budget['id']}/questions?before={listed[0]['id']}&limit=1")).json()
    assert older == listed[1:2]
    url = f"{BASE}/questions/{listed[0]['id']}"
    assert [(await client.delete(url)).status_code for _ in range(2)] == [204, 404]
    assert (await client.delete(f"{BASE}/budgets/{budget['id']}")).status_code == 204
    assert (await client.get(f"{BASE}/questions/{listed[1]['id']}")).status_code == 404


async def test_customers_cannot_reach_each_other(world: World) -> None:
    ann, bob = await world.sign_up("ann@example.com"), await world.sign_up("bob@example.com")
    budget = await add(world, ann)
    asked = await ask(ann, budget, "Total budget in 2024")
    url, question = f"{BASE}/budgets/{budget['id']}", f"{BASE}/questions/{asked['id']}"
    attempts = [
        bob.get(url), bob.delete(url), bob.get(f"{url}/overview"), bob.get(f"{url}/breakdown?year=2024"),
        bob.get(f"{url}/comparison?year_from=2024&year_to=2025"), bob.get(f"{url}/lines"), bob.get(f"{url}/questions"),
        bob.post(f"{url}/questions", json={"question": "Total budget"}), bob.get(question), bob.delete(question),
    ]
    assert [r.status_code for r in await asyncio.gather(*attempts)] == [404] * len(attempts)
    assert (await bob.get(f"{BASE}/budgets")).json() == [] and (await ann.get(question)).json() == asked


@pytest.mark.parametrize("table,rows", [("budgets", 1), ("lines", 7), ("questions", 1)])
async def test_the_database_itself_separates_customers(world: World, table: str, rows: int) -> None:
    client = await world.sign_up("sam@example.com")
    await ask(client, await add(world, client), "Total budget in 2024")
    query = f"SELECT count(*) AS n FROM public_budget_explorer_{table}"
    async with world.services.database.transaction() as db:
        assert (await (await db.execute(query)).fetchone())["n"] == 0
        org = (await (await db.execute("SELECT id FROM organizations")).fetchone())["id"]
    async with world.services.database.transaction(org) as db:
        assert (await (await db.execute(query)).fetchone())["n"] == rows


async def test_paging_and_plan_limits(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client = await world.sign_up("sam@example.com")
    monkeypatch.setitem(PLANS, "free", PLANS["free"].__class__(**{**vars(PLANS["free"]), "storage_items": 1}))
    budget = await add(world, client)
    assert (await client.post(f"{BASE}/budgets", files={"file": ("x.csv", SMALL)})).status_code == 402
    await client.delete(f"{BASE}/budgets/{budget['id']}")
    many = SMALL + b"2024,Roads,Repair,Materials,Expense,300,1\n" * 20
    full = await add(world, client, many)
    assert full["status"] == "failed" and "27 lines" in full["error"] and "keeps 20" in full["error"]
    monkeypatch.setitem(PLANS, "free", PLANS["team"])
    for _ in range(2):
        await client.post(f"{BASE}/budgets/example")
    first = (await client.get(f"{BASE}/budgets?limit=2")).json()
    assert [b["id"] for b in (await client.get(f"{BASE}/budgets?before={first[-1]['id']}")).json()] == [full["id"]]
