# Public budget explorer

Load a public budget, compare years and ask questions, with the source lines behind every number.

![An answer about a budget, with the lines of the file behind it](docs/images/main.png)

## What it does

For journalists, council staff and residents' groups who have a public budget as a CSV file and want to understand it.

- **Load a CSV** with one row for each year, or one column for each year. Rows that cannot be used are listed with the reason.
- **Overview** of budgeted and actual spending by year, and where the money goes.
- **Compare two years** by department, program or category, with what is new and what ended.
- **Ask a question** in English. The answer has the calculation, the assumptions and the lines of your file behind it.
- **Look through the lines**, by year, department or name.
- Everyone in your organization shares the budgets and questions.

![The overview of a budget](docs/images/overview.png)

## How it works

```
CSV ──► lines, with their row in the file ──► overview, comparison
                      │
question ──► query ───┴──► SQL ──► table ──► sentence
  fixed rules, or AI                 └──► the cited lines are added up again and compared
```

1. The columns are recognised by common names, such as department, agency, outturn or "2025 Budget". Totals are left out, so that nothing is counted twice.
2. Amounts are kept as whole cents. An amount that could be read in two ways, such as "1.200", is refused, not guessed.
3. A question becomes a query with a fixed structure: a sum, a ranking, over or under budget, two years, or a trend. Every name and year in it must exist in the budget.
4. The sentence of the answer is put together by code from the result.
5. The lines behind the answer are added up in a second query. If the sums differ, the page says not to rely on the answer.

A year without figures is shown as "no figure", never as zero. If some lines have no figure, a warning says how many.

## Where AI is used, and how it is checked

**By default, no AI is used.** Fixed rules read the question. If it has a word that they do not know, they refuse and name the word.

**If you tick the box**, Claude reads the question. It never sees amounts and never writes SQL or the answer. It fills in the same query structure, and code checks every name and year. The page then shows the query and asks you to check that it fits your question. The amounts are right for the query, but the AI can still misunderstand what you meant.

Without AI, everything else works, and the page says why the AI did not answer.

## How good it is

`uv run pytest tests/integration/test_public_budget_explorer.py -k labelled` asks 21 questions about the invented city budget that comes with the product, using the fixed rules. The expected amounts are worked out from the CSV without the product's code.

| Questions | Result |
|---|---|
| 15 that the budget can answer | 13 right, 2 refused because of words that are not in the budget ("cops", "fixing roads") |
| 6 that it cannot answer | all 6 refused |

No answer was wrong. The data is synthetic, and the questions were written for this project. Real questions vary far more, so expect more refusals, and now and then a question that is read in another way than you meant. The live AI model has not been tried.

## Try it with the API

`$KEY` is an API key from the account page, and `$API` is `http://127.0.0.1:8000/api/v1/public-budget-explorer`. Amounts are in hundredths of the currency.

```sh
curl "$API/budgets" -H "Authorization: Bearer $KEY" -F file=@council.csv -F currency=GBP
```
```json
{"id": "01a2a699-…", "name": "council.csv", "currency": "GBP", "status": "reading", "line_count": 0, …}
```

```sh
curl "$API/budgets/$BUDGET/questions" -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"question": "How much was spent on Winter Gritting in 2025?"}'
```
```json
{"status": "ready", "answered": true, "text": "Winter Gritting: £6,308,981 actual in 2025.",
 "assumptions": ["Used actual amounts."],
 "lines": [{"source_row": 14, "category": "Employees", "actual": 257495600, …}, {"source_row": 15, …}], "line_count": 2,
 "check": {"ok": true, "message": "The 2 cited lines add up to the amounts in the answer."}, "warnings": []}
```

```sh
curl "$API/budgets/$BUDGET/comparison?year_from=2025&year_to=2026&department=Highways&group=program" \
  -H "Authorization: Bearer $KEY"
```
```json
{"rows": [{"name": "Winter Gritting", "a": 615500000, "b": 682900000, "change": 67400000, "percent": 11.0}, …],
 "total": {"a": 3324300000, "b": 3314800000, "change": -9500000, "percent": -0.3}, "groups": 3, "warnings": [],
 "note": "Amounts are not adjusted for inflation."}
```

## Limits

