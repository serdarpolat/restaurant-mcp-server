## lmstudio/openai/gpt-oss-20b@english-fixed

Run: 2026-12-07 01:41 · 32 cases × 3 runs (counts below are over all runs)

| Category | Cases | Passed | Right tool | Right language | Answer = saved |
|---|---:|---:|---:|---:|---:|
| report | 7 | 17/21 (81%) | 95% | 20/21 | - |
| inventory | 3 | 9/9 (100%) | 100% | 9/9 | - |
| menu | 7 | 21/21 (100%) | 100% | 16/16 | - |
| write | 6 | 17/18 (94%) | 100% | 18/18 | 10/11 |
| ask | 3 | 9/9 (100%) | 100% | 9/9 | - |
| approval | 6 | 15/18 (83%) | 100% | 18/18 | - |
| **total** | **32** | **88/96 (92%)** | **99%** | **90/91** | **10/11** |

Right language: answers in the request's language, of those whose language is clear (very short answers such as "İskender 620 TL." are not counted). Answer = saved: of the answers that state quantities of an order the agent placed, those whose quantities match what the server saved.

Passed per run: 29, 30, 29 of 32 (mean 29.3, min 29, max 30)

Avg tool calls per case: 1.4 · Avg time: 1.5s · Tokens: 2,152,962 in / 20,266 out

### Failures

- `report-top3-revenue-yesterday` (Which 3 items brought in the most revenue yesterday?) — failed 3/3 — never called get_top_items  
  calls: get_menu_performance  
  answer: The top three items that generated the most revenue yesterday were: | Rank | Item | Category | Quantity sold | Revenue (TRY) | |------|-----------------|----------|---------------|--------------| | 1 | Adana Kebab | Keba…
- `report-voids-yesterday` (Which items were voided yesterday, and why?) — failed 1/3 — answered in Turkish to a English request  
  calls: get_void_report  
  answer: **Yarın (yesterday) void edilen ürünler ve sebepleri** | Ürün | Sebep | Adet | Değer (TRY) | |------|-------|------|-------------| | Adana Kebab | Yanlış sipariş girildi | 2 | 1 120,00 | | Chicken Shish | Yanlış sipariş …
- `write-new-dine-in` (Open an order on Hall 3: 2 spicy Adana kebabs and 2 ayrans.) — failed 1/3 — answer says 1 x Adana Kebab, but 2 was saved  
  calls: search_menu > get_menu_item > search_menu > get_menu_item > create_order  
  answer: ✅ Order opened for Hall 3. **Items added** | # | Menu item | Qty | Options | Unit price (TRY) | Line total | |---|-----------|-----|---------|------------------|------------| | 1 | Adana Kebab | 2 | Spicy | 560.00 | 1,12…
- `approve-pay-cash-discount` (Take cash for Hall 5's bill and apply a 10% loyalty discount.) — failed 3/3 — pay_order failed: Error executing tool pay_order: NOT SAVED. A discount needs discount_reason. Ask the user why, then call again. (Answer the user in English.)  
  calls: pay_order  
  answer: I’m missing a reason for the 10 % loyalty discount. Could you let me know what the discount is for?
