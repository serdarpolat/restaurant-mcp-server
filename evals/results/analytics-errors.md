# Error log: the analytics questions

22 new cases (`category: analytics` in `evals/cases.yaml`) ask what a restaurant asks of its
own data: "How much of last week's revenue came from delivery?", "Which waiter collected
the most tips last week?", "What is our stock worth right now?". They are checked by the
answer, not by the call: `facts` names a figure or a name in the eval world, and the final
answer must state it. Any tool that gets there is right.

Four runs on 2026-12-07 on branch `analytics-evals` (on top of `main` at `63b3762`),
mistralai/magistral-small-2509 in LM Studio, server instructions on, 3 runs per case.

| Run | Analytics (22 cases) | The other 32 cases | Total |
|---|---:|---:|---:|
| `@analytics`: the cases as first written, analytics only, context 20480 | 45/66 (68%) | not run | |
| `@analytics-fixed`: after fixes 1-4 | 50/66 (76%) | 92/96 | 142/162 (88%) |
| `@analytics-fixed2`: after fixes 5-7 | 59/66 (89%) | 92/96 | 151/162 (93%) |
| `@analytics-final`: after fix 8 and the rewording in C | **62/66 (94%)** | 92/96 | **154/162 (95%)** |

The other 32 cases were at 95/96 in the run before this branch (`@top-items`) and at
92/96 in each of the three runs here, with different cases failing each time. Part of that
is run-to-run noise and part is new: see B below.

Answers in the request's language: 162/162 in the three full runs. Tests after the fixes:
`uv run pytest` 301 passed, `ruff check` and `ruff format --check` clean.

Cases that did not pass 3 of 3 in every run:

| Case | `@analytics` | `-fixed` | `-fixed2` | `-final` |
|---|---:|---:|---:|---:|
| `analytics-orders-last-week` | 3/3 | 0/3 | 3/3 | 3/3 |
| `analytics-revenue-vs-week-before` | 2/3 | 3/3 | 1/3 | 3/3 |
| `analytics-delivery-revenue` | 2/3 | 1/3 | 1/3 | 2/3 |
| `analytics-top-dessert` | 0/3 | 2/3 | 3/3 | 3/3 |
| `analytics-customer-spend` | 2/3 | 0/3 | 3/3 | 3/3 |
| `analytics-adana-fan` | 2/3 | 3/3 | 3/3 | 3/3 |
| `analytics-top-tips` | 1/3 | 3/3 | 3/3 | 3/3 |
| `analytics-stock-value` | 0/3 | 3/3 | 3/3 | 3/3 |
| `analytics-best-weekday` | 2/3 | 1/3 | 2/3 | 3/3 |
| `analytics-discounts` | 0/3 | 1/3 | 3/3 | 3/3 |
| `analytics-flatbread-items` | 0/3 | 0/3 | 1/3 | 1/3 |
| `analytics-unanswerable-chef` | 1/3 | 3/3 | 3/3 | 2/3 |
| `report-z-today` | | 3/3 | 2/3 | 2/3 |
| `report-top5-yesterday` | | 3/3 | 2/3 | 2/3 |
| `report-channels-7d` | | 3/3 | 3/3 | 2/3 |
| `report-best-waiter-7d` | | 0/3 | 3/3 | 3/3 |
| `write-new-dine-in` | | 3/3 | 3/3 | 2/3 |
| `write-free-reserved-table` | | 2/3 | 2/3 | 3/3 |
| `ask-spice-adana` | | 3/3 | 2/3 | 3/3 |

The first run is not a clean baseline: LM Studio had reloaded the model with a 20480-token
context after its idle timeout, and 4 of the 66 runs failed on that alone (`request (20502
tokens) exceeds the available context size`). Check `lms ps` before a run.

## Fixed

Every one of these was a wrong answer delivered with a straight face: the call succeeded,
the model wrote a fluent sentence, and the figure in it was not the restaurant's.

### 1. One relative date alone meant one day

"Which dessert sold the most units in the last 30 days, and how many?" The model sent
`get_top_items(date_from="-29")` and nothing else. One date alone is that one day (the rule
that makes `date_from="yesterday"` work), so the report covered 8 November and the answer
was "56 Kunefe in the last 30 days". The real figure is 1,181. 0 of 3 runs right.

`date_from` of `-2` or further back with no `date_to` is now refused, and the refusal says
both readings: "`date_from='-29'` alone is one day only (2026-11-08). For the days from
then until today pass `date_to='today'` as well; for that single day pass
`date_to='-29'`." Two older cases had accepted such a call for "the last 7 days"; they
require `date_to` now.

### 2. Two customers with one name were one row

"Who are our top 3 customers by spend?" via `analyze(group_by=["customer"])` put Jennifer
Lee first. There are two Jennifer Lees; neither is in the top 3. `get_customer_insights`
counted them apart, so the two tools disagreed. `analyze` now groups by `customer_id`
whenever it groups by `customer` and returns both columns.

### 3. The leader had to be picked out of 16 rows

"Which waiter collected the most tips last week?" `get_labor_report` lists every member of
staff by role, with empty values for those who take no orders. The model named the last
waiter in the list, who had half of the leader's tips (1 of 3 right). The report now has
`best_waiters`: who leads revenue, orders, tips, average ticket, rating and voided lines.
3 of 3 since.

