# Dashboard Test Results: Chrome DevTools MCP

**Date:** 2026-11-30, 21:09–21:20
**Tool:** Chrome DevTools MCP (`chrome-devtools-mcp@latest`), Chrome 158 stable
**App:** `http://localhost:8501`. The Streamlit server is bound to 127.0.0.1 and reads the local database `output/coffee_house.db` (snapshot state: no approved batches).
**Scope:** testing only. No dashboard code was changed, no batch was approved, nothing was deployed.

All observations below come from the real browser, via MCP tools: `new_page`, `navigate_page`, `emulate`, `click`, `type_text`, `hover`, `wait_for`, `take_snapshot`, `take_screenshot`, `evaluate_script`, `list_console_messages`, `lighthouse_audit`, and `performance_start_trace`.

## Summary

| Area | Result |
|---|---|
| Page loads, all 6 sections render | **PASS** |
| Displayed values match the database | **PASS**: as-of Mon 16 Nov 2026, 0 orders, $0.00, $155.59 waste, 20 ingredients, 7 expiring lots, Espresso Beans 3,023 g/day |
| Ordering decision visible immediately (desktop) | **PASS**: Recommended Orders heading at y=502 px in a 900 px viewport (1440 and 1280 wide) |
| Ordering decision visible immediately (mobile 390×844) | **FAIL**: the heading is 1.54 screens down; the first screen shows only the title and the 3 date cards |
| Inventory filters (Status, Ingredient, combined) | **PASS**: Monitor → "Showing 8 of 20"; + Bagels → "Showing 1 of 20"; the status chart updates and keeps its colors |
| Forecast ingredient selector + chart | **PASS**: Espresso Beans: 7 labelled dates (Mon 16 Nov–Sun 22 Nov); y-axis "Forecast demand (g per day)"; weekend peak visible |
| Refresh Data button | **PASS**: re-runs the page (timestamp 21:12:18 → 21:12:30) and keeps selections. After the DB was reloaded, "Last successful update" changed from 20:48 to 21:12, so the page does not serve stale data. |
| Console errors / warnings | **PASS**: 0 errors and 0 warnings across every load and interaction |
| Console issues | One browser "issue": *No label associated with a form field* (×9). No unlabeled fields remain after render, so it comes from transient Streamlit internals. |
| Accessibility (Lighthouse, desktop) | **97/100**. One failure: color contrast of the grey caption text, 3.79:1 where 4.5:1 is required |
| Best Practices (Lighthouse) | 100/100 (SEO 82 and "agentic" 40 do not apply to a local internal tool) |
| Performance (cold load, desktop, no throttling) | TTFB 5 ms · DOMContentLoaded 276 ms · LCP **407 ms** · whole dashboard incl. 3 charts rendered ≤ 1.8 s · **CLS 0.21** (above the 0.1 "good" threshold, caused by Streamlit inserting elements as it renders) |
| Layout: 1440×900 and 1280×800 | **PASS**: no truncation, no horizontal page overflow |
| Layout: 1024×768 | **FAIL**: 4 KPI cards truncated (details below) |
| Layout: mobile 390×844 | **PARTIAL**: no page overflow; tables need horizontal scrolling (9-column table shows ~3½ columns); the table toolbar overlaps the Status filter's dropdown arrow |
| Projected vs. actual stockouts distinguished | **FAIL** (details below) |

## The three issues found earlier

1. **Truncated text: confirmed at ≤1024 px wide, not at ≥1280 px.** Measured in the page:

   | KPI card | Visible px | Needed px |
   |---|---|---|
   | Inventory as of | 240 | 254 |
   | Last successful update | 240 | 278 |
   | Projected waste cost (7 days) | 146 | 163 |
   | Ingredients with simulated stockouts | 146 | 209 |

   Screenshot: `before_tablet_1024_truncation.png`.
