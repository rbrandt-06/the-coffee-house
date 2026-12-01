# Database Verification

Generated 2026-11-30 20:48:45. Database: `sqlite:///<project>/output/coffee_house.db`.

**Overall: PASS**

## Tables vs source files

| Table | Source rows | DB rows | Missing | Cells compared | Mismatches | OK |
|---|---|---|---|---|---|---|
| ingredients | 20 | 20 | 0 | 120 | 0 | yes |
| menu_items | 15 | 15 | 0 | 60 | 0 | yes |
| recipes | 37 | 37 | 0 | 148 | 0 | yes |
| suppliers | 5 | 5 | 0 | 15 | 0 | yes |
| supplier_ingredients | 20 | 20 | 0 | 120 | 0 | yes |
| inventory_batches | 26 | 26 | 0 | 182 | 0 | yes |
| approved_batches | 0 | 0 | 0 | 0 | 0 | yes |
| sales | 19166 | 19166 | 0 | 134162 | 0 | yes |
| ingredient_status | 20 | 20 | 0 | 660 | 0 | yes |
| forecast_daily | 140 | 140 | 0 | 1540 | 0 | yes |
| order_recommendations | 0 | 0 | 0 | 0 | 0 | yes |
| expiring_inventory | 7 | 7 | 0 | 77 | 0 | yes |
| stockouts | 2 | 2 | 0 | 16 | 0 | yes |

## Calculated results and integrity

| Check | Expected | Actual | OK |
|---|---|---|---|
| no duplicate transaction_id in sales | 19166 | 19166 | yes |
| total quantity sold (sales) | 23601 | 23601 | yes |
| inventory-eligible sales rows (approved batches only) | 0 | 0 | yes |
| total order cost = analysis_summary | 0 | 0.0 | yes |
| status counts = analysis_summary | {'Monitor': 8, 'Overstocked': 4, 'Sufficient Stock': 8} | {'Monitor': 8, 'Overstocked': 4, 'Sufficient Stock': 8} | yes |
| projected 7-day waste cost = analysis_summary | 155.59 | 155.59 | yes |
| pipeline_status.analysis_as_of_date | 2026-11-16 | 2026-11-16 | yes |
| pipeline_status.latest_approved_batch | none | none | yes |
| pipeline_status.last_successful_update recorded | True | True | yes |
| SQLite foreign_key_check violations | 0 | 0 | yes |
| SQLite foreign keys enforced | 1 | 1 | yes |

## pipeline_status

| Key | Value |
|---|---|
| analysis_as_of_date | 2026-11-16 |
| analysis_generated_at | 2026-11-30T20:41:10 |
| approved_batch_count | 0 |
| cleaned_at | 2026-11-30T20:29:49 |
| last_successful_update | 2026-11-30T20:48:44 |
| latest_approved_batch | none |
| order_count | 0 |
| snapshot_date | 2026-11-16 |
| total_order_cost | 0 |
