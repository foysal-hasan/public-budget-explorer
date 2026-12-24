"""Reads common questions without AI. A question with words it does not know is refused, not guessed."""

from __future__ import annotations

import re
from dataclasses import dataclass

import regex

from .budgets import GROUPS, Group, Kind, Measure, Vocabulary
from .queries import MAX_ROWS, Order, Query, Shape, problem

# Words that carry no filter, so leaving them unmatched is harmless.
FILLER = frozenset(
    """a an the of for in on to and or is are was were be been did do does how what which who much many money we our us
it its city council county town government public total overall all amount cost costs budget budgets budgeted plan
planned allocated allocation spend spent spending expense expenses expenditure actual actually revenue income raised
receive received collect collected year years fiscal fy between from compared compare comparison versus vs change
changed changes difference increase increased decrease decreased grow grew growth rise rose fall fell cut cuts most
least largest biggest highest smallest lowest top department departments program programs programme programmes category
categories service services over under overspent underspent went go gone exceed exceeded time trend each every by per
with show me list give tell get gets got have has had this that than more less there their any dollars last latest
current where rank ranking bottom amounts please can you""".split()
)
NUMBERS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten".split())}
_COUNT = r"(\d{1,2}|" + "|".join(NUMBERS) + ")"
_RANK = "(?:top|bottom|largest|biggest|highest|smallest|lowest)"
LIMIT = re.compile(rf"\b{_RANK} {_COUNT}\b|\b{_COUNT} {_RANK}\b")
YEAR = re.compile(r"\b(?:fy)?((?:19|20)\d\d)\b")
ACTUAL = "spend|spent|spending|actual|actually|collected|received|raised"
REVENUE = "revenue|income|raised|collect|collected|receive|received"
PLANNED = "budget|budgeted|planned|allocated"
OVER = "over budget|overspent|over spent|exceed|exceeded|more than (?:was |were )?(?:budget|budgeted|planned|allocated)"
UNDER = "under budget|underspent|under spent|less than (?:was |were )?(?:budget|budgeted|planned|allocated)"
MORE = "more|less"
VERSUS = "compared?|comparison|versus|vs|difference|between"
SIDES = f"{MORE}|{VERSUS}"
OTHER_YEAR = "(?:last|this|current) (?:fiscal )?year"  # The reader does not know what day it is for the budget.
LOW = "least|smallest|lowest|bottom"
CHANGE = (
    "change|changed|changes|difference|compared?|comparison|versus|vs|increased?|decreased?|grow|grew|growth|rise|rose"
    "|fall|fell|cuts?"
)
EACH = "(?:by|each|per|which|list|show|show me) (?:departments?|programs?|programmes?|categor(?:y|ies))"
RANKED = f"most|{LOW}|largest|biggest|highest|top|rank|ranking"
TOTAL = "how much|total|what|amount|budget|spend|spent|spending|revenue|income|expenses?|costs?"


@dataclass(frozen=True)
class Plan:
    query: Query
    assumptions: list[str]


@dataclass(frozen=True)
class Refusal:
    reason: str


def normalise(text: str) -> str:
    """Lower case, with letters of every language kept and signs that change the meaning written out."""
    text = text.lower().replace("&", " and ").replace("%", " percent ")
    return " ".join(regex.sub(r"[\W_]+", " ", text).split())


def _find_names(question: str, vocabulary: Vocabulary) -> tuple[dict[Group, list[str]], str]:
    """The names in a question, and the rest of it. Longest first: “Parks Maintenance” is not read as “Parks”."""
    found: dict[Group, list[str]] = {g: [] for g in GROUPS}
    rest = f" {question} "
    names: dict[tuple[str, Group], list[str]] = {}  # “Public works” and “Public Works” are one name to a reader.
    for group in GROUPS:
        for name in vocabulary.names(group):
            names.setdefault((normalise(name), group), []).append(name)
    for (key, group), same in sorted(names.items(), key=lambda n: -len(n[0][0])):
        if key and f" {key} " in rest:
            found[group] += same
            rest = rest.replace(f" {key} ", "  ")
    return found, " ".join(rest.split())


def plan(question: str, vocabulary: Vocabulary) -> Plan | Refusal:
    text = normalise(question)
    if not text:
        return Refusal("Type a question.")
    names, rest = _find_names(text, vocabulary)
    years = sorted({int(y) for y in YEAR.findall(rest)})
    words = " ".join(YEAR.sub(" ", rest).split())  # Intent is read outside names: “Revenue Office” is not revenue.
    limit, left = _limit(words)
    if limit == 0:
        return Refusal("Ask for at least one result.")
    if unknown := [w for w in dict.fromkeys(left.split()) if w not in FILLER]:
        return Refusal(
            f"The question reader does not know: {', '.join(unknown)[:300]}. Use names as they appear in the budget, "
            "or ask with AI."
        )
    return _Reader(words, names, years, limit, vocabulary).plan()


def _limit(words: str) -> tuple[int | None, str]:
    match = LIMIT.search(words)
    if match is None:
        return None, words
    count = match[1] or match[2]
    without = re.sub(rf"\b{count}\b", " ", match[0])
    return NUMBERS[count] if count in NUMBERS else int(count), words[: match.start()] + without + words[match.end() :]