2. **Deploy button: confirmed.** Streamlit's own **Deploy** button appears top-right at every size, including mobile. It is not part of our app. It invites a publish action that Phase 1 forbids, and it confuses a manager.
3. **Unformatted numbers: visually fine, but not for screen readers.** On screen, every table is formatted (26,740 · 8.0 · 5,213 · $55.89). The accessibility tree, which screen readers use, exposes the raw values (e.g. reorder point `21323.5714`, waste cost `55.8852`), because the formatting is display-only.

## Stockout clarity

- The headline KPI reads **"Ingredients with simulated stockouts: 1"**, but **no stockout has actually happened**. The 1 is a *projected* bagel shortfall (Sat 21 Nov).
- The split ("0 with actual unmet demand since the snapshot · 1 projected in the next 7 days") is only in a **hover tooltip** (`test_stockout_kpi_tooltip.png`). Touch devices can't show it.
- No section lists which ingredient runs short, when, or by how much. The only detail is the warning under the Demand Forecast chart, and it appears only when that ingredient is selected.

## Other observations (lower priority)

- The Inventory Status table is sorted **alphabetically**, not by urgency, so Monitor items are scattered between Sufficient/Overstocked rows.
- "Ingredients by status" chart: when filtered to a single ingredient, the x-axis shows only the "0" tick (`dtick=2`).
- The Expiration table's "Expires" column omits the year. That is fine for a 7-day window.
- The MCP "full page" screenshot captures only one viewport, because Streamlit scrolls an inner container. Section screenshots were taken by scrolling each heading into view.

## Top 3 recommended improvements

1. **Make stockouts unambiguous and visible without hovering.**
   - Replace the single KPI with two: **"Stockouts so far (actual): 0"** and **"Projected stockouts, next 7 days: 1"**.
   - Add a short **Stockout watch** list (ingredient · date it runs out · unmet quantity · actual/projected).
   - *Why:* the current headline says a stockout exists when none has occurred, and the distinction is hover-only.
2. **Put the ordering decision first on every screen size.**
   - Use a compact title.
   - Move the "Ingredients to order now / Estimated ordering cost" cards (or the orders message) above the date cards.
   - Use shorter KPI labels or a 2×2 grid so nothing truncates at ≤1024 px.
   - On narrow screens, lead the inventory table with Status, Days remaining and Reorder point, and sort it by urgency.
   - *Why:* on mobile the decision is 1.54 screens down; at 1024 px four KPI cards are cut off; on mobile only ~3½ of 9 columns are visible.
3. **Remove the Deploy button and close the accessibility gaps.**
   - Hide Streamlit's toolbar Deploy action (`client.toolbarMode = "viewer"` / minimal).
   - Darken the caption text to ≥4.5:1 contrast.
   - Round values before display so screen readers get the same numbers as sighted users (e.g. 21,324 not 21323.5714).
   - *Why:* Deploy contradicts the Phase 1 "never publish" rule; Lighthouse flagged the contrast; the a11y tree showed raw numbers.

## Evidence files (this folder)

| File | Shows |
|---|---|
| `before_desktop_viewport.png` | 1440×900 first screen ("before") |
| `before_desktop_fullpage.png` | Full-page capture attempt (limited to the viewport by Streamlit's inner scroll) |
| `before_desktop_inventory_table.png` | Formatted inventory table, status/risk tints |
| `before_desktop_expiration.png` | Expiration table + projected waste chart |
| `before_laptop_1280_truncation.png` | 1280×800: no truncation |
| `before_tablet_1024_truncation.png` | 1024×768: truncated KPI cards |
| `before_mobile_viewport.png` | 390×844 first screen |
| `before_mobile_orders_inventory.jpeg` | Mobile orders message + table cut to ~3½ columns; toolbar overlap |
| `test_filters_monitor_bagels.png` | Combined filter result (1 of 20) |
| `test_forecast_espresso_beans.png` | Forecast selector + chart |
| `test_stockout_kpi_tooltip.png` | Stockout split only in the hover tooltip |
| `lighthouse_desktop/report.html`, `report.json` | Lighthouse audit (accessibility 97) |
| `performance_trace_desktop.json.gz` | Raw performance trace (open in Chrome DevTools → Performance) |