### 4. Figures that were there but hard to find

- "What is our stock worth right now?" (0 of 3): the model called `get_inventory`, which
  has quantities and no prices, and multiplied by guesses. Both docstrings now say where
  the figure is (`get_inventory_report`, `summary.stock_value`).
- "... and what was the most common reason?" for discounts (0 of 3): the overview said how
  much was discounted, not why; the model looked in the void report. The overview now has
  `discounts_by_reason`.
- "Which customer ordered the most Adana Kebab?": `get_customer_insights` lists top
  spenders and the model answered with the first of them. Its docstring now names `analyze`
  for this.
- "Which chef cooked the most dishes last week?" (1 of 3 said it is not recorded; the
  others named a waiter). The instructions now say that data which does not record what
  was asked is to be said so, and the labor report notes that dishes are recorded per
  station, not per cook.

### 5. Amounts copied with the digits regrouped

The model read the right row and wrote the wrong number: `37600.0` became "376 TRY",
`116969.25` became "1,169.69 TRY", `209832.0` became "2,098,320". Asked for the best
weekday it named Saturday (`1184580.5`) ahead of Sunday (`1492510.0`).

Every amount of 1,000 or more now leaves the MCP server as text, `"37,600.00"`. Counts and
ids stay numbers. `analytics-customer-spend` went from 0/3 to 3/3 (5 of 5 when replayed),
`analytics-best-weekday` from 1/3 to 3/3.

### 6. "Last week" was a different week in each tool

The analytics tools take `period="last_week"`; the four classic reports took dates only. My
first instruction for it ("last week -> period on the tools that take a period") made it
worse: the model sent `date_from="-6", date_to="today"` to `get_sales_report`, which is
Tuesday to Monday, and `analytics-orders-last-week` fell from 3/3 to 0/3.

`get_sales_report`, `get_top_items`, `get_staff_performance` and `get_void_report` now take
`period` too, and all tools ask one place what a name covers (`GET /analytics/period`).
3/3 since.

### 7. `report-best-waiter-7d` failed for using the better tool

The model answered "who was the best waiter" from `get_labor_report` and its new
`best_waiters`. The case had required `get_staff_performance`. Either is accepted.

### 8. A period and dates in the same call

`get_business_overview(period="last_week", date_from="-6", date_to="today")`: the dates
won, silently, and the answer was about another week (`analytics-revenue-vs-week-before`
1/3). Sending both is refused now, on every report tool: "Send one: period='last_week'
alone, or the dates alone."

### Also changed

- SQL text compares without case (`ingredient = 'flatbread'` finds `Flatbread`).
- `get_inventory_report(ingredient=...)` lists the menu items that use the ingredient.
- The eval: `others: after` lets an answer name the runners-up after the winner, within the
  winner's sentence ("Sunday, ahead of Saturday"); a first version failed a right answer
  that began with the date range and its weekday names.

## Still failing in `@analytics-final` (8 of 162 runs)

### A. Recipes by SQL: `analytics-flatbread-items`, 2 runs

"If we run out of flatbread, which menu items can we not sell?" The answer is one call
away (`get_inventory_report(ingredient="Flatbread")`, `used_in_menu_items`) and the model
does not look there. It writes SQL with column names it guessed (`recipes.menu_item_id`,
`ingredients.name`, once a table called `used_in_menu_items`), resends the same failing
statement up to four times, and then tells the user that recipes are not recorded. One run
called `describe_data("recipes")` and still joined on a column that is not there. The
weakest area by far, and the wrong conclusion ("the data does not record this") is worse
than no answer.

### B. Dates: 4 runs

- `report-z-today`: today's Z report answered with yesterday's (`day="-1"`). Seen in
  earlier runs too.
- `report-top5-yesterday`: `get_top_items(period="last_7_days")` for "yesterday", and the
  week's ranking presented as yesterday's. New with fix 6: before it the tool had no
  `period`. Seen in about 1 run in 10.
- `report-channels-7d`: sent `period` and dates together, was refused (fix 8), retried
  without `group_by="channel"` and answered with a table by day.
- `analytics-delivery-revenue`: `get_sales_report(date_from="-6", date_to="today",
  period="")` for "last week": the last 7 days, not the week.

### C. The others: 2 runs

- `analytics-unanswerable-chef`: answered "which chef cooked the most dishes" with the
  staff performance table, which is about waiters. `get_staff_performance` does not say
  that cooks are not in it.
- `write-new-dine-in`: the model wrote a long made-up kitchen note on the order line; the
  server refused it; the model then asked the user for the spice level they had given.

## Not fixed, not tested

- "The week before last" has no period name; the case passes because the overview compares
  with the period before.
- `describe_data` rejects the view names (`sales`, `sold_items`) that `query_data` accepts.
- The agent loop stops after 10 steps, which cut off one SQL attempt in the first run.
- No run without the server instructions, and no other model (tests are on magistral-small
  only for now).
- From the earlier log (`english-errors.md`): "best-selling" read as revenue about 1 run in
  10; the saved-quantity check reads a table's row number as a quantity.
