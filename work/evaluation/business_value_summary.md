# Business value verification (Step 11, 2026-12-01)

Computed by `scripts/evaluate_business_value.py --time-sandbox`. It only reads project data; the live data, database, ledger, raw files, and calculation rules were verified unchanged by fingerprint. All numbers are in `results.json` and the CSV files in this folder. All data is **synthetic**.

| Goal (from proposal) | Target | Result | Verdict |
|---|---|---|---|
| 1. Identify ingredient shortages | ≥ 90 % | **11 / 11 shortage events = 100 %** (day level 43 / 44 = 97.7 %); 0 false alarms | **Met** (on 2 weeks of synthetic data; small sample) |
| 2. Reduce simulated inventory waste | ≥ 15 % | **12.4 %** on the primary measure ($246.31 → $215.71); 16.0 % only if projected end-of-period waste is included; range 6–25 % across baseline assumptions; **with much worse service** | **Not met** on the primary measure. The trade-off is documented. |
| 3. Ordering preparation time | < 10 min (from 30) | **≈ 1.5 min** automated to a reviewed recommendation; ≈ 2.6–3.7 min end to end including human approval | **Met**, against an **assumed** 30-minute manual baseline (not measured) |

## Goal 1: shortage detection

**Method:** compare *predictions made before each week* with *shortages that then occurred*, matched by ingredient and date within the same 7-day window.

- **Predictions** (no deliveries assumed):
  - 16 Nov snapshot analysis (preserved in Run 1's backup) → 16–22 Nov.
  - Run 1's approved analysis → 23–29 Nov.
- **Outcomes:** the approved sales replay (Run 2 live outputs, actual stockouts), which also had no deliveries.

**Results:**

| Measure | Result |
|---|---|
| Shortage events (ingredient × week) | **detected 11 / actual 11 = 100 %** (week 1: Bagels; week 2: 10 ingredients) |
| False alarms | 0 (precision 100 %) |
| Shortage-days | 43 / 44 = 97.7 % |
| Missed day | Oat Milk, 24 Nov. It ran out one day earlier than predicted (25 Nov) because demand was above forecast. |
| Mean first-date error | 0.09 days |
| Not yet verifiable | Run 2's 12 projected shortages for 30 Nov – 6 Dec. No sales for that period exist yet. |

**Limitations:**

- Only 2 weeks and 11 events.
- The demand is synthetic and follows the same weekday pattern the forecast learns, so the forecasting task is easier than real life.
- Several shortages were planted on purpose by the data design.
- Because no deliveries happened, a stockout predicted days ahead is nearly certain to occur. The test confirms the replay and the forecast agree; it is not proof of real-world accuracy.

Files: `goal1_shortage_events.csv`, `goal1_shortage_days.csv`.

## Goal 2: waste reduction simulation

**Fair setup (isolated, in-memory):** identical real approved demand for 16–29 Nov, identical 16 Nov starting stock, the same FEFO and expiry rules, the same MOQ and pack rounding, and the same weekly decision days (16 Nov and 23 Nov).

**Delivery assumption:** an order arrives after the supplier lead time, at the start of the day, with a shelf life counted from arrival. On-order stock counts toward the next decision.

**Policies:**

- **Recommended:** the project's unchanged model. It orders only ingredients at "Order Now" (effective usable ≤ reorder point), with an expiry-aware quantity and a shelf-life cap.
- **Baseline (manual):** every Monday, order up to par = average daily demand × (lead time + 7) × buffer. It counts expiring stock as available and has no shelf-life cap. The primary buffer is ×1.25; ×1.0 and ×1.5 are shown as sensitivity.

| Policy | Orders | Waste 16–29 Nov | + projected waste from end stock (7 days) | Unmet demand (value at cost) | Ingredients short |
|---|---|---|---|---|---|
| Recommended | $1,350.90 | **$215.71** | $0.00 | **$270.64** | 9 |
| Baseline ×1.0 | $1,490.20 | $230.11 | $9.82 | $46.75 | 4 |
| **Baseline ×1.25 (primary)** | $1,967.60 | **$246.31** | $10.62 | $9.70 | 2 |
| Baseline ×1.5 | $2,581.30 | $287.01 | $17.02 | $3.60 | 1 |

**Reduction vs. primary baseline:** 12.4 % on observed waste, 16.0 % including projected end waste. Across buffers: 6.3 / 12.4 / 24.8 % observed.

**Interpretation:**

- **Unavoidable waste:** $215.71 of the waste is stock that was already on hand on 16 Nov and expired before it could be used. It is identical under every policy, which caps the possible percentage reduction in a 14-day window.
- **Ordered stock:** the recommended policy wasted **$0**, against $30.60 for the baseline (Bagels).
- **The trade-off:** the recommended policy placed **no orders on 16 Nov**. Eight ingredients were "Monitor", but none had reached the reorder point. With weekly decisions, they ran out before the next decision. Its lower waste therefore comes partly from ordering less and later, and it causes much more unmet demand ($270.64 vs $9.70; 9 vs 2 ingredients short). This is the same cadence limitation documented for Heavy Cream.
- **Verdict:** the target is **not met** on the primary measure. The waste advantage is not a clean win, because service is worse.

**Not changed (rules are approved and fixed):** a daily decision cadence, or ordering "Monitor" items at a weekly review, would likely fix the service gap. These are recommendations for the user to decide on.

Files: `goal2_policy_comparison.csv`, `goal2_orders_by_policy.csv`.

## Goal 3: ordering preparation time

| Run | Automated stage | Independent reviewer | **Start → reviewed recommendation** | Human review + approval* | Promotion (backup, swap, checks, dashboard) | End to end |
|---|---|---|---|---|---|---|
| Run 1 | 2 s | 49.7 s | **85 s** | ≤ 132 s | 3 s | 220 s (3.7 min) |
| Run 2 | 3 s | 48.4 s | **88 s** | ≤ 65 s | 4 s | 157 s (2.6 min) |

- **Fresh isolated timing:** stage 2.32 s · summary 0.03 s · promote including all checks and the dashboard render 2.46 s.
- **Rejected file:** Run 3 (`broken_sales.csv`) was stopped in under 1 s.
- **\*Human review time is an upper bound.** It spans from the reviewer PASS to the recorded approval, and it includes the time the assistant took to present the proposal as well as the user's own reading.
- **Remaining automated time:** the rest of each "start → recommendation" period is the assistant orchestrating the command.
- **The 30-minute manual baseline is an assumption** from the proposal. It was not measured, so the "from 30 minutes" improvement is relative to that assumption. The "< 10 minutes" part is measured and met.

File: `goal3_timing.json`.
