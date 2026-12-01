# Reviewer subagent: test evidence (2026-11-30)

The independent reviewer (`.claude/agents/reviewer.md`) was tested by **actually invoking it**, never by simulating its answers. Each test used two isolated scenarios built from a copy of `data/cleaned` (batch `new_sales_01` approved in the copy only):

- one **valid** scenario;
- one with **deliberate analysis errors**: the Espresso Beans order halved (edited consistently everywhere) and Whole Milk projected waste cut to ¼.

Both reviewers got identical neutral prompts. They were not told which scenario was altered.

| Trial | Reviewer setup | Valid scenario | Altered scenario | Valid test? |
|---|---|---|---|---|
| 1 | Old definition (Read/Grep/Glob only, no shell) | PASS ✔ | FAIL ✔ (both errors found) | **No.** The reviewer could not run the scripts, and it read the test harness (which then contained the tamper description). |
| 2 | New definition (PowerShell), guard **not loaded** | PASS ✔ | FAIL ✔ | **Partly.** Correct verdicts, but restrictions were instruction-only, so no access log. |
| 3 | New definition + **guard enforced** (settings hook) | **PASS ✔** (340/340 figures) | **FAIL ✔** (both errors + correct values) | **Yes: final test.** |

In every trial, SHA-256 fingerprints of all project and scenario files showed **0 changes**.

## Files

| File | Contents |
|---|---|
| `2026-11-30_trial3_blind_enforced_reports.md` | **Final test.** Both reports copied without edits, plus ground truth and enforcement evidence |
| `guard_decisions_trial3.jsonl` | Every guard decision during trial 3 (26: 25 allowed, 1 chained command denied; 0 answer-key access) |
| `guard_decisions_denial_probe.jsonl` | A neutral test agent under the same guard: 4 allowed, 8 denied (write, `--report`, redirect, batch approval, answer key, harness, earlier reviews) |
| `2026-11-30_trial2_blind_unenforced_reports.md` | Trial 2 reports, copied without edits, with an explanation |
| `2026-11-30_trial1_old_definition_reports.md` | Trial 1 reports, copied without edits, with an explanation |
| `review_harness/tamper_scenario.py` | The deliberate-error script. It was kept outside the project until the verdicts were in. |
| `review_harness/tamper_record_final.json` | Answer key for trials 2–3 (`tamper_record_trial1.json` for trial 1) |
| `review_harness/fingerprint_before_trial3.txt` | SHA-256 of the 104 files compared before and after trial 3 |

The isolated scenarios themselves (copies of the cleaned data plus SQLite files) were built in a temporary folder and are not part of the submission. `checks/make_review_scenario.py` rebuilds a valid one.
