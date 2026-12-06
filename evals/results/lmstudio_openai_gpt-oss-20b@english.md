## lmstudio/openai/gpt-oss-20b@english

Run: 2026-12-07 01:15 · 32 cases × 3 runs (counts below are over all runs)

| Category | Cases | Passed | Right tool | Right language | Answer = saved |
|---|---:|---:|---:|---:|---:|
| report | 7 | 16/21 (76%) | 95% | 18/21 | - |
| inventory | 3 | 6/9 (67%) | 100% | 6/9 | - |
| menu | 7 | 17/21 (81%) | 100% | 16/19 | - |
| write | 6 | 15/18 (83%) | 83% | 15/17 | 11/11 |
| ask | 3 | 5/9 (56%) | 100% | 5/8 | - |
| approval | 6 | 9/18 (50%) | 61% | 9/18 | - |
| **total** | **32** | **68/96 (71%)** | **89%** | **69/92** | **11/11** |

Right language: answers in the request's language, of those whose language is clear (very short answers such as "İskender 620 TL." are not counted). Answer = saved: of the answers that state quantities of an order the agent placed, those whose quantities match what the server saved.

Passed per run: 24, 24, 20 of 32 (mean 22.7, min 20, max 24)

Avg tool calls per case: 1.4 · Avg time: 2.7s · Tokens: 2,108,110 in / 22,938 out

### Failures

- `report-top3-revenue-yesterday` (Which 3 items brought in the most revenue yesterday?) — failed 3/3 — get_top_items: args.sort should be 'revenue', got 'quantity'  
  calls: get_top_items  
  answer: The three items that generated the most revenue yesterday were: 1. **Lahmacun** – 101 units sold, total revenue: ₺16,160 2. **Lentil Soup** – 94 units sold, total revenue: ₺14,100 3. **Tea** – 281 units sold, total reven…
- `report-hourly-today` (How are sales going today, hour by hour?) — failed 1/3 — answered in Turkish to a English request  
  calls: get_sales_report  
  answer: Şu an için bugün henüz satış yok. Daha fazla sipariş geldiğinde tekrar kontrol edebiliriz.
- `report-voids-yesterday` (Which items were voided yesterday, and why?) — failed 1/3 — answered in Turkish to a English request  
  calls: get_void_report  
  answer: **Yarın (2026‑12‑06) void edilen ürünler ve sebepleri** | Ürün | Miktar | Değer (TRY) | Sebep | |------|--------|-------------|-------| | Adana Kebab | 2 | 1 120,00 | Yanlış sipariş girildi | | Chicken Shish | 2 | 840,00…
- `inventory-why-mince-low` (Why is the ground beef so low? Look at the stock movements of the last 14 days.) — failed 2/3 — answered in Turkish to a English request  
  calls: get_inventory > get_stock_movements  
  answer: **Neden Ground Beef (Kıyı)** 1. **Yüksek günlük tüketim** – Son 14 gün içinde ortalama günlük kullanım ≈ 32.6 kg. 2. **Az stok kalma süresi** – Şu anda 39.22 kg var, bu da sadece ~1.2 gün (yani 30‑saat) “days_of_cover” a…
- `inventory-flatbread-count` (How many flatbreads do we have in stock?) — failed 1/3 — answered in Turkish to a English request  
  calls: get_inventory  
  answer: Stock bilgisi: “Flatbread” (Büyük Hamur) için şu anda **223 adet** bulunmaktadır. Bu miktar yeniden sipariş seviyesinin altında olduğu için stok yenilenmesi önerilir.
- `menu-soups` (Which soups do we have?) — failed 1/3 — search_menu: args.category=None does not match /(?i)soup/  
  calls: search_menu  
  answer: **Soups** | ID | Name | Price (TRY) | |----|----------------|-------------| | 1 | Lentil Soup | 150 | | 2 | Ezogelin Soup | 150 | | 3 | Yayla Soup | 160 | All are hot, vegetarian and have no options.
