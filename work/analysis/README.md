# Analysis evidence (2026-11-30)

| Path | What it shows |
|---|---|
| `2026-11-30_204109_evidence_log.txt` | Full log of the steps below. Preliminary analysis; independent verification; sandbox scenarios; 49 automated tests (all pass); real `data/raw` and `data/cleaned` unchanged, with no batch approved. |
| `2026-11-30_204109_verification_preliminary.md` | Independent stdlib-only recomputation for Espresso Beans, Blueberries, Whole Milk, and Bagels on the real preliminary output (`output/`). 17/17 figures match for each. |
| `2026-11-30_204109_verification_scenario_run1.md` | The same check on the run-1 scenario, which includes real order quantities, MOQ and pack rounding, and the shelf-life cap. Covers Espresso Beans, Blueberries, Oat Milk, and Croissant Dough; 17/17 figures match for each. |
| `scenario_run1/` | **Isolated test scenario, not an approval.** Analysis output as if `new_sales_01` were approved (as of 2026-11-23). |
| `scenario_run2/` | **Isolated test scenario, not an approval.** Analysis output as if both batches were approved (as of 2026-11-30). Because no deliveries are assumed, many ingredients have actual unmet demand, recorded in `stockouts.csv`. |

The scenarios were produced by approving batches in a temporary copy of `data/cleaned/`. The real approval ledger (`data/cleaned/approved_batches.csv`) does not exist yet. Run 1 and run 2 will create it.
