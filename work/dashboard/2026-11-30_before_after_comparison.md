# Dashboard Improvements: Before / After (Chrome DevTools MCP)

**Date:** 2026-11-30, 21:15–21:25
**Approved by the user:** improvements 1–3, plus the chart axis and mobile control overlap.
**Unchanged:** inventory calculations (`scripts/inventory_model.py`, `scripts/analyze_inventory.py`, last modified 20:38–20:39 in the analysis stage), raw data (hashes identical), the database (the dashboard is read-only; DB hash identical after testing), and the approval ledger (no batch approved).

Test method: same browser (Chrome 158 via Chrome DevTools MCP), same URL, same screen sizes as the "before" run (1440×900, 1280×800, 1024×768, 390×844 mobile).

## Results

| Check | Before | After |
|---|---|---|
| **Lighthouse accessibility (desktop, navigation)** | 97: caption contrast 3.79:1 | **100**: no failures |
| Lighthouse best practices | 100 | 100 |
| Deploy button visible | Yes, at every size | **No**. `client.toolbarMode = "viewer"` |
| Truncated KPI cards at 1024×768 | 4 cards | **0**: labels wrap, values scale, cards equal height (111 px) |
| Truncated KPI cards at 1280 / 1440 | 0 | 0 |
| Recommended Orders heading position, 1440×900 | y = 502 px | **y = 296 px** |
| Recommended Orders on mobile 390×844 | 1.54 screens down; first screen = title + 3 date cards | **0.67 screens**: the "No orders needed" message ends at 703 px, inside the first screen. KPIs sit 2 per row. |
| Actual vs projected stockouts | One KPI, "simulated stockouts: 1" (actually 0 happened); split only in a hover tooltip | **Two KPIs** ("Projected stockouts (next 7 days): 1", "Stockouts so far (actual): 0") + a **Stockout Watch** section with banners and a table: Type · Ingredient · Shortage date · Shortfall (qty + unit) · Days short. No hover needed. |
| Inventory table order | Alphabetical | **By urgency**: status (Order Now → Monitor → Sufficient → Overstocked), then shortage risk, then days remaining |
| Mobile inventory table, first visible columns | Ingredient, Status, Usable stock, part of Unit | **Ingredient, Status, Days remaining** (the decision columns) |
| Mobile table toolbar overlapping the Status filter | Overlapped the dropdown arrow | **38 px gap, no overlap** |
| Screen-reader values (a11y tree) | 46 raw values like `21323.5714`, `55.8852` | **0**. Cells read `21,324 g`, `$55.89`, `42 each` |
| Units in tables | Separate "Unit" column | Unit attached to every quantity; numbers right-aligned |
| Status chart axis with 1 ingredient | Only a "0" tick | Ticks 0, 1 (whole numbers, `dtick=1` up to 10) |
| Console errors / warnings | 0 / 0 | 0 / 0 (the same Streamlit-internal "no label" notice remains) |
| Performance (cold load, desktop) | LCP 407 ms, CLS 0.21 | LCP 419 ms, CLS 0.21. No regression; CLS comes from Streamlit's progressive rendering and was not in scope. |
| Filters / forecast selector / Refresh | Pass | Pass: "Showing 1 of 20" with Monitor + Bagels; Espresso Beans 3,023 g/day, 21,159 g/7 days; Refresh keeps filters and selection |

## Numbers still match the database

From `2026-11-30_*_after_improvements_check.txt`, a headless render compared with direct SQL:

- As of Mon 16 Nov 2026 · latest batch none · 0 orders · $0.00 · 1 projected stockout · 0 actual · $155.59 waste · 20 ingredients · 7 expiring lots.
- Stockout Watch: Bagels, projected, Sat 21 Nov 2026, 42 each. This matches the `stockouts` table.
- Spot checks: Espresso Beans, Caramel Syrup, Blueberries and Bagels show stock, reorder point, days and status equal to the database (rounded for display).
- 69/69 automated tests pass. The dashboard tests now also cover: the stockout split (including a run-2 sandbox scenario with real actual stockouts), urgency sort order, and formatted text values.

## Issues found and fixed during the retest

1. **Pinned "Ingredient" column rendered in low-contrast grey.** Streamlit styles pinned columns, and a forced text color didn't override it. Pinning was removed. Ingredient stays the first column, followed by Status and Days remaining.
2. **Caption contrast still failed after the colour change** (2.84:1). DevTools showed Streamlit sets `opacity: 0.6` on caption containers. Overriding it to `opacity: 1` gave Lighthouse 100. The intermediate audit is kept in `lighthouse_desktop_after_settled/` as evidence.
3. **KPI cards had uneven heights** once labels wrapped. They are now equal height.

## Evidence files

| Before | After |
|---|---|
| `before_desktop_viewport.png` | `after_desktop_viewport.png` |
| `before_desktop_fullpage.png` | `after_desktop_fullpage.png` |
| `before_desktop_inventory_table.png` | `after_desktop_inventory_table.png` |
| `before_desktop_expiration.png` | `after_desktop_expiration.png` |
| `before_laptop_1280_truncation.png` | `after_laptop_1280_truncation.png` |
| `before_tablet_1024_truncation.png` | `after_tablet_1024_truncation.png` |
| `before_mobile_viewport.png` | `after_mobile_viewport.png` |
| `before_mobile_orders_inventory.jpeg` | `after_mobile_orders_inventory.jpeg` |
| `test_filters_monitor_bagels.png` | `after_test_filters_monitor_bagels.png` |
| `test_forecast_espresso_beans.png` | `after_test_forecast_espresso_beans.png` |
| `test_stockout_kpi_tooltip.png` | `after_test_stockout_watch.png` |
| `lighthouse_desktop/` | `lighthouse_desktop_after/` (+ `lighthouse_desktop_after_settled/`) |
| `performance_trace_desktop.json.gz` | `performance_trace_desktop_after.json.gz` |
| `2026-11-30_chrome_devtools_test_results.md` | this file, `after_a11y_snapshot.txt`, `*_after_improvements_check.txt` |

The two functional "after" screenshots (filters, forecast) were taken before the final caption-opacity fix, so the small caption text in them is lighter than on the final page. The functionality shown is unchanged.
