# Validation evidence (2026-11-30)

Evidence for the cleaning and validation stage. All files here are generated output; nothing here is an input.

| File | What it shows |
|---|---|
| `2026-11-30_202911_evidence_log.txt` | Full console log of every step. Raw hashes before and after (identical); validation of all files; 31 automated tests (all pass, 28 in step 2 plus 3 more in step 8); cleaning of reference data and history; dry-run of `new_sales_01` (would approve); `new_sales_02` refused because run 1 must be approved first; `broken_sales.csv` rejected; `data/cleaned/` unchanged by the rejected attempts. |
| `2026-11-30_202914_validation.md` / `.json` | Validation report: 8 valid files PASS with 0 errors and 0 warnings. `broken_sales.csv` FAILS with 14 errors, each explained. |
| `2026-11-30_202954_rejected_new_sales_02.md` / `.json` | Batch-sequence protection: week 2 cannot be approved before week 1. |
| `2026-11-30_202957_rejected_broken_sales.md` / `.json` | The broken file was refused (14 data errors + 1 sequence error), and nothing was written to `data/cleaned/`. |

The embedded instruction in `broken_sales.csv` (line 27, `TXN-20261130-0007`) was detected, quoted for review, and **not acted on**.