- **Sizes.** A file has up to 5 MB and 100,000 lines. The plan limits the lines of all budgets together: 10,000, 100,000 or 400,000. A table with one column for each year makes one line for each year that has an amount.
- **Format.** CSV with commas, semicolons, tabs or bars, and English column names. No Excel or PDF. Text that is not UTF-8 is read as Windows-1252, so other old encodings give garbled names.
- **Amounts** use a point for decimals: 1,200.50. Rows with amounts like 1.200,50 are left out and listed. If one amount of a row cannot be read, the whole row is left out.
- **Years.** "2024-25" is stored as 2025, the year in which it ends.
- **Currency** only changes how amounts are shown. Nothing is converted, and a different sign in the file is not noticed.
- **Questions** without AI have to be in English and use names as they appear in the budget. There are no averages, shares or reasons. The AI sees up to 300 names of each kind.
- **Names are compared as written.** If a department was renamed between two years, it shows as one that ended and one that is new.
- Amounts are not adjusted for inflation or population.
- The check of an answer proves that the lines add up. It cannot tell whether the file itself is right.

## Data and privacy

- **Stored:** the lines of each budget, the reasons for rows that were left out, and the newest 200 questions of each budget with the email address of the person who asked. The uploaded file is removed once it is read.
- **Who sees it:** every member of the organization, and programs with its API keys.
- **Sent to Anthropic:** only if you tick the box: the question, the years, and the names of departments, programs and categories. No amounts. If your file has names of people in these columns, they are sent too.
- **Deletion:** deleting a budget removes its lines and questions. A question can also be deleted alone. Backups keep deleted data for up to 14 days.


## Run it on your computer

Needs [uv](https://docs.astral.sh/uv/) and Docker or Podman.

```sh
uv sync
deploy/dev.sh up                                                        # database, Redis, migrations
uv run uvicorn --factory entrypoints.api:create --port 8000 --reload    # http://127.0.0.1:8000
uv run platform-worker                                                  # in a second terminal
```

Sign up on the page. Without a mail server, the link to confirm your address is printed in the worker's log.
Everything except the AI features works without a key. To switch them on, set `ANTHROPIC_API_KEY` for the worker.

## Put it online

```sh
deploy/setup.sh                 # asks for domain, email and AI settings; creates passwords
deploy/deploy.sh --monitoring   # builds, backs up, migrates and starts everything with HTTPS
```

One server with 2 CPUs and 4 GB memory is enough to start. [docs/OPERATIONS.md](docs/OPERATIONS.md) covers the first
deployment, updates and undoing them, backups and restore, and what to do when something is wrong.

## What it comes with

| Part | What it does |
|---|---|
| Accounts | Sign-up, email confirmation, password reset, teams with roles, API keys, history |
| Separate customers | Every query names the customer, and Postgres row-level security enforces it again |
| AI spending limits | Per customer and for the whole service, reserved before each call |
| Background jobs | A queue in Postgres, saved together with the change that needs it |
| Monitoring | Grafana dashboard, Prometheus, and warnings by email: errors, speed, jobs, AI cost, database, disk, backups |
| Backups | Every day, checked when they are made, with a tested restore script |
| Build | GitHub checks lint, types and all tests against real Postgres and Redis, then publishes the image |

## Code

```
src/
  products/public_budget_explorer/
    domain/             rules and calculations, without any framework
    application/        use cases, and the interfaces they need
    infrastructure/     Postgres and other outside systems
    api/  web/          HTTP routes, pages
  foundation/           accounts, limits, jobs, AI access, in the same layers
  entrypoints/          API server, worker, operator's commands
migrations/  deploy/  tests/  docs/
```

- [API](docs/API.md): every route. A running service describes each field at `/docs`.
- [Architecture](docs/ARCHITECTURE.md): how the parts work together, and why.

```sh
uv run ruff check . && uv run mypy && uv run pytest -q -n 4    # needs deploy/dev.sh up
```

## Not included

- Payments. Plans exist and are enforced; an operator sets them with `platform-admin set-plan`.
- Terms of service and a privacy policy. You need both before you take customers. Customers' texts are sent to
  Anthropic for the AI features, so name it as a processor of their data.
- Two-factor sign-in, single sign-on, and running on more than one server without changes to `compose.yaml`.

This repository is generated from a larger one that shares the foundation between products.
