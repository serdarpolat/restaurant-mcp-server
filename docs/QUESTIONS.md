# What you can ask

The restaurant's back office in one chat: every question below is answered from the data by
one of the MCP tools. The list is long on purpose - it is the checklist the data model and
the tools were built against - and it ends with the questions that **cannot** be answered,
and why.

- [The data behind the answers](#the-data-behind-the-answers)
- [Which tool answers what](#which-tool-answers-what)
- [Sales and revenue](#sales-and-revenue) · [Menu and items](#menu-and-items) ·
  [Customers](#customers) · [Channels, sources, payments](#channels-sources-payments) ·
  [Time patterns](#time-patterns) · [Profit and costs](#profit-and-costs) ·
  [Staff and labor](#staff-and-labor) · [Kitchen and service speed](#kitchen-and-service-speed) ·
  [Delivery](#delivery) · [Tables, guests, reservations](#tables-guests-reservations) ·
  [Stock, purchasing, suppliers, waste](#stock-purchasing-suppliers-waste) ·
  [Quality and things that went wrong](#quality-and-things-that-went-wrong) ·
  [Right now](#right-now) · [Doing things](#doing-things)
- [The far end: mixed questions](#the-far-end-mixed-questions)
- [What cannot be answered](#what-cannot-be-answered)

## The data behind the answers

| Area | What is recorded |
|---|---|
| Orders | channel (dine-in, pickup, delivery), source (in store, phone, website, mobile app, Yemeksepeti, Getir, Trendyol), table, waiter, customer, covers, subtotal, discount and its reason, total, VAT, tip, delivery fee, marketplace commission, status, opened/closed times |
| Order lines | item, options, note, quantity, price and ingredient cost at the time of sale, void and its reason, when it was ordered / ready / served |
| Payments | method (cash, credit card, meal voucher, Apple Pay, Google Pay), amount, time; split payments; refunds with reason |
| Menu | category, price, recipe (ingredients and amounts), cost and margin, kitchen station, target preparation time, vegetarian, allergens, options |
| Customers | registered or guest, district, marketing opt-in, sign-up date; lifetime orders, spend, first and last order, favourite item and channel, segment |
| Delivery | zone, own courier or marketplace courier, delivered time, fee |
| Tables | area, capacity, status; reservations with time, name, party size, source, status (booked, seated, completed, cancelled, no-show) |
| Staff | role (waiter, cashier, manager, chef, courier), hourly wage, every shift with clock-in/out |
| Stock | current level, reorder level, unit cost, supplier and its lead time; a ledger of every sale, purchase (with the price paid), waste and return |
| Costs | expenses by category (rent, utilities, marketing, maintenance, supplies), wages from shifts, ingredient cost from recipes |
| Quality | guest ratings (1-5) with comments, refunds, voids, cancellations, discounts |
| Audit | every change made through the MCP server, with who made it |

`describe_data` returns the same thing as tables and columns.

## Which tool answers what

| Tool | Answers |
|---|---|
| `get_business_overview` | How are we doing: sales, profit and loss, operations, customers, change against the period before, breakdowns by channel / source / payment / daypart / weekday / day |
| `get_menu_performance` | Every item: units, revenue, cost, profit, margin, prep time, voids, class (star / plowhorse / puzzle / dog) - including items that sold nothing |
| `get_customer_insights` | The customer base, segments, top customers and what each usually orders; or one customer's habits |
| `get_item_pairs` | What is bought together |
| `get_labor_report` | Hours, wages, labor cost %, per waiter and courier, staffing against orders by weekday and hour |
| `get_inventory_report` | Usage, days of stock left, what to order, waste, purchases, suppliers |
| `get_service_quality` | Kitchen and delivery times, ratings and bad reviews, refunds, voids, discounts, no-shows |
| `analyze` | Any metric by any column, filtered: the general-purpose pivot table |
| `query_data` | Read-only SQL for everything else |
| `list_reservations`, `list_tables`, `list_orders`, `get_order`, `search_menu`, `get_menu_item`, `get_inventory`, `get_stock_movements` | Looking things up |
| `get_daily_summary`, `get_sales_report`, `get_top_items`, `get_staff_performance`, `get_void_report` | The classic reports for a day or date range |

All analytics tools take a `period`: `today`, `yesterday`, `this_week`, `last_week`,
`this_month`, `last_month`, `last_7_days`, `last_30_days`, `last_90_days`, `this_year`,
`all_time`, `last_N_days`, or exact `date_from` / `date_to`. With nothing given they cover
the last 30 days, and every answer states the days it covers.

In the lists below, **(A)** means `analyze`, **(SQL)** means `query_data`; everything else
names its tool.

## Sales and revenue

- What was our total revenue last month? Last week? Yesterday? This year? — `get_business_overview`
- How does this month compare with last month? — `get_business_overview` (`vs_previous_period`)
- How many orders did we take last week, and what was the average ticket? — `get_business_overview`
- What was our best day last month? Our worst? — `get_business_overview` (`best_day`, `worst_day`)
- Show me daily revenue for the last 30 days. — `get_business_overview` (`trend`)
- What is the median order value? The largest order ever? — (A) `median_ticket`, `max_ticket`
- How much did we give away in discounts, and why? — (A) `discounts` by `discount_reason`
- How many orders were discounted? — (A) `discounted_orders`
- How much VAT is in last month's sales? Revenue without VAT? — (A) `tax`, `revenue_ex_tax`
- How many items does an order contain on average? — (A) `items_per_order`
- How much revenue per guest at the tables? — (A) `revenue_per_guest`
- What does the end-of-day report say for yesterday? — `get_daily_summary`
- How many orders over 5,000 TRY did we have? — (A) filter `total: {min: 5000}`
- Revenue by week since we opened? By month? — (A) group by `week` / `month`, `all_time`

## Menu and items

- What was the best-selling item last week? — `get_menu_performance` (`sort_by=quantity`)
- What sold the least last week? Which items sold nothing? — `get_menu_performance` (`order=asc`, `not_sold`)
- Which item brings in the most revenue? The most profit? — `get_menu_performance` (`sort_by=revenue` / `profit`)
- Which items have the best and the worst margin? — `get_menu_performance` (`sort_by=margin_pct`)
- Which items should we promote, reprice or remove? — `get_menu_performance` (classes)
- How do the categories compare? What share of revenue are kebabs? — `get_menu_performance` (`by_category`)
- Top 5 desserts this month? — `get_menu_performance` (`category=Desserts`)
- How many Adana Kebabs did we sell last month? — (A) `quantity`, filter `item`
- How have Lahmacun sales moved week by week? — (A) `quantity` by `week`, filter `item`
- Is the Chicken Wrap really a rising star? — (A) `quantity` by `week`
- What does an Adana Kebab cost us to make? What is in it? — `get_menu_item` (recipe, cost) or (SQL) `recipes`
- Which options do people choose? How many order it spicy? — (A) `quantity` by `options`, filter `item`
- How many 1.5 portions did we sell? — (A) filter `options: "1.5 Portion"`
- Did the price of the Adana change, and when? — (A) `avg_price` by `month` / `week`
- How well do vegetarian items sell? — (A) `quantity`, `revenue` by `is_vegetarian`
- Which items contain nuts / gluten / dairy? — (A) dataset `menu`, filter `allergens`
- What is the average price and margin per category? — (A) dataset `menu`
- Which items are voided most? — `get_menu_performance` (`sort_by=voided`) or `get_void_report`
- Which items sell at lunch but not at dinner? — (A) `quantity` by `item`, `daypart`
- Which items are ordered for delivery but rarely at the table? — (A) `quantity` by `item`, `channel`
- What do people order with Lahmacun? Which dessert goes with Adana? — `get_item_pairs` (`item`, `category`)
- Which pairs would make a good combo menu? — `get_item_pairs` (`sort_by=lift`)

## Customers

- Who are our best customers? — `get_customer_insights`
- Which customer usually orders which product? — `get_customer_insights` (`usual_item`, `signature_item`)
- What does Lisa Thomas usually order, when, and how? — `get_customer_insights` (`customer`)
- Who orders the most Adana Kebab? — (A) `quantity` by `customer`, filter `item`
- How many customers ordered last month? How many were new? — `get_customer_insights` (`summary`)
- How many come back? What is our repeat rate? — `get_customer_insights` (`repeat_rate_pct`)
- Who stopped coming? — `get_customer_insights` (`segment=at_risk` / `lapsed`) or (SQL) `customers`
- Which regulars have we not seen for three weeks? — (SQL) `customers.days_since_last_order`
- How much do registered customers spend compared with guests? — `get_customer_insights` (`summary`)
- Which districts do our customers come from? Which one spends most? — `get_customer_insights` (`by_district`)
- How many customers agreed to marketing messages? Which of them are at risk? — (SQL) `customers`
- What is a customer worth over their lifetime? — (A) dataset `customers`, `avg_spent` by `segment`
- Who orders only delivery? Who has never used the mobile app? — (SQL)
- Which customers order every week? — (SQL) count distinct `week` per customer
- Who are the biggest tippers? — (A) `tips` by `customer`
- Which customers gave us a rating of 1 or 2? — (A) filter `rating: {max: 2}` by `customer`
- Which customers were refunded? — (A) `refunds` by `customer`
- How did the customers who joined in September behave since? — (SQL) cohorts, [example](#the-far-end-mixed-questions)
- When did this customer last order, and what? — `get_customer_insights` (`recent_orders`)

## Channels, sources, payments

- How much of our revenue is dine-in, pickup and delivery? — `get_business_overview` (`by_channel`)
- Which source brings the most orders: phone, website, app or the marketplaces? — `get_business_overview` (`by_source`)
- How much commission do we pay Yemeksepeti, Getir and Trendyol? — (A) `commission`, `commission_pct` by `source`
- What is left of a marketplace order after commission and food cost? — (A) `profit`, `margin_pct` by `source`
- Is the average ticket higher at the table or on delivery? — (A) `avg_ticket` by `channel`
- How do people pay? How much was cash last week? — `get_business_overview` (`by_payment_method`)
- How many bills were split between two payment methods? — (A) filter `payment_method: split`
- Which payment method tips best? — (A) `tip_pct` by `payment_method`
- How much did we collect in delivery fees? How many deliveries were free? — (A) `delivery_fees`; filter `delivery_fee: {max: 0}`
- Are meal vouchers used more at lunch? — (A) dataset `payments`, `amount` by `method`, `daypart`

## Time patterns

- Which hours are busiest? Which weekday? — `get_sales_report` or (A) by `hour` / `weekday`
- Which hour of which weekday is our peak? — (A) `orders` by `weekday`, `hour`
- Lunch against dinner: revenue, ticket, covers? — `get_business_overview` (`by_daypart`)
- Are weekends really better than weekdays? — (A) by `weekday`
- Was the public holiday a spike? — (A) by `date`
- What sells in the morning? Late at night? — (A) `quantity` by `item`, filter `daypart`
- Are cold drinks fading as it gets colder? — (A) `quantity` by `month`, filter `item`
- How long does a table stay? — (A) `avg_duration_minutes`, filter `channel: dineIn`, by `daypart`

## Profit and costs

- Did we make money last month? — `get_business_overview` (`profit_and_loss`)
- What is our food cost percentage? Labor cost percentage? Prime cost? — `get_business_overview`
- What are our expenses by category? — `get_business_overview` (`expenses_by_category`)
- How did the operating margin change against the month before? — `get_business_overview`
- How much did waste cost us? — `get_inventory_report` or (A) `stock_movements`, filter `reason: waste`
- Which channel is most profitable after commission? — (A) `profit`, `margin_pct` by `channel` / `source`
- Which category earns the most per unit sold? — `get_menu_performance` (`by_category`)
- What would a 20% rise in beef prices do to our margins? — (SQL) `menu` join `recipes`, [example](#the-far-end-mixed-questions)
- How much did we spend on marketing, and did orders follow? — (A) `expenses` + `orders` by `month`
- How much do we lose to voids, refunds and discounts together? — `get_business_overview` + `get_service_quality`

## Staff and labor

- Who sold the most last month? — `get_labor_report` or `get_staff_performance`
- Which waiter has the highest average ticket? The most tips? The best ratings? — `get_labor_report`
- Who voids the most lines? — `get_labor_report` (`voided_lines`)
- How many hours did everyone work last week, and what did it cost? — `get_labor_report`
- What share of revenue goes to wages? — `get_labor_report` (`labor_cost_pct`)
- How much revenue do we make per labor hour? — `get_labor_report`
- Which weekday is most expensive to staff for what it brings in? — `get_labor_report` (`by_weekday`)
- Are we overstaffed in the afternoon? Thin at the dinner peak? — `get_labor_report` (`by_hour`)
- Who was on shift last Saturday? Who is on shift now? — (SQL) `shifts`
- Who worked the most overtime? The longest single shift? — (SQL) `shifts.hours`
- What does the kitchen cost us against the floor? — `get_labor_report` (`by_role`)

## Kitchen and service speed

- How long does the kitchen take on average? — `get_service_quality` (`kitchen`)
- Which station is slowest? Which item? — `get_service_quality`
- Does the kitchen fall behind at peak hours? — `get_service_quality` (`kitchen.by_hour`)
- How long does food wait at the pass before it is served? — (A) `avg_wait_minutes` by `station` / `hour`
- Which items take longer than their target? — (SQL) `sold_items` join `menu.prep_minutes`
- Which orders took over 30 minutes yesterday? — (A) dataset `orders`, filter `kitchen_minutes: {min: 30}`
- Is the grill slower on weekends? — (A) `avg_prep_minutes` by `weekday`, filter `station: grill`

## Delivery

- How long does delivery take? How many are late? — `get_service_quality` (`delivery`)
- Which zone waits longest? — `get_service_quality` (`delivery.by_zone`)
- Which courier is slow? — `get_labor_report` or `get_service_quality` (`delivery.by_courier`)
- Are marketplace couriers faster than ours? — (A) `avg_delivery_minutes` by `source`
- Do late deliveries get worse ratings? — `get_service_quality` (`ratings.late_vs_on_time`)
- Does a late delivery cost us the customer? — (SQL), [example](#the-far-end-mixed-questions)
- Which zone orders the most, and what? — (A) `orders`, `revenue` by `delivery_zone`; `quantity` by `item`, filter `channel`
- What was the slowest delivery last week, and who took it? — (A) `max_delivery_minutes` by `courier`

## Tables, guests, reservations

- Which tables are free? Occupied? Reserved? — `list_tables`
- Which table earns the most? Per seat? — (A) `revenue` by `table_name`; (SQL) with `dining_tables.capacity`
- Hall, Garden or Terrace: which area does best? — (A) by `area`
- How many times does a table turn per day? — `get_business_overview` (`table_turns_per_day`)
- How much do we earn per seat and hour? — `get_business_overview` (`revenue_per_seat_hour`)
- How large are our parties? How many tables of one? — (A) `orders` by `guest_count`
- Do bigger tables spend more per head? — (A) `revenue_per_guest` by `guest_count`
- Who is coming tonight? Tomorrow? — `list_reservations`
- Is Garden 2 booked on Friday? — `list_reservations` (`table_name`)
- How many no-shows last month? On which weekday? — `get_service_quality` (`reservations`)
- Do people who book far ahead show up less? — (SQL) `reservations.lead_hours`
- Phone or online: where do bookings come from? — (A) dataset `reservations` by `source`
- How much did reserved tables spend compared with walk-ins? — (SQL) `reservations.order_id` join `orders`

## Stock, purchasing, suppliers, waste

- What is running low? — `get_inventory` (`low_stock_only`)
- What do we need to order today? — `get_inventory_report` (`to_order`)
- How many days of ground beef are left? — `get_inventory_report` (`ingredient`)
- Why is the ground beef almost gone? — `get_stock_movements`
- How much of each ingredient did we use last week? — `get_inventory_report`
- What did we throw away, and what was it worth? — `get_inventory_report`
- What is our stock worth right now? — `get_inventory_report` (`stock_value`)
- How much did we buy from each supplier? — `get_inventory_report` (`by_supplier`)
- Which supplier let us down? How many emergency purchases, at what extra cost? — `get_inventory_report`; (SQL) `stock_movements.note`
- Did the price of lamb go up? — (A) dataset `stock_movements`, `avg_unit_cost` by `month`, filter `reason: purchase`
- Which supplier takes longest to deliver? — (SQL) `suppliers`
- Which ingredients go into the most dishes? — (SQL) `recipes`
- If we run out of flatbread, which items can we not sell? — (SQL) `recipes`

## Quality and things that went wrong

- What is our average rating? How many 1-star reviews? — `get_service_quality` (`ratings`)
- What do the bad reviews say? — `get_service_quality` (`latest_low_ratings`)
- Is delivery rated worse than dine-in? — `get_service_quality` (`ratings.by_channel`)
- How much did we refund, and why? — `get_service_quality` (`problems`)
- Why were lines voided? — `get_service_quality` or `get_void_report`
- How many orders were cancelled? — `get_business_overview`
- Which discount reasons are used most? — `get_service_quality` (`discounts_by_reason`)
- Which waiter's tables rate us lowest? — `get_labor_report` (`avg_rating`)
- Are ratings dropping? — (A) dataset `reviews`, `avg_rating` by `week`
- Who changed what through the assistant? — `GET /audit-log` (API)

## Right now

- What time and date is it at the restaurant? — `get_current_time`
- What is Hall 4 having? What is its bill? — `get_order` (`table_name`)
- Has Hall 6's order been served? What is still in the kitchen? — `get_order` (`kitchen_status`, `all_served`)
- Which open orders are still waiting for food? — (SQL) `order_items` where `order_status = 'open'`
- Which orders are open right now? — `list_orders`
- How are we doing today so far? — `get_business_overview` (`period=today`)
- Who is on shift right now? — (SQL) `shifts` where `clock_out IS NULL`

## Doing things

These change data. The first four ask for the user's approval before anything is saved.

- Cancel the order on Hall 3. — `cancel_order`
- Remove one Ayran from Garden 2. — `void_order_item`
- Hall 4 pays by card, with a 10% discount for the birthday, and a 50 TRY tip. — `pay_order`
- We bought 20 kg of ground beef. — `record_stock_purchase`
- Two Adana Kebabs, spicy, and two Ayran for Hall 4. — `create_order` / `add_items_to_order`
- Mark Terrace 1 as reserved. — `set_table_status`
- Hall 6's food is ready. / Hall 6 has been served. — `update_order_progress`

## The far end: mixed questions

Questions that cross several tables. Each of these was run against the demo data.

**Customers who order Lahmacun on Fridays but never take a drink with it**

```sql
SELECT customer, COUNT(DISTINCT order_id) AS friday_lahmacun_orders
FROM sold_items
WHERE customer_type = 'registered' AND weekday = 'Friday' AND item = 'Lahmacun'
  AND order_id NOT IN (SELECT order_id FROM sold_items WHERE category = 'Beverages')
GROUP BY customer ORDER BY 2 DESC LIMIT 20
```

**Regulars who have not come for three weeks, and what they used to order**

```sql
SELECT customer, orders, total_spent, last_order, days_since_last_order, favourite_item
FROM customers
WHERE type = 'registered' AND orders >= 5 AND days_since_last_order >= 21
ORDER BY total_spent DESC
```

**Does a late delivery cost us the customer?**

```sql
WITH late AS (
  SELECT customer_id, MIN(date) AS late_day FROM sales
  WHERE is_late = 1 AND customer_type = 'registered' GROUP BY customer_id)
SELECT COUNT(*) AS customers_with_a_late_delivery,
       SUM(EXISTS (SELECT 1 FROM sales s WHERE s.customer_id = late.customer_id
                   AND s.channel = 'delivery' AND s.date > late.late_day)) AS ordered_delivery_again
FROM late
```

**Monthly cohorts: how many of each month's new customers are still ordering**

```sql
WITH firsts AS (
  SELECT customer_id, MIN(month) AS cohort FROM sales
  WHERE customer_type = 'registered' GROUP BY customer_id)
SELECT f.cohort, s.month, COUNT(DISTINCT s.customer_id) AS active_customers
FROM firsts f JOIN sales s ON s.customer_id = f.customer_id
GROUP BY 1, 2 ORDER BY 1, 2
```

**If ground beef gets 20% more expensive, which dishes lose the most margin?**

```sql
SELECT m.item, m.price, m.cost, ROUND(m.cost + 0.2 * r.cost, 2) AS new_cost,
       m.margin_pct, ROUND((m.price - m.cost - 0.2 * r.cost) / m.price * 100, 1) AS new_margin_pct
FROM menu m JOIN recipes r ON r.item = m.item
WHERE r.ingredient = 'Ground Beef' ORDER BY new_margin_pct
```

**Do people who book far ahead show up less often?**

```sql
SELECT CASE WHEN lead_hours < 6 THEN '1 same day' WHEN lead_hours < 30 THEN '2 a day ahead'
            ELSE '3 earlier' END AS booked,
       COUNT(*) AS reservations,
       ROUND(100.0 * SUM(status = 'no_show') / COUNT(*), 1) AS no_show_pct
FROM reservations WHERE status <> 'booked' GROUP BY 1 ORDER BY 1
```

**Which table earns the most per seat?**

```sql
SELECT o.table_name, t.capacity, COUNT(*) AS orders,
       ROUND(SUM(o.total) / t.capacity) AS revenue_per_seat
FROM sales o JOIN dining_tables t ON t.table_name = o.table_name
GROUP BY o.table_name ORDER BY revenue_per_seat DESC
```

**Which hour loses the most money to voided lines?**

```sql
SELECT hour, COUNT(*) AS voided_lines, ROUND(SUM(line_total)) AS lost_value
FROM order_items WHERE status = 'void' AND order_status <> 'cancelled'
GROUP BY hour ORDER BY lost_value DESC
```

The same kind of question without SQL, through `analyze`:

| Question | `analyze` call |
|---|---|
| Marketplaces against our own channels, after commission | `dataset=orders, metrics=[orders, revenue, commission, margin_pct, avg_rating], group_by=[source]` |
| Which hour of which weekday is the peak | `dataset=orders, metrics=[orders, revenue], group_by=[weekday, hour], sort_by=orders` |
| Who tips best, by payment method, at the tables | `dataset=orders, metrics=[tip_pct, tips], group_by=[payment_method], filters={channel: dineIn}` |
| Did the Adana price change | `dataset=order_items, metrics=[avg_price, quantity], group_by=[month], filters={item: Adana Kebab}, period=all_time` |
| Is the grill slower on weekends | `dataset=order_items, metrics=[avg_prep_minutes], group_by=[weekday], filters={station: grill}` |
| Which waiter gives the most discounts, and why | `dataset=orders, metrics=[discounts, discounted_orders], group_by=[staff, discount_reason], filters={discount: {min: 0.01}}` |
| Do bigger parties spend more per head | `dataset=orders, metrics=[revenue_per_guest, orders], group_by=[guest_count]` |
| Late deliveries by zone and courier | `dataset=orders, metrics=[orders, late_delivery_pct, avg_delivery_minutes], group_by=[delivery_zone, courier], filters={channel: delivery}` |

## What cannot be answered

The data is not there, so no tool can answer these; the assistant should say so instead of
guessing.

| Question | Why not |
|---|---|
| Which chef cooked this dish? Who is the fastest cook? | Lines know their kitchen station, not the person at it |
| What did seat 3 order? Who at the table paid what? | Orders are per table, not per seat; a split bill records the methods, not who paid |
| How old are our customers? Men or women? | No demographics are stored (only district and marketing opt-in) |
| Did the rain hurt sales? What did the competitor do? | No weather, events or market data |
| Which campaign brought these customers? | Marketing spend is an expense line; orders carry no campaign or coupon code |
| How much do card payments cost us in bank fees? | Payment processor fees are not recorded |
| Which batch of meat expires first? | Stock has quantities and costs, not batches or expiry dates |
| How much stock *should* we have used (theoretical against counted)? | There are no stock counts, so shrinkage cannot be measured |
| What will we sell next Saturday? | The tools report what happened; apart from days of stock left there is no forecast |
| Why did the guest not show up? Why was the table late? | Reservations store the status, not a reason |
| What was the menu price on a given day? | There is no price history table - but order lines keep the price they were sold at, so `avg_price` by day answers it for items that sold |
| What did the customer say on the phone? | No call or chat transcripts |
