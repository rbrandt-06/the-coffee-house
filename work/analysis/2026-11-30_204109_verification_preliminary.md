# Independent Verification of Inventory Calculations

Generated 2026-11-30 20:41:10. Clean dir: `<project>\data\cleaned`. Output dir: `<project>\output`.
Recomputed with the Python standard library only, without the pipeline's model code.

### ING01 Espresso Beans (g)

- As-of date: 2026-11-16 (snapshot 2026-11-16; approved batches: none)
- Recipe use per item: {'M01': 18.0, 'M02': 18.0, 'M03': 18.0, 'M04': 18.0, 'M05': 18.0, 'M06': 18.0, 'M07': 18.0, 'M08': 18.0}
- Snapshot lots: 27,950.0 g. FEFO replay of approved sales served 0.0, unmet 0.0, expired 0.0. Usable on hand = 27,950.0 g.
- Average daily demand = sum of usage 2026-10-19..2026-11-15 / 28 = 84,636.0 / 28 = **3,022.71 g/day**
- Weekday index (Mon..Sun) = [0.822, 0.808, 0.891, 0.971, 1.013, 1.293, 1.202]; 7-day forecast = **21,159.0 g**
- Days of inventory = 27,950.0 / 3,022.71 = **9.25 days**
- Reorder point = 3,022.71 x 5 days + safety stock 6,210 = **21,323.6 g**
- Projected waste: next 7 days 0.0 g; coverage period (12 days) 0.0 g. Effective usable = 27,950.0 - 0.0 = **27,950.0 g**
- Status: 27,950.0 vs ROP 21,323.6 and ROP + 7-day forecast 42,482.6 -> **Monitor**
- Net requirement = unmet after arrival 6,825.5 + safety stock 6,210 - stock left at end 0.0 = 13,035.5 g
- Order: 0 g (MOQ 5,000, pack 1,000, shelf-life cap 181,363); cost = 0 x $0.025 = **$0.00**

| Figure | Independent | Pipeline output | Match |
|---|---|---|---|
| snapshot_quantity | 27,950.0000 | 27950.0 | yes |
| actual_consumed_since_snapshot | 0.0000 | 0 | yes |
| actual_unmet_since_snapshot | 0.0000 | 0 | yes |
| actual_expired_since_snapshot | 0.0000 | 0.0 | yes |
| usable_on_hand | 27,950.0000 | 27950.0 | yes |
| avg_daily_demand_28d | 3,022.7143 | 3022.7143 | yes |
| forecast_demand_7d | 21,159.0000 | 21159.0 | yes |
| days_of_inventory | 9.2467 | 9.2467 | yes |
| reorder_point | 21,323.5714 | 21323.5714 | yes |
| projected_waste_7d | 0.0000 | 0.0 | yes |
| projected_unmet_7d | 0.0000 | 0.0 | yes |
| projected_waste_coverage | 0.0000 | 0.0 | yes |
| effective_usable | 27,950.0000 | 27950.0 | yes |
| net_requirement | 13,035.4613 | 13035.4613 | yes |
| recommended_order_qty | 0.0000 | 0.0 | yes |
| order_cost | 0.0000 | 0.0 | yes |
| status | Monitor | Monitor | yes |

### ING16 Blueberries (g)

- As-of date: 2026-11-16 (snapshot 2026-11-16; approved batches: none)
- Recipe use per item: {'M14': 30.0}
- Snapshot lots: 4,810.0 g. FEFO replay of approved sales served 0.0, unmet 0.0, expired 0.0. Usable on hand = 4,810.0 g.
- Average daily demand = sum of usage 2026-10-19..2026-11-15 / 28 = 14,340.0 / 28 = **512.14 g/day**
- Weekday index (Mon..Sun) = [0.786, 0.825, 0.816, 0.964, 0.964, 1.268, 1.377]; 7-day forecast = **3,585.0 g**
- Days of inventory = 4,810.0 / 512.14 = **9.39 days**
- Reorder point = 512.14 x 2 days + safety stock 1,070 = **2,094.3 g**
- Projected waste: next 7 days 1,225.0 g; coverage period (9 days) 1,225.0 g. Effective usable = 4,810.0 - 1,225.0 = **3,585.0 g**
- Status: 3,585.0 vs ROP 2,094.3 and ROP + 7-day forecast 5,679.3 -> **Monitor**
- Net requirement = unmet after arrival 824.9 + safety stock 1,070 - stock left at end 0.0 = 1,894.9 g
- Order: 0 g (MOQ 1,000, pack 500, shelf-life cap 3,585); cost = 0 x $0.02 = **$0.00**

| Figure | Independent | Pipeline output | Match |
|---|---|---|---|
| snapshot_quantity | 4,810.0000 | 4810.0 | yes |
| actual_consumed_since_snapshot | 0.0000 | 0 | yes |
| actual_unmet_since_snapshot | 0.0000 | 0 | yes |
| actual_expired_since_snapshot | 0.0000 | 0.0 | yes |
| usable_on_hand | 4,810.0000 | 4810.0 | yes |
| avg_daily_demand_28d | 512.1429 | 512.1429 | yes |
| forecast_demand_7d | 3,585.0000 | 3585.0 | yes |
| days_of_inventory | 9.3919 | 9.3919 | yes |
| reorder_point | 2,094.2857 | 2094.2857 | yes |
| projected_waste_7d | 1,225.0000 | 1225.0 | yes |
| projected_unmet_7d | 0.0000 | 0.0 | yes |
| projected_waste_coverage | 1,225.0000 | 1225.0 | yes |
| effective_usable | 3,585.0000 | 3585.0 | yes |
| net_requirement | 1,894.9411 | 1894.9411 | yes |
| recommended_order_qty | 0.0000 | 0.0 | yes |
| order_cost | 0.0000 | 0.0 | yes |
| status | Monitor | Monitor | yes |

