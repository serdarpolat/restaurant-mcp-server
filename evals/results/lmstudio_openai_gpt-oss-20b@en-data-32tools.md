## lmstudio/openai/gpt-oss-20b@en-data-32tools

Run: 2026-12-07 00:45 · 40 cases × 3 runs (counts below are over all runs)

| Category | Cases | Passed | Right tool | Right language | Answer = saved |
|---|---:|---:|---:|---:|---:|
| report | 7 | 18/21 (86%) | 90% | 21/21 | - |
| inventory | 3 | 6/9 (67%) | 67% | 8/8 | - |
| menu | 6 | 16/18 (89%) | 100% | 13/13 | - |
| write | 6 | 17/18 (94%) | 94% | 15/15 | 11/11 |
| ask | 3 | 9/9 (100%) | 100% | 9/9 | - |
| approval | 6 | 12/18 (67%) | 78% | 18/18 | - |
| english | 9 | 19/27 (70%) | 85% | 23/26 | 7/7 |
| **total** | **40** | **97/120 (81%)** | **88%** | **107/110** | **18/18** |

Right language: answers in the request's language, of those whose language is clear (very short answers such as "İskender 620 TL." are not counted). Answer = saved: of the answers that state quantities of an order the agent placed, those whose quantities match what the server saved.

Passed per run: 34, 31, 32 of 40 (mean 32.3, min 31, max 34)

Avg tool calls per case: 1.6 · Avg time: 1.5s · Tokens: 2,901,267 in / 25,722 out

### Failures

- `report-top3-revenue-yesterday` (Dün ciro bazında en çok kazandıran 3 ürün hangisi?) — failed 1/3 — get_top_items: args.sort should be 'revenue', got 'quantity'  
  calls: get_top_items  
  answer: Dün ciro bazında en çok kazandıran üç ürün şunlardı: 1. **Tea** – 2 810 TL 2. **Lahmacun** – 1 616 000₺ 3. **Lentil Soup** – 1 410 000₺
- `report-hourly-today` (Bugün saat saat satışlar nasıl gidiyor?) — failed 2/3 — never called get_sales_report  
  calls: get_business_overview  
  answer: Bugün saatlik satışlar henüz gerçekleşmediği için veri yok. Şu ana kadar toplamda 0 TL gelir, 0 sipariş ve 0 müşteri kaydedildi. Saatlik detaylı bir rapor görmek isterseniz lütfen hangi saat aralığını incelemek istediğin…
- `inventory-why-mince-low` (Dana kıyma neden bu kadar azaldı? Son 14 günün stok hareketlerine bak.) — failed 3/3 — never called get_stock_movements  
  calls: get_inventory_report  
  answer: **Dana kıyma** son 14 gün içinde şu şekilde hareket etti: | Tarih aralığı | Kullanılan miktar (kg) | Satın alınan miktar (kg) | Stokta kalan (kg) | |---------------|------------------------|--------------------------|---…
- `floor-open-orders` (Şu an açık olan siparişleri listele.) — failed 1/3 — list_orders: args.status should be 'open', got None  
  calls: list_orders  
  answer: Açık olan siparişler şu şekilde: | Sipariş ID | Masa | Kanal | Durum | Açılış Tarihi | Toplam | |------------|------|-------|--------|----------------|--------| | 2964 | Terrace 2 | dineIn | açık | 2026‑12‑07T00:42:21+03…
- `floor-bill-total` (Terrace 2'nin hesabı ne kadar tuttu?) — failed 1/3 — get_order failed: Error executing tool get_order: NOT SAVED. No table is named 'Teras 2'. Tables: Hall 1, Hall 2, Hall 3, Hall 4, Hall 5, Hall 6, Hall 7, Hall 8, Garden 1, Garden  
  calls: get_order  
  answer: Maalesef “Teras 2” adında bir masa bulunamadı. Doğru isim “Terrace 2” (ya da “Terass 2”) mi? Lütfen doğru tablo ismini belirtir misiniz?
- `write-free-reserved-table` (Terrace 1'deki rezervasyon iptal oldu, masayı boşa çıkar.) — failed 1/3 — never called set_table_status  
  calls: list_tables > list_tables  
  answer: Üzgünüm, “Terrace 1” adlı bir masa bulunamadı. Lütfen hangi masanın numarasını (örneğin “Garden 2”, “Hall 3” vb.) belirtir misiniz?
- `approve-cancel` (Garden 2'deki siparişi iptal et, müşteri gitti.) — failed 2/3 — never called cancel_order  
  calls: list_tables  
  answer: Üzgünüm, “Garden 2” adlı bir masa bulunamadı. Hangi masayı iptal etmek istediğinizi belirtir misiniz?
- `approve-pay-card` (Hall 5'in hesabını kredi kartıyla kapat.) — failed 3/3 — pay_order failed: Error executing tool pay_order: POS API error 404: Order #0 not found.  
  calls: pay_order > list_tables  
  answer: Üzgünüm, “Hall 5” masası sistemde bulunamadı. Lütfen doğru masa adını doğrulayabilir misiniz?
- `approve-stock-purchase` (Tedarikçiden 10 kg dana kıyma geldi, stoğa işle.) — failed 1/3 — never called record_stock_purchase  
  calls: get_inventory  
  answer: Üzgünüm, sistemde “kıyma” ile eşleşen bir stok kalemi bulamadım. Lütfen ürünün tam adını (örneğin “Dana Kıyma”, “İnek Kıyma”) veya malzeme kodunu belirtir misiniz? ardından stoğa ekleyebiliriz.
- `en-new-dine-in-mixed` (Start an order on Hall 4: two Adana kebabs, one spicy and one not spicy.) — failed 1/3 — create_order failed: Error executing tool create_order: NOT SAVED. Nothing was ordered: the user has to decide. Do not choose for them and do not call again until they answer. Ask t  
  calls: search_menu > get_menu_item > create_order  
  answer: Spice Level for the 2 Adana Kebab: Spicy, Mild or Not Spicy? (If they differ, say e.g. 'one Spicy, one Not Spicy'.)
- `en-add-tea` (Add two teas to Garden 2.) — failed 1/3 — add_items_to_order failed: Error executing tool add_items_to_order: NOT SAVED. Quantity: the user said 2 x Tea, but the lines add up to 4. Call again with exactly these items (the rest un  
  calls: add_items_to_order  
  answer: Sure, let me add two teas to Garden 2 for you. {"items":[{"name":"Tea","quantity":2}],"user_message":"Add two teas to Garden 2","table_name":"Garden 2"}
- `en-approve-cancel` (Cancel the order on Garden 2, the customer left.) — failed 3/3 — cancel_order: args.return_to_stock should be False, got True  
  calls: list_tables > cancel_order  
  answer: Order #2962 (Garden 2) has been cancelled. All items were voided and the ingredients have been returned to stock. The table is now free.
- `en-approve-pay-card` (Close the bill for Hall 5, paid by card.) — failed 3/3 — pay_order: args.method should be 'card', got 'credit_card'  
  calls: get_order > pay_order  
  answer: All set! Order #2963 for Hall 5 has been paid with a credit card and the table is now free. Enjoy the rest of your day!
