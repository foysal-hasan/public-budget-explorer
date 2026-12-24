import time
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest

from foundation.domain.errors import InvalidInput
from products.public_budget_explorer.domain.ai_planning import Draft, build_prompt, verify
from products.public_budget_explorer.domain.budgets import Change, Vocabulary, YearTotal, money
from products.public_budget_explorer.domain.loading import decode_csv, load_csv, parse_money, parse_year
from products.public_budget_explorer.domain.planner import Plan, Refusal, plan
from products.public_budget_explorer.domain.queries import (
    LineTotal,
    Query,
    Table,
    check,
    not_comparable,
    sentence,
    warnings,
)
from products.public_budget_explorer.infrastructure.queries import answer, cited

WIDE = """Agency;Division;2024 Budget;2024 Actual;2025 Budget;Contact
Roads;Resurfacing;$1,200,000;1,310,450.75;$1,350,000;Synthetic data
Roads;Bridges;800,000;(12,000);;Synthetic data
Libraries;Main Branch;450,000;441,200;470,000;Synthetic data
Libraries;Bookmobile;n/a;;65,000;Synthetic data
Parks;Playgrounds;about 90k;88,000;95,000;Synthetic data
Total;;2,450,000;1,739,650.75;1,980,000;Synthetic data
"""
NAMES = Vocabulary(
    [2023, 2024, 2025, 2026], ["Parks", "Police", "Roads", "Полиция"],
    ["Parks Maintenance", "Repair", "Revenue Office"], ["Salaries"],
)


@pytest.mark.parametrize("text,cents", [
    ("$1,200.50", 120050), ("(300)", -30000), ("-300", -30000), ("300-", -30000), ("$-3.5", -350), ("", None),
    ("n/a", None), ("0", 0), ("\u22125", -500), (".5", 50), ("12,34,567", 123456700), ("1200.4999999", 120050),
    ("1 200", 120000), ("£-300", -30000), ("€ -3", -300), ("$(300)", -30000), ("₹12,34,567", 123456700),
    ("CHF 1200", 120000), ("1200 kr", 120000), ("R$ 5", 500), ("৳ 500", 50000),
])
def test_money(text: str, cents: int | None) -> None:
    assert parse_money(text) == cents


@pytest.mark.parametrize("text", [
    "about 90k", "12%", "1e9", "nan", ".", "1.200,50", "1234,50", "1,20", "1.200", "9" * 14, "9" * 5_000, "１２",
    "3-00", "($300", "300)", "--3", "5$3",
])
def test_amounts_that_could_be_misread_are_refused(text: str) -> None:
    with pytest.raises(ValueError):
        parse_money(text)


def test_years() -> None:
    texts = ("2025", "FY2025", "2024-25", "2024/2025", " fy 2025 ")
    assert [parse_year(t) for t in texts] == [2025] * 5 and parse_year("1999-00") == 2000
    for text in ("2024-27", "25", "", "2025" * 1000):
        with pytest.raises(ValueError):
            parse_year(text)


def test_a_wide_and_messy_file() -> None:
    loaded = load_csv(WIDE)
    assert [(r.row, r.reason[:12]) for r in loaded.rejected] == [(6, "“about 90k” "), (7, "it looks lik")]
    bridges = next(x for x in loaded.lines if x.program == "Bridges")
    assert (bridges.fiscal_year, bridges.actual, bridges.source_row) == (2024, -1200000, 3)
    assert "contact" in loaded.notes[0] and "expense" in loaded.notes[1] and loaded.rejected_count == 2
    assert load_csv("\n\n" + WIDE).rejected[0].row == 8


def test_columns_that_would_overwrite_each_other_are_reported() -> None:
    loaded = load_csv("department,2025 Adopted,2025 Budget\nRoads,100,999\nRoads,100,999\n")
    assert [x.budgeted for x in loaded.lines] == [10000, 10000]
    assert "2025 budget" in loaded.notes[0] and "identical" in loaded.notes[2]


@pytest.mark.parametrize("text", [
    "a,b\n1,2\n", "department,budget\nx,1\n", "year,department\n2024,x\n", "year,department,budget\n2024,Total,5\n",
    "department,2024-29 budget\nx,1\n", "department," + ",".join(f"{y} budget" for y in range(1930, 2000)) + "\nx,1\n",
    'year,department,budget\n2024,"' + "x" * 200_000 + '",1\n',
])
def test_unusable_files(text: str) -> None:
    with pytest.raises(InvalidInput):
        load_csv(text)


def test_encodings() -> None:
    assert decode_csv("Santé".encode("cp1252")) == "Santé" == decode_csv("\ufeffSanté".encode())
    for data in (b"", b" \n", "year".encode("utf-16")):
        with pytest.raises(InvalidInput):
            decode_csv(data)


