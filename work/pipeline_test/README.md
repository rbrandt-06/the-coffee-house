# /run-pipeline: isolated end-to-end test (2026-11-30 / 2026-12-01)

The real command (`/run-pipeline new_sales_01.csv --root <sandbox>`) was run on an **isolated copy** of the project data. The real `data/cleaned`, `output/`, database and ledger were never touched (fingerprint identical before and after), and **neither real batch was approved**.

| File | Shows |
|---|---|
| `2026-11-30_215830_new_sales_01_run.md` | The complete run log, steps 1–10. Validation table; duplicates and sequencing; staging; candidate DB; 15 self-checks (340/340 recalculated figures; 147,977 DB cells); proposed results; reviewer **PASS**; approval (labelled **TEST HARNESS, not a user approval**); promotion with backup; dashboard verification (headless + Chrome DevTools MCP); anomalies (broken_sales line 27 instruction not acted on); final status. |
| `2026-11-30_215830_new_sales_01_reviewer_report.md` | The real reviewer subagent's report, copied without edits (10/10 checks PASS, all 20 ingredients recalculated) |
| `2026-11-30_215830_reviewer_guard_decisions.jsonl` | Guard log for that review: 6 reviewer tool calls, all read-only and allowed. Proves the relative-path guard hook was enforcing during the command's step 5. |
| `2026-11-30_215830_new_sales_01_run.json` | The machine-readable run state and status history |
| `sandbox_dashboard_before_promotion.png` | Sandbox dashboard (localhost:8502) before promotion: as of 16 Nov, no batch, 0 orders |
| `2026-11-30_215830_new_sales_01_dashboard.png` | After promotion: as of 23 Nov, `new_sales_01.csv`, 7 orders, $1,350.90, waste $39.61, 0 console errors |
| `2026-12-01_083911_broken_sales_run.md` | Stop path: `broken_sales.csv` → **FAILED at validation**, nothing changed |
| `2026-12-01_083913_new_sales_01_run.md` | Duplicate protection: re-running an approved batch → **FAILED at duplicate check** |

Rollback (failure before and after the database update), the review and approval gates, the live-changed refusal and tampered raw data are covered by `checks/test_pipeline.py`.
