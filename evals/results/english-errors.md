# Error log: English data, English requests, all 32 tools

Two runs on 2026-12-07 on branch `english-evals` (on top of `main` at `a71c2ba`), LM Studio,
context length 32768, server instructions on, 32 cases x 3 runs per model.

| Model | Before the fixes (`@english`) | After (`@english-fixed`) |
|---|---:|---:|
| openai/gpt-oss-20b | 68/96 (71%) | 88/96 (92%) |
| mistralai/magistral-small-2509 | 92/96 (96%) | 92/96 (96%) |

| What went wrong, counted over all 96 runs | gpt-oss before | after | magistral before | after |
|---|---:|---:|---:|---:|
| English request answered in Turkish | 23 | 1 | 0 | 0 |
| Looked for an occupied table among the free ones, then "table not found" | 10 | 0 | 0 | 0 |
| Invented order id (refused by the server) | 1 | 0 | 5 | 0 |
| Approval cases passed (of 18) | 9 | 15 | 18 | 18 |

A third run, magistral-small only (`@top-items`), after the top-items fix below (4) and
the discount hint: **95/96 (99%)**. The one failure: "Give me today's Z report" answered
with yesterday's (`get_daily_summary(day="-1")`), 1 run of 3.

Tests after the fixes: `uv run pytest` 273 passed, `ruff check` and `ruff format --check`
clean. Not comparable with the earlier runs (`@v6.7`, `@en-data-32tools`): those had 40
cases, 31 of them Turkish.

## Fixed

### 1. gpt-oss-20b answered English requests in Turkish

The cause was the rule "Answer in the language of the user's LATEST message" in the server
instructions, not Turkish text in the prompt. Measured on 4 cases, 5 runs each:

| System prompt | Answered in Turkish | Passed |
|---|---:|---:|
| as it was | 10/19 | 10/20 |
| without the examples "English -> English, Türkçe -> Türkçe, Deutsch -> Deutsch" | 11/19 | 8/20 |
| no Turkish letters anywhere in the instructions or tool definitions | 9/18 | 11/20 |
| without the rule | 0/20 | 19/20 |
| **as it is now** (rule removed from the instructions and from the eval's own prompt) | **1/20** | **17/20** |

The model's reasoning before such an answer was one line: "Need to answer in Turkish."
Told to pick the answer language, it picked Turkish for a kebab restaurant that bills in
TRY; told nothing, it answers in the language it was asked in.

### 2. A table's order needed an id the model had to look up

`pay_order`, `cancel_order` and `void_order_item` took only `order_id`. gpt-oss-20b called
`list_tables(status="free")` to find it, did not see the occupied table and told the user
the table did not exist; magistral-small invented an id for the first call (`123`,
`1234567890`). Now the three tools take `table_name` and find the table's open order; a
table name wins over an order id sent with it. `set_table_status` needs no `table_id`
either. In the run after the change every one of these calls used `table_name` (47 of 48).

### 3. Smaller ones

- `add_items_to_order(table_name="takeaway")` answered "pass order_id", which sent
  magistral-small in a circle; it now names `create_order(channel='pickup')`.
- `list_tables` says that a table missing from a filtered list still exists.
- A discount without `discount_reason`: once gpt-oss-20b stopped looking the order up
  first, it sent "10% loyalty discount" without the reason, 3 of 3 runs. The parameter and
  the refusal now say the reason is in the user's own words ('loyalty'). Measured after
  that: 5 of 5. **The `@english-fixed` numbers above are from before this last change**, so
  `approve-pay-cash-discount` still shows 0/3 there for gpt-oss-20b.
- Eval: card payments expect `credit_card`; the flatbread case checks the answer for a
  stock level; ground beef, hourly sales and (after the second run) top revenue accept the
  dashboard or pivot tool that answers them.

### 4. Top-items questions got wrong answers

Six of the twelve failures left after fixes 1-3:

| Case | Model | Runs | Call | Answer |
|---|---|---:|---|---|
| `report-top3-revenue-yesterday` | gpt-oss-20b | 2 | `get_top_items` without `sort="revenue"` | wrong: Lahmacun, Lentil Soup, Tea (the top 3 by quantity, reordered) |
| `report-top3-revenue-yesterday` | magistral-small | 1 | without `sort` and `limit` | wrong: Kunefe third instead of Iskender Kebab |
| `report-top5-yesterday` | magistral-small | 2 | `sort="revenue"` for "best-selling" | the top 5 by revenue, presented as best-selling |
| `report-top5-yesterday` | magistral-small | 1 | without `limit` | right (the first five of ten rows): the eval wanted `limit=5` |

Why, from magistral-small replayed six times per question (the server's rows were right
every time):

1. The model left `sort` out for "brought in the most revenue" in 3 of 6 runs. The
   parameter had no description and defaults to `quantity`. The Turkish wording of the same
   question ("ciro bazında") got `sort="revenue"` in 6 of 6 earlier runs.
2. The server then answered another question, the best sellers, and the result did not say
   so: rows with a quantity and a revenue each, nothing about what ranks them.
3. The model presented those rows as the answer, or re-sorted them by revenue itself:
   Adana, Beyti, Lahmacun, because Iskender Kebab (third by revenue, 30 units) is not among
   the ten best sellers.

For "top 5 best-selling" the mirror image: `sort="revenue"` in 2 of 6 runs. And once the
right five rows, listed with the fifth one first, which the eval passed: it looked at the
call only.

Changed: `sort` says which words mean which sort; the result says `ranked_by` ("revenue,
highest first. ... A question about units sold needs sort='quantity'.") and numbers the
rows (`rank`). The eval checks the answer (`answer_top`: the right items, no others, in
order) and no longer requires `limit`.

| magistral-small, replayed | Before | After |
|---|---:|---:|
| "Which 3 items brought in the most revenue yesterday?" right | 3/6 | 17/17 |
| "What were yesterday's top 5 best-selling items?" right | 3/6 | 19/21 |

The two that are left: `sort="revenue"` for "best-selling", and the revenue ranking
presented as the best sellers although the result says what it is ranked by.

## Still failing after the fixes

### A. "Best-selling" read as revenue, about 1 run in 10

See 4. Not fixed: the result says it is ranked by revenue and the model does not act on it.
The server cannot check it without the user's words; `user_message` is optional on reports
and magistral-small sent it in 2 of the 18 replayed calls.

### B. One Turkish answer left

gpt-oss-20b, `report-voids-yesterday`, 1 of 91 answers.

### C. Counted as failures, but the model was right (the eval is too strict)

- `report-top3-revenue-yesterday`, gpt-oss-20b, 1 run: `get_menu_performance(period=
  "yesterday", sort_by="revenue", limit=3)` gave the right three items. Accepted from now on.
- `write-new-dine-in`, gpt-oss-20b, 1 run: the answer was a table whose first column
  numbers the rows ("| 1 | Adana Kebab | 2 |"); the check read "1 x Adana Kebab" against
  the 2 that were saved.
- `approve-pay-cash-discount`, gpt-oss-20b, 3 runs: see 3 above, fixed after the run.

## Not tested

- The analytics tools have no eval cases; the models used them once in the 192 runs after the fixes.
- No full run without the server instructions. gpt-oss-20b was not run after the discount
  change or the top-items fix (model tests are on magistral-small only from here on).
- Requests in other languages (see `en-data-32tools-errors.md` for the Turkish run).