def read(question: str) -> Query:
    found = plan(question, NAMES)
    assert isinstance(found, Plan), found
    return found.query


def refusal(question: str) -> str:
    found = plan(question, NAMES)
    assert isinstance(found, Refusal), found
    return found.reason


def test_questions_become_queries() -> None:
    q = read("How much was spent on Parks Maintenance and Police in 2025?")
    assert (q.shape, q.measure, q.years) == ("total", "actual", [2025])
    assert (q.departments, q.programs, q.categories) == (["Police"], ["Parks Maintenance"], [])
    q = read("Top three programs by budget in 2024")
    assert (q.shape, q.group, q.limit, q.order, q.measure) == ("rank", "program", 3, "largest", "budgeted")
    assert read("Which department cost the least?").order == "smallest"
    q = read("Which departments went over budget in 2024?")
    assert (q.shape, q.order) == ("variance", "largest") and read("What was underspent?").order == "smallest"
    q = read("How did Roads change from 2023 to 2025?")
    assert (q.shape, q.years, q.group, q.order) == ("compare", [2023, 2025], "program", None)
    assert read("What was cut in 2025?").years == [2024, 2025] and read("What was cut?").order == "smallest"
    assert read("Police spending each year").years == NAMES.years
    assert read("Revenue Office budget 2025").kind == "expense" and read("revenue 2025").kind == "revenue"
    assert read("How much for Полиция in 2025").departments == ["Полиция"]


def test_two_sides_are_compared_and_not_added() -> None:
    q = read("How much more was budgeted for Police in 2026 than in 2025?")
    assert (q.shape, q.years, q.departments) == ("compare", [2025, 2026], ["Police"])
    for question in ("Compare Police and Parks in 2025", "Did Police spend more than Parks in 2025?"):
        q = read(question)
        assert (q.shape, q.group, q.years, sorted(q.departments)) == ("rank", "department", [2025], ["Parks", "Police"])
    q = read("Which departments spent more than budgeted in 2024?")
    assert (q.shape, q.order) == ("variance", "largest")
    assert read("Which program spent less than planned in 2024?").order == "smallest"


def test_names_that_differ_only_in_case_or_signs_are_all_counted() -> None:
    names = Vocabulary([2025], ["Public Works", "Public works", "Parks & Rec", "Parks and Rec"], [], [])
    found = plan("Public works budget 2025", names), plan("Parks and Rec budget 2025", names)
    assert [f.query.departments for f in found if isinstance(f, Plan)] == [names.department[:2], names.department[2:]]


def test_names_of_different_kinds_narrow_each_other_and_the_answer_says_so() -> None:
    found = plan("Police and Parks Maintenance budget 2025", NAMES)
    assert isinstance(found, Plan) and "match all of: Police; Parks Maintenance." in " ".join(found.assumptions)


def test_a_trend_between_two_years_has_every_year() -> None:
    q = read("Police spending by year from 2023 to 2025")
    assert (q.shape, q.years) == ("trend", [2023, 2024, 2025])


@pytest.mark.parametrize("question,reason", [
    ("How much was spent on ferrets in 2024?", "ferrets"), ("Budget for Parks in 2019?", "2019"),
    ("Why did Parks grow?", "why"), ("How much was not spent on Parks?", "not"),
    ("What % was spent on Parks?", "percent"),
    ("How much for Больница in 2025", "больница"), ("Compare 2023, 2024 and 2025", "two years"),
    ("What changed in 2023?", "no year before"), ("top zero departments", "at least one"), ("???", "Type a question"),
    ("the", "cannot tell"), ("Budget vs actual for Police in 2025", "budgeted and actual"),
    ("What was spent from the Police budget in 2025?", "budgeted and actual"),
    ("Police spending compared to budget 2024", "budgeted and actual"), ("Police budget last year", "Name the year"),
    ("Which department spent the most per year?", "every year"),
    ("Which departments spent more than Police in 2025?", "two years, departments"),
])
def test_what_the_reader_does_not_understand_is_refused(question: str, reason: str) -> None:
    assert reason in refusal(question)


DRAFT = {
    "can_answer": True, "reason": "", "shape": "total", "kind": "expense", "measure": "budgeted", "group": "department",
    "years": [2025, 2025], "departments": ["Roads"], "programs": [], "categories": [], "order": None, "limit": 50,
    "assumptions": ["Read “streets” as Roads.", " "],
}


def test_the_ai_fills_in_the_same_structure() -> None:
    found = verify(Draft.model_validate(DRAFT), NAMES)
    assert isinstance(found, Plan) and found.query.years == [2025] and found.assumptions == ["Read “streets” as Roads."]
    assert '"Полиция"' in build_prompt("Money for streets?", NAMES)


