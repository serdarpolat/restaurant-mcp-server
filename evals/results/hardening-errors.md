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

The older cases did not improve beyond run-to-run noise (151 to 157). The 21 hard cases in
both rounds scored 51/63 twice: some got better, others worse. There was no full run after
the last fixes; `final` covers only the cases they were about.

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
