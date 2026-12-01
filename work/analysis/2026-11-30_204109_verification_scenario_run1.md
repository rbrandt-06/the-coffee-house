# Independent Verification of Inventory Calculations

Generated 2026-11-30 20:41:12. Clean dir: `<home>\AppData\Local\Temp\claude\70d0b48c5a8ec512\712c1d3b-0578-4a39-b4bd-6a1ba3ef55a5\scratchpad\sandbox\scenario_run1\cleaned`. Output dir: `work\analysis\scenario_run1`.
Recomputed with the Python standard library only, without the pipeline's model code.

### ING01 Espresso Beans (g)

- As-of date: 2026-11-23 (snapshot 2026-11-16; approved batches: ['new_sales_01.csv'])
- Recipe use per item: {'M01': 18.0, 'M02': 18.0, 'M03': 18.0, 'M04': 18.0, 'M05': 18.0, 'M06': 18.0, 'M07': 18.0, 'M08': 18.0}
- Snapshot lots: 27,950.0 g. FEFO replay of approved sales served 21,114.0, unmet 0.0, expired 0.0. Usable on hand = 6,836.0 g.
- Average daily demand = sum of usage 2026-10-26..2026-11-22 / 28 = 83,718.0 / 28 = **2,989.93 g/day**
- Weekday index (Mon..Sun) = [0.821, 0.804, 0.887, 0.98, 1.014, 1.297, 1.197]; 7-day forecast = **20,929.5 g**
- Days of inventory = 6,836.0 / 2,989.93 = **2.29 days**
- Reorder point = 2,989.93 x 5 days + safety stock 6,210 = **21,159.6 g**
- Projected waste: next 7 days 0.0 g; coverage period (12 days) 0.0 g. Effective usable = 6,836.0 - 0.0 = **6,836.0 g**
- Status: 6,836.0 vs ROP 21,159.6 and ROP + 7-day forecast 42,089.1 -> **Order Now**
- Net requirement = unmet after arrival 20,929.5 + safety stock 6,210 - stock left at end 0.0 = 27,139.5 g
- Order: 28,000 g (MOQ 5,000, pack 1,000, shelf-life cap 179,396); cost = 28,000 x $0.025 = **$700.00**

| Figure | Independent | Pipeline output | Match |
|---|---|---|---|
| snapshot_quantity | 27,950.0000 | 27950.0 | yes |
| actual_consumed_since_snapshot | 21,114.0000 | 21114.0 | yes |
| actual_unmet_since_snapshot | 0.0000 | 0.0 | yes |
| actual_expired_since_snapshot | 0.0000 | 0.0 | yes |
| usable_on_hand | 6,836.0000 | 6836.0 | yes |
| avg_daily_demand_28d | 2,989.9286 | 2989.9286 | yes |
| forecast_demand_7d | 20,929.5000 | 20929.5 | yes |
| days_of_inventory | 2.2863 | 2.2863 | yes |
| reorder_point | 21,159.6429 | 21159.6429 | yes |
| projected_waste_7d | 0.0000 | 0.0 | yes |
| projected_unmet_7d | 14,093.5000 | 14093.5 | yes |
| projected_waste_coverage | 0.0000 | 0.0 | yes |
| effective_usable | 6,836.0000 | 6836.0 | yes |
| net_requirement | 27,139.5000 | 27139.5 | yes |
| recommended_order_qty | 28,000.0000 | 28000.0 | yes |
| order_cost | 700.0000 | 700.0 | yes |
| status | Order Now | Order Now | yes |

### ING16 Blueberries (g)

- As-of date: 2026-11-23 (snapshot 2026-11-16; approved batches: ['new_sales_01.csv'])
- Recipe use per item: {'M14': 30.0}
- Snapshot lots: 4,810.0 g. FEFO replay of approved sales served 3,510.0, unmet 0.0, expired 1,300.0. Usable on hand = 0.0 g.
- Average daily demand = sum of usage 2026-10-26..2026-11-22 / 28 = 13,650.0 / 28 = **487.50 g/day**
- Weekday index (Mon..Sun) = [0.794, 0.846, 0.806, 0.947, 0.976, 1.279, 1.352]; 7-day forecast = **3,412.5 g**
- Days of inventory = 0.0 / 487.50 = **0.00 days**
- Reorder point = 487.50 x 2 days + safety stock 1,070 = **2,045.0 g**
- Projected waste: next 7 days 0.0 g; coverage period (9 days) 0.0 g. Effective usable = 0.0 - 0.0 = **0.0 g**
- Status: 0.0 vs ROP 2,045.0 and ROP + 7-day forecast 5,457.5 -> **Order Now**
- Net requirement = unmet after arrival 3,412.5 + safety stock 1,070 - stock left at end 0.0 = 4,482.5 g
- Order: 3,000 g (MOQ 1,000, pack 500, shelf-life cap 3,412); cost = 3,000 x $0.02 = **$60.00**

| Figure | Independent | Pipeline output | Match |
|---|---|---|---|
| snapshot_quantity | 4,810.0000 | 4810.0 | yes |
| actual_consumed_since_snapshot | 3,510.0000 | 3510.0 | yes |
| actual_unmet_since_snapshot | 0.0000 | 0.0 | yes |
| actual_expired_since_snapshot | 1,300.0000 | 1300.0 | yes |
| usable_on_hand | 0.0000 | 0.0 | yes |
| avg_daily_demand_28d | 487.5000 | 487.5 | yes |
| forecast_demand_7d | 3,412.5000 | 3412.5 | yes |
| days_of_inventory | 0.0000 | 0.0 | yes |
| reorder_point | 2,045.0000 | 2045.0 | yes |
| projected_waste_7d | 0.0000 | 0.0 | yes |
| projected_unmet_7d | 3,412.5000 | 3412.5 | yes |
| projected_waste_coverage | 0.0000 | 0.0 | yes |
| effective_usable | 0.0000 | 0.0 | yes |
| net_requirement | 4,482.5000 | 4482.5 | yes |
| recommended_order_qty | 3,000.0000 | 3000.0 | yes |
| order_cost | 60.0000 | 60.0 | yes |
| status | Order Now | Order Now | yes |