@pytest.mark.parametrize("change,reason", [
    ({"departments": ["x' OR 1=1 --"]}, "no department named"), ({"years": [2030]}, "no data for 2030"),
    ({"years": []}, "not allowed"), ({"limit": 5000}, "not allowed"), ({"shape": "compare"}, "two different years"),
    ({"shape": "variance"}, "over or under"), ({"can_answer": False, "reason": "It asks why."}, "It asks why."),
])
def test_ai_queries_outside_the_budget_are_refused(change: dict[str, Any], reason: str) -> None:
    found = verify(Draft.model_validate(DRAFT | change), NAMES)
    assert isinstance(found, Refusal) and reason in found.reason


def test_values_never_enter_the_sql() -> None:
    evil = "x'; DROP TABLE users; --"
    for shape in ("total", "rank", "variance", "compare", "trend"):
        query = Query.model_validate({
            "shape": shape, "kind": "expense", "measure": "actual", "group": "program", "years": [2024, 2025],
            "departments": [evil], "programs": [evil], "categories": [evil], "order": "largest",
        })
        for sql, values in (answer(UUID(int=1), query), cited(UUID(int=1), query, [evil])):
            assert "DROP" not in sql and [evil] in values.values()
            assert "org_id = %(org)s AND budget_id = %(budget)s" in sql


def query(shape: str, **values: Any) -> Query:
    base = {"shape": shape, "kind": "expense", "measure": "actual", "group": "department", "years": [2024, 2025]}
    return Query.model_validate(base | values)


def test_sentences_use_only_the_table() -> None:
    compare = query("compare")
    table = Table(["department", "2024", "2025", "change"], [["Roads", 100, 350, 250], ["", 50, None, -50]], True)
    text = sentence(compare, table, "GBP")
    assert "£1.50 in 2024 and £3.50 in 2025, a change of £2 (actual). Roads is first" in text
    short = sentence(query("compare", limit=1), Table(table.columns, [["", 50, None, -50]], True), "USD")
    assert "(no department named) is first" in short and "no actual amount in 2025" in short
    empty = Table(["actual"], [[None]], False)
    parks = query("total", departments=["Parks"])
    assert "no actual amounts for Parks in 2024 and 2025" in sentence(parks, empty, "USD")
    nobody = sentence(query("variance", order="smallest"), Table([], [], True), "USD")
    assert nobody.startswith("No department was under budget")
    trend = Table(["fiscal_year", "actual"], [[2023, None], [2024, 100], [2025, -250]], True)
    assert "from $1 in 2024 to -$2.50 in 2025" in sentence(query("trend"), trend, "USD")


def test_a_year_without_figures_is_not_zero() -> None:
    totals = [YearTotal(2024, "expense", 5, 5, 1, 1), YearTotal(2025, "expense", 5, None, 1, 0)]
    assert "no actual expense amounts for 2025" in (not_comparable(query("compare"), totals) or "")
    assert not_comparable(query("compare", measure="budgeted"), totals) is None
    assert not_comparable(query("trend"), totals) is None


def test_the_cited_lines_must_add_up() -> None:
    totals = [LineTotal(2024, 2, 30, 20, 2, 1)]
    table = Table(["actual"], [[20]], False)
    right, wrong = check(query("total"), table, totals), check(query("total", measure="budgeted"), table, totals)
    assert right and right.ok and wrong and not wrong.ok
    assert "Lines without actual figures: 1 of 2" in warnings(query("total"), totals)[0]
    assert check(query("total"), table, []) is None and warnings(query("variance", order="largest"), totals) == []


def test_changes_and_money() -> None:
    new, ended = Change("a", None, 5), Change("b", -200, None)
    assert (new.status, new.percent, ended.status, ended.change, ended.percent) == ("new", None, "ended", 200, 100.0)
    assert (money(-5, "USD"), money(123456789, "EUR")) == ("-$0.05", "€1,234,567.89")


@pytest.mark.parametrize("work", [
    lambda: plan("spend " * 80 + "x", Vocabulary([2025], [f"Department {i}" for i in range(20_000)], [], [])),
    lambda: load_csv("department,2025 budget\n" + ("a " * 60_000 + ",1\n") * 5 + "x,1\n"),
    lambda: load_csv("department,2025 budget\n" + ("x," + "1" * 100_000 + "\n") * 20 + "x,1\n"),
    lambda: load_csv("department,2025 budget," + " " * 100_000 + "2025" * 5_000 + "\nx,1\n"),
])
def test_hostile_input_is_read_quickly(work: Callable[[], object]) -> None:
    started = time.process_time()
    work()
    assert time.process_time() - started < 1