class _Reader:
    def __init__(
        self, words: str, names: dict[Group, list[str]], years: list[int], limit: int | None, vocabulary: Vocabulary
    ):
        self._words, self._names, self._years = words, names, years
        self._limit, self._vocabulary = min(limit or MAX_ROWS, MAX_ROWS), vocabulary
        self._latest = vocabulary.years[-1]
        self._assumptions: list[str] = []
        self._kind: Kind = "revenue" if self._has(REVENUE) else "expense"
        planned = self._has(PLANNED)
        self._measure: Measure = "actual" if self._has(ACTUAL) and not planned else "budgeted"

    def _has(self, pattern: str) -> bool:
        return re.search(rf"\b(?:{pattern})\b", self._words) is not None

    def plan(self) -> Plan | Refusal:
        if self._kind == "expense" and not self._has("spend|spent|spending|expenses?|expenditure|costs?"):
            self._assumptions.append("Counted expense lines only, not revenue.")
        if self._has(OTHER_YEAR):
            return Refusal("Name the year, such as 2025. The question reader does not know which one you mean.")
        if len(named := [" or ".join(names) for names in self._names.values() if names]) > 1:
            self._assumptions.append(f"Counted only lines that match all of: {'; '.join(named)}.")
        over = self._has(OVER)
        if over or self._has(UNDER):
            self._assumptions.append("The difference is actual minus budgeted, from lines that have both.")
            return self._finish("variance", self._chosen_years(), "largest" if over else "smallest")
        both = "spend|spent|actual|actually" + ("|spending" if len(self._years) < 2 and self._has(VERSUS) else "")
        if self._has(PLANNED) and self._has(both):
            return Refusal(
                "This asks about budgeted and actual amounts together. Ask which ones went over or under budget, or "
                "ask about one of the two amounts."
            )
        self._assumptions.append(f"Used {self._measure} amounts.")
        ranges = self._has("between|from") and len(self._years) == 2
        if self._has("trend|over time|each year|every year|by year|per year"):
            if self._has(RANKED) or self._has(EACH):
                return Refusal("The question reader cannot list groups for every year. Ask about one year.")
            known = self._vocabulary.years
            inside = [y for y in known if self._years[0] <= y <= self._years[1]] if ranges else self._years
            return self._finish("trend", inside or known, None)
        if len(self._years) < 2 and self._has(SIDES):
            if group := next((g for g in GROUPS if len(self._names[g]) > 1), None):
                return self._finish("rank", self._chosen_years(), "largest", group)
            if self._has(f"(?:{MORE}) .*than"):
                return Refusal("Name the two years, departments, programs or categories to compare.")
        if ranges or self._has(f"{CHANGE}|{MORE}"):
            return self._compare()
        if self._has(RANKED) or self._has(EACH):
            return self._finish("rank", self._chosen_years(), "smallest" if self._has(LOW) else "largest")
        if any(self._names.values()) or self._has(TOTAL):
            return self._finish("total", self._chosen_years(), None)
        return Refusal(
            "The question reader cannot tell what to calculate. Try “How much was budgeted for … in …?”, or ask with "
            "AI."
        )

    def _chosen_years(self) -> list[int]:
        if self._years:
            return self._years
        self._assumptions.append(f"No year was given, so used {self._latest}.")
        return [self._latest]

    def _compare(self) -> Plan | Refusal:
        years = self._years
        if len(years) > 2:
            return Refusal("Name two years to compare.")
        if len(years) < 2:
            end = years[0] if years else self._latest
            earlier = [y for y in self._vocabulary.years if y < end]
            if not earlier:
                return Refusal(f"There is no year before {end} to compare with.")
            years = [earlier[-1], end]
            self._assumptions.append(f"Compared {years[0]} with {years[1]}.")
        order: Order | None = None
        if self._has("decreased?|fall|fell|cuts?"):
            order = "smallest"
        elif self._has("increased?|grow|grew|growth|rise|rose"):
            order = "largest"
        return self._finish("compare", years, order)

    def _group(self) -> Group:
        if self._has("programs?|programmes?"):
            return "program"
        if self._has("categor(?:y|ies)"):
            return "category"
        if self._has("departments?") or not any(self._names.values()):
            return "department"
        if not self._names["program"]:
            return "program"
        return "department" if self._names["category"] else "category"

    def _finish(
        self, shape: Shape, years: list[int], order: Order | None, group: Group | None = None
    ) -> Plan | Refusal:
        if any(len(names) > MAX_ROWS for names in self._names.values()):
            return Refusal("The question names too many things. Ask about fewer.")
        query = Query(
            shape=shape, kind=self._kind, measure=self._measure, group=group or self._group(), years=years,
            departments=self._names["department"], programs=self._names["program"],
            categories=self._names["category"], order=order, limit=self._limit,
        )
        wrong = problem(query, self._vocabulary)
        return Refusal(wrong) if wrong else Plan(query, self._assumptions)