### ING03 Oat Milk (ml)

- As-of date: 2026-11-23 (snapshot 2026-11-16; approved batches: ['new_sales_01.csv'])
- Recipe use per item: {'M05': 250.0}
- Snapshot lots: 33,830.0 ml. FEFO replay of approved sales served 26,500.0, unmet 0.0, expired 0.0. Usable on hand = 7,330.0 ml.
- Average daily demand = sum of usage 2026-10-26..2026-11-22 / 28 = 112,750.0 / 28 = **4,026.79 ml/day**
- Weekday index (Mon..Sun) = [0.799, 0.827, 0.929, 0.974, 0.898, 1.318, 1.255]; 7-day forecast = **28,187.5 ml**
- Days of inventory = 7,330.0 / 4,026.79 = **1.82 days**
- Reorder point = 4,026.79 x 2 days + safety stock 8,460 = **16,513.6 ml**
- Projected waste: next 7 days 0.0 ml; coverage period (9 days) 0.0 ml. Effective usable = 7,330.0 - 0.0 = **7,330.0 ml**
- Status: 7,330.0 vs ROP 16,513.6 and ROP + 7-day forecast 44,701.1 -> **Order Now**
- Net requirement = unmet after arrival 27,402.0 + safety stock 8,460 - stock left at end 0.0 = 35,862.0 ml
- Order: 36,000 ml (MOQ 6,000, pack 1,000, shelf-life cap 120,804); cost = 36,000 x $0.003 = **$108.00**

| Figure | Independent | Pipeline output | Match |
|---|---|---|---|
| snapshot_quantity | 33,830.0000 | 33830.0 | yes |
| actual_consumed_since_snapshot | 26,500.0000 | 26500.0 | yes |
| actual_unmet_since_snapshot | 0.0000 | 0.0 | yes |
| actual_expired_since_snapshot | 0.0000 | 0.0 | yes |
| usable_on_hand | 7,330.0000 | 7330.0 | yes |
| avg_daily_demand_28d | 4,026.7857 | 4026.7857 | yes |
| forecast_demand_7d | 28,187.5000 | 28187.5 | yes |
| days_of_inventory | 1.8203 | 1.8203 | yes |
| reorder_point | 16,513.5714 | 16513.5714 | yes |
| projected_waste_7d | 0.0000 | 0.0 | yes |
| projected_unmet_7d | 20,857.5000 | 20857.5 | yes |
| projected_waste_coverage | 0.0000 | 0.0 | yes |
| effective_usable | 7,330.0000 | 7330.0 | yes |
| net_requirement | 35,862.0153 | 35862.0153 | yes |
| recommended_order_qty | 36,000.0000 | 36000.0 | yes |
| order_cost | 108.0000 | 108.0 | yes |
| status | Order Now | Order Now | yes |

### ING17 Croissant Dough (each)

- As-of date: 2026-11-23 (snapshot 2026-11-16; approved batches: ['new_sales_01.csv'])
- Recipe use per item: {'M13': 1.0}
- Snapshot lots: 203.0 each. FEFO replay of approved sales served 198.0, unmet 0.0, expired 0.0. Usable on hand = 5.0 each.
- Average daily demand = sum of usage 2026-10-26..2026-11-22 / 28 = 729.0 / 28 = **26.04 each/day**
- Weekday index (Mon..Sun) = [0.87, 0.871, 0.817, 0.859, 0.901, 1.467, 1.215]; 7-day forecast = **182.2 each**
- Days of inventory = 5.0 / 26.04 = **0.19 days**
- Reorder point = 26.04 x 3 days + safety stock 48 = **126.1 each**
- Projected waste: next 7 days 0.0 each; coverage period (10 days) 0.0 each. Effective usable = 5.0 - 0.0 = **5.0 each**
- Status: 5.0 vs ROP 126.1 and ROP + 7-day forecast 308.4 -> **Order Now**
- Net requirement = unmet after arrival 182.2 + safety stock 48 - stock left at end 0.0 = 230.2 each
- Order: 240 each (MOQ 48, pack 24, shelf-life cap 2,343); cost = 240 x $0.55 = **$132.00**

| Figure | Independent | Pipeline output | Match |
|---|---|---|---|
| snapshot_quantity | 203.0000 | 203.0 | yes |
| actual_consumed_since_snapshot | 198.0000 | 198.0 | yes |
| actual_unmet_since_snapshot | 0.0000 | 0.0 | yes |
| actual_expired_since_snapshot | 0.0000 | 0.0 | yes |
| usable_on_hand | 5.0000 | 5.0 | yes |
| avg_daily_demand_28d | 26.0357 | 26.0357 | yes |
| forecast_demand_7d | 182.2500 | 182.25 | yes |
| days_of_inventory | 0.1920 | 0.192 | yes |
| reorder_point | 126.1071 | 126.1071 | yes |
| projected_waste_7d | 0.0000 | 0.0 | yes |
| projected_unmet_7d | 177.2500 | 177.25 | yes |
| projected_waste_coverage | 0.0000 | 0.0 | yes |
| effective_usable | 5.0000 | 5.0 | yes |
| net_requirement | 230.2500 | 230.25 | yes |
| recommended_order_qty | 240.0000 | 240.0 | yes |
| order_cost | 132.0000 | 132.0 | yes |
| status | Order Now | Order Now | yes |

**Overall: PASS**
