# Error log: evals on the English data with all 32 tools

Run on 2026-12-07 against `main` at `a71c2ba`, LM Studio, context length 32768, server
instructions on, 40 cases x 3 runs per model. Full traces:
`lmstudio_openai_gpt-oss-20b@en-data-32tools.json` and
`lmstudio_mistralai_magistral-small-2509@en-data-32tools.json`.

Before the evals: `uv run pytest` 265 passed, `ruff check` and `ruff format --check` clean.

| Model | Passed | Earlier run (v6.7: Turkish data, 20 tools) | Passed if the eval bug in 1.1 is fixed |
|---|---:|---:|---:|
| openai/gpt-oss-20b | 97/120 (81%) | 98/120 (82%) | 99/120 |
| mistralai/magistral-small-2509 | 107/120 (89%) | 115/120 (96%) | 113/120 |

The last column is read off the traces (runs that ended with a correct, successful
`pay_order`), not measured by a new run.

## 1. Errors in the eval itself

### 1.1 `approve-pay-card` and `en-approve-pay-card` can never pass

`evals/cases.yaml` expects `method: card`. The payment methods are now `cash`,
`credit_card`, `meal_voucher`, `apple_pay`, `google_pay`, so a correct call fails with
`args.method should be 'card', got 'credit_card'`. Both models, 6 of 6 runs each. Fix:
expect `credit_card`. The translation of the eval file in `06cf2de` missed this; the
model-free tests do not cover the case.

### 1.2 `inventory-lavash-count` passes on a wrong answer

The case only requires a `get_inventory` call. In all 6 runs the search for "lavaş" found
nothing (see 2.1) and the answers were wrong: "no stock record", or "Lavas stoku tükendi".
5 of the 6 runs were scored as passed. The case should check what was found.

### 1.3 `inventory-why-mince-low` does not accept the new tool

gpt-oss-20b answered with `get_inventory_report(ingredient="Kıyma")` in 2 of 3 runs. That
tool answers the question; the case only accepts `get_stock_movements`. (The third run
died on the LM Studio error in section 5.)

## 2. Server gaps the models ran into

### 2.1 "Lavaş" does not find "Flatbread"

`pos_api.text.matches("Lavaş", "Flatbread")` is false; the ingredient was called "Lavaş"
before the translation and has no alias now. Every search by both models came back empty:
`lavaş`, `lavas`, `lavash`, `Lavaş`. Also false: `kıym` -> "Ground Beef" (the full word
`kıyma` works), which cost gpt-oss-20b one run of `approve-stock-purchase`.

### 2.2 A table's order needs an id the model has to look up

`pay_order`, `cancel_order` and `void_order_item` take only `order_id`. Two failure
patterns follow from that:

- **gpt-oss-20b calls `list_tables(status="free")` to find an occupied table**, does not
  see it and tells the user the table does not exist ("Garden 2 adlı bir masa
  bulunamadı"). 16 such calls, 9 failed runs: `approve-cancel` 2, `en-approve-cancel` 2,
  `approve-pay-card` 2, `en-approve-pay-card` 2, `write-free-reserved-table` 1. It did this
  in the earlier run too (8 calls).
- **magistral-small invents an order id for the first call**: `pay_order(order_id=123)`,
  `1029`, `1234`, `12345`, `0`, `cancel_order(order_id=1234567890)`. 14 such calls (8 in
  the earlier run), gpt-oss-20b 2. The server refused every one ("Order #123 (Garden 5) is
  paid", "Order #0 not found") and nothing wrong was saved; the model then looked the order
  up and finished, except `approve-void-line` once.

`get_order` already takes `table_name`. The same argument on these three tools would
remove both patterns.

### 2.3 "Teras 2" is not "Terrace 2"

gpt-oss-20b turned "Terrace 2" in a Turkish request into `table_name="Teras 2"` once; the
server answered with the list of tables and the model asked the user instead of retrying.
`same_table` knows no Turkish words for the areas (teras, bahçe, salon).

## 3. Wrong tool or wrong arguments

| Case | Model | Runs | What happened |
|---|---|---:|---|
| `report-hourly-today` | gpt-oss-20b | 2/3 | `get_business_overview` instead of `get_sales_report(group_by="hour")`; it has no hourly figures, and the model told the user hourly reports do not exist. A new tool taking a call from an old one. |
| `report-top3-revenue-yesterday` | gpt-oss-20b | 1/3 | `sort="quantity"` for "ciro bazında"; the answer also shows made-up amounts ("1 616 000₺"). |
| `en-top5-yesterday` | magistral-small | 2/3 | `sort="revenue"` for "best-selling". |
| `floor-open-orders` | gpt-oss-20b | 1/3 | `list_orders` without `status="open"`. |
| `en-approve-cancel` | gpt-oss-20b | 1/3 | `return_to_stock=true` although the user only said the customer left. **Saved**: the ingredients went back to stock. Nothing checks this flag against the user's words. |

Caught by the server, nothing saved, but the model did not recover:

- `en-add-tea`, gpt-oss-20b 1/3: sent the "2 x Tea" line twice; refused ("the user said
  2 x Tea, but the lines add up to 4"), and the model printed the corrected call as text
  instead of making it.
- `en-new-dine-in-mixed`, gpt-oss-20b 1/3: dropped "one spicy and one not spicy"; the
  server asked for the spice level and the model passed the question on.

## 4. Answer in the wrong language

- magistral-small answered Turkish requests in English 5 times (2 in the earlier run):
  `report-z-today`, `inventory-lavash-count`, `menu-price-iskender` twice,
  `approve-void-line`. All but the last are read tools, whose results are English data now.
- gpt-oss-20b answered English requests in Turkish 3 times (5 in the earlier run), each
  time after the `list_tables(status="free")` dead end.

## 5. LM Studio

One gpt-oss-20b run (`inventory-why-mince-low`) ended with HTTP 400 "The model produced
output that does not match the expected peg-native format". Same error twice in the
earlier run; it is the model's tool-call format, not the server.

## Not tested

- The analytics tools have no eval cases; the models used them 4 times in 240 runs.
- No run without the server instructions (`--no-instructions`).
- The MCP server connected to the Claude session that made this log was still the
  20-tool version, so the new tools were not tried from there.