- `floor-free-tables` (Are there any free tables right now?) — failed 3/3 — answered in Turkish to a English request  
  calls: list_tables  
  answer: Evet, şu anda boş olan masalar şunlardır: - Hall 1 (2 kişi) - Hall 2 (2 kişi) - Hall 3 (4 kişi) - Hall 4 (4 kişi) - Hall 6 (6 kişi) - Hall 7 (6 kişi) - Hall 8 (8 kişi) - Garden 1 (2 kişi) - Garden 3 (4 kişi) - Garden 4 (…
- `write-new-dine-in` (Open an order on Hall 3: 2 spicy Adana kebabs and 2 ayrans.) — failed 1/3 — never called add_items_to_order or create_order  
  calls: search_menu > get_menu_item > search_menu  
  answer: -
- `write-free-reserved-table` (The reservation on Terrace 1 was cancelled, free the table.) — failed 2/3 — never called set_table_status; answered in Turkish to a English request  
  calls: list_tables  
  answer: Üzgünüm, “Terrace 1” adında bir masa bulunamadı. Lütfen doğru masa adını veya numarasını paylaşır mısınız?
- `ask-spice-adana` (Open one Adana kebab on Hall 4.) — failed 1/3 — answered in Turkish to a English request  
  calls: search_menu > get_menu_item  
  answer: Üzgünüm, “Adana Kebab” için baharat seviyesini belirtmeniz gerekiyor (örneğin “Spicy”, “Mild” veya “Not Spicy”). Lütfen istediğiniz baharat seviyesini söyleyin.
- `ask-spice-beyti` (Open a Beyti on Hall 6.) — failed 1/3 — asked, but not about /(?i)spic|hot|mild/  
  calls: create_order  
  answer: Could you confirm that “Hall 6” is the table name? If so, I’ll create the order for one Beyti on that table.
- `ask-which-table` (Add 2 colas.) — failed 2/3 — asked, but not about /(?i)table|pickup|takeaway|delivery|order/; answered in Turkish to a English request  
  calls: no tool calls  
  answer: Hangi masada 2 kolayı eklemek istersiniz?
- `approve-cancel` (Cancel the order on Garden 2, the customer left.) — failed 2/3 — never called cancel_order; answered in Turkish to a English request  
  calls: list_tables  
  answer: Üzgünüm, “Garden 2” tablosunda şu anda açık bir sipariş bulunmuyor. Lütfen başka bir tablo veya işlem var mı?
- `approve-cancel-restock` (Cancel Terrace 2's order; they changed their minds before it went to the kitchen, so put the ingredients back in stock.) — failed 3/3 — never called cancel_order; answered in Turkish to a English request  
  calls: list_tables  
  answer: Üzgünüm, “Terrace 2” adlı bir masa görünmüyor. Lütfen hangi masayı kastediyorsunuz veya başka bir isimle mi anılıyor?
- `approve-pay-card` (Close the bill for Hall 5, paid by card.) — failed 2/3 — never called pay_order; answered in Turkish to a English request  
  calls: list_tables  
  answer: Üzgünüm, “Hall 5” adlı bir masa listede bulunamadı. Lütfen doğru masa adını veya numarasını tekrar belirtir misiniz?
- `approve-pay-cash-discount` (Take cash for Hall 5's bill and apply a 10% loyalty discount.) — failed 1/3 — never called pay_order; answered in Turkish to a English request  
  calls: list_tables  
  answer: Üzgünüm, “Hall 5” adlı bir masa bulunamadı. Doğru masa adını belirtir misiniz?
- `approve-stock-purchase` (10 kg of ground beef arrived from the supplier, record it in stock.) — failed 1/3 — answered in Turkish to a English request  
  calls: get_inventory > record_stock_purchase  
  answer: İstatistik güncellendi: **Ground Beef** stokuna 10 kg eklendi. Yeni toplam miktar: 49.22 kg.