### ING02 Whole Milk (ml)

- As-of date: 2026-11-16 (snapshot 2026-11-16; approved batches: none)
- Recipe use per item: {'M03': 150.0, 'M04': 250.0, 'M06': 200.0, 'M07': 250.0, 'M08': 230.0, 'M09': 150.0, 'M10': 250.0}
- Snapshot lots: 353,430.0 ml. FEFO replay of approved sales served 0.0, unmet 0.0, expired 0.0. Usable on hand = 353,430.0 ml.
- Average daily demand = sum of usage 2026-10-19..2026-11-15 / 28 = 814,160.0 / 28 = **29,077.14 ml/day**
- Weekday index (Mon..Sun) = [0.819, 0.806, 0.882, 0.971, 1.028, 1.295, 1.199]; 7-day forecast = **203,540.0 ml**
- Days of inventory = 353,430.0 / 29,077.14 = **12.15 days**
- Reorder point = 29,077.14 x 2 days + safety stock 58,910 = **117,064.3 ml**
- Projected waste: next 7 days 50,804.7 ml; coverage period (9 days) 50,804.7 ml. Effective usable = 353,430.0 - 50,804.7 = **302,625.3 ml**
- Status: 302,625.3 vs ROP 117,064.3 and ROP + 7-day forecast 320,604.3 -> **Monitor**
- Net requirement = unmet after arrival 0.0 + safety stock 58,910 - stock left at end 51,838.0 = 7,072.0 ml
- Order: 0 ml (MOQ 10,000, pack 1,000, shelf-life cap 290,771); cost = 0 x $0.0011 = **$0.00**

| Figure | Independent | Pipeline output | Match |
|---|---|---|---|
| snapshot_quantity | 353,430.0000 | 353430.0 | yes |
| actual_consumed_since_snapshot | 0.0000 | 0 | yes |
| actual_unmet_since_snapshot | 0.0000 | 0 | yes |
| actual_expired_since_snapshot | 0.0000 | 0.0 | yes |
| usable_on_hand | 353,430.0000 | 353430.0 | yes |
| avg_daily_demand_28d | 29,077.1429 | 29077.1429 | yes |
| forecast_demand_7d | 203,540.0000 | 203540.0 | yes |
| days_of_inventory | 12.1549 | 12.1549 | yes |
| reorder_point | 117,064.2857 | 117064.2857 | yes |
| projected_waste_7d | 50,804.7088 | 50804.7088 | yes |
| projected_unmet_7d | 0.0000 | 0.0 | yes |
| projected_waste_coverage | 50,804.7088 | 50804.7088 | yes |
| effective_usable | 302,625.2912 | 302625.2912 | yes |
| net_requirement | 7,071.9877 | 7071.9877 | yes |
| recommended_order_qty | 0.0000 | 0.0 | yes |
| order_cost | 0.0000 | 0.0 | yes |
| status | Monitor | Monitor | yes |

### ING18 Bagels (each)

- As-of date: 2026-11-16 (snapshot 2026-11-16; approved batches: none)
- Recipe use per item: {'M15': 1.0}
- Snapshot lots: 115.0 each. FEFO replay of approved sales served 0.0, unmet 0.0, expired 0.0. Usable on hand = 115.0 each.
- Average daily demand = sum of usage 2026-10-19..2026-11-15 / 28 = 402.0 / 28 = **14.36 each/day**
- Weekday index (Mon..Sun) = [0.878, 0.518, 0.86, 0.838, 0.976, 1.539, 1.39]; 7-day forecast = **100.5 each**
- Days of inventory = 115.0 / 14.36 = **8.01 days**
- Reorder point = 14.36 x 1 days + safety stock 29 = **43.4 each**
- Projected waste: next 7 days 56.5 each; coverage period (8 days) 56.5 each. Effective usable = 115.0 - 56.5 = **58.5 each**
- Status: 58.5 vs ROP 43.4 and ROP + 7-day forecast 143.9 -> **Monitor**
- Net requirement = unmet after arrival 54.7 + safety stock 29 - stock left at end 0.0 = 83.7 each
- Order: 0 each (MOQ 24, pack 12, shelf-life cap 72); cost = 0 x $0.45 = **$0.00**

| Figure | Independent | Pipeline output | Match |
|---|---|---|---|
| snapshot_quantity | 115.0000 | 115.0 | yes |
| actual_consumed_since_snapshot | 0.0000 | 0 | yes |
| actual_unmet_since_snapshot | 0.0000 | 0 | yes |
| actual_expired_since_snapshot | 0.0000 | 0.0 | yes |
| usable_on_hand | 115.0000 | 115.0 | yes |
| avg_daily_demand_28d | 14.3571 | 14.3571 | yes |
| forecast_demand_7d | 100.5000 | 100.5 | yes |
| days_of_inventory | 8.0100 | 8.01 | yes |
| reorder_point | 43.3571 | 43.3571 | yes |
| projected_waste_7d | 56.5449 | 56.5449 | yes |
| projected_unmet_7d | 42.0449 | 42.0449 | yes |
| projected_waste_coverage | 56.5449 | 56.5449 | yes |
| effective_usable | 58.4551 | 58.4551 | yes |
| net_requirement | 83.6544 | 83.6544 | yes |
| recommended_order_qty | 0.0000 | 0.0 | yes |
| order_cost | 0.0000 | 0.0 | yes |
| status | Monitor | Monitor | yes |

**Overall: PASS**
