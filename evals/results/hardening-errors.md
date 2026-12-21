# Error log: SQL column names, and making the server fail on purpose

2026-12-16, branch `sql-columns-and-hardening`, mistralai/magistral-small-2509 in LM Studio,
32k context, 3 runs per case. The server was also called directly with bad input (wrong
names, dates, filters, SQL, replies). 31 new cases (`category: hard`) ask what it was
expected to get wrong. The code changed between the rounds.

| Run | The 54 older cases | Hard cases | Total |
|---|---:|---:|---:|
| `@analytics-final`, before this branch | 154/162 | | 154/162 (95%) |
| `@hardening-round2` | 157/162 | | 157/162 (97%) |
| `@hardening-round3` | 154/162 | 51/63 (21 cases) | 205/225 (91%) |
| `@hardening-round4` | 151/162 | 70/93 (31 cases) | 221/255 (87%) |
| `@hardening-final`, 7 cases only | 8/9 | 10/12 | 18/21 |
| `@full-after-hardening`, 2026-12-21 | 153/162 | 64/93 (31 cases) | 217/255 (85%) |

The older cases did not improve beyond run-to-run noise (151 to 157). The 21 hard cases in
both rounds scored 51/63 twice: some got better, others worse. `final` covers only the
cases the last fixes were about; the full run after them is `@full-after-hardening`, see
the end of this file.

The expected answers of three hard cases were widened after a correct answer had failed:
`hard-never-ordered` (a cancelled order may count or not), `hard-no-such-table` and
`hard-cancel-without-an-order`.

## Fixed: wrong writes

- "Remove the tea from Hall 5's bill" with no tea on it: the cola was voided.
- An 80% discount was refused, then the bill was closed at full price.
- The bill grew between preview and "yes": 1,220 TRY approved, 1,370 TRY charged.
- "are you sure?", "ok, later" and "yes but only the tea" counted as approval.
- "Cancel the order" was done by voiding its lines; "Open a Beyti on Hall 6" first
  reserved the table. A tip of 100,000 on a 1,220 bill and a blank reason were accepted.

## Fixed: wrong figures without an error

- `DATE('-29')` is NULL in SQLite: "0 refunds" (13). `date('now')` was UTC.
- Joins that multiply rows, sums over cancelled orders, filters no row can match.
- "Last week" answered with the last seven days.
- Items presented as orders (101 for 10), lines as money paid (21,035 for 20,794).
- "Orders without a beverage" counted orders with any other item (754 for 50).
- A made-up menu id: the Lentil Soup's recipe for the Adana Kebab's.

## Fixed: errors that led nowhere

- SQL with wrong names got one name per attempt. Every wrong name is now listed, with a
  statement that works when there is one. `analytics-flatbread-items` went from 1/3 to 3/3
  in rounds 3 and 4.
- A column used outside the subquery that has it: "no column X, ingredients calls it X".
- Answers of up to 359k characters overran the context; they are now cut at about 16k.

## Still open (round 4)

| Case | Passed | What happens |
|---|---:|---|
| `hard-orders-without-drinks` | 0/3 | SQL logic: category 'Beverage' for 'Beverages', joins to payments |
| `hard-worst-day` | 0/3 | picks the wrong minimum from 30 rows |
| `hard-vegetarian-share` | 1/3 | does not find `is_vegetarian` in `menu` |
| `hard-dine-in-share` | 1/3 | works out 69.55% itself instead of reading 69.5% |
| `hard-cancel-rate` | 1/3 | reports voided lines as cancelled orders |
| `hard-no-shows` | 1/3 | `list_reservations` without dates reads today only |
| `report-top3-revenue-yesterday` | 1/3 | sends `last_7_days` for "yesterday" |
| `write-new-dine-in` | 1/3 | misspells Ayran, invents kitchen notes; one order was saved with one spicy and one not spicy for "2 spicy" |

Sometimes the model ends with an empty answer, or makes up a figure (30 pizzas).

## The full run after the last fixes (`@full-after-hardening`, 2026-12-21)

All 85 cases, 3 runs each, on `main` after this branch was merged: 217/255 (85%), against
221/255 in round 4. Passed per run: 73, 68, 76. The last fixes did not move the total
beyond run-to-run noise. The right tool was chosen in every run; what fails is the figure.

The run was on a Monday, when "last week" and the last seven days differ by one day only
(round 4 was on a Wednesday), so the date cases are not fully comparable.

| Case | Round 4 | Now | What happens now |
|---|---:|---:|---|
| `hard-worst-day` | 0/3 | 3/3 | |
| `report-top3-revenue-yesterday` | 1/3 | 3/3 | |
| `hard-top-supplier` | 0/3 | 2/3 | one run found no purchases and said so |
| `hard-vegetarian-share` | 1/3 | 2/3 | counts one vegetarian item instead of all |
| `hard-dine-in-share` | 1/3 | 2/3 | 70.9% for 71% |
| `hard-no-shows` | 1/3 | 2/3 | `list_reservations` without dates |
| `write-new-dine-in` | 1/3 | 2/3 | "Ayrık" for Ayran |
| `hard-orders-without-drinks` | 0/3 | 1/3 | the last seven days; "of 672 orders, 5847" |
| `hard-cancel-rate` | 1/3 | 0/3 | `get_void_report`: voided lines as cancelled orders |
| `hard-yesterday-vs-week-ago` | 3/3 | 0/3 | takes 14 December for a week before the 20th |
| `hard-big-orders` | 3/3 | 1/3 | the last seven days for "last week" |
| `hard-baklava-income` | 2/3 | 1/3 | the last seven days for "last week" |
| `hard-one-order-customers` | 1/3 | 1/3 | 933 for 57 |
| `hard-not-on-the-menu` | 3/3 | 1/3 | asks which dish was meant instead of saying no pizza is sold |
| `analytics-delivery-revenue` | 0/3 | 1/3 | the last seven days for "last week" |
| `analytics-best-weekday` | 3/3 | 1/3 | names Saturday or Friday; Sunday is right |

"Last week" answered with the last seven days is the largest group: four cases, and the
model sometimes says so itself and still gives the wrong figure.

Wrong without an error: "0 refunds" from `get_sales_report` (26,587.61 TRY were refunded),
a stock value of 189,007.3 for 189,000.73, and two empty answers.
