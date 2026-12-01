# Database evidence (2026-11-30)

| File | What it shows |
|---|---|
| `2026-11-30_204840_evidence_log.txt` | Load → verify → repeat load → verify → 59 automated tests (all pass). Real `data/raw` and `data/cleaned` unchanged; no batch approved. |
| `2026-11-30_204840_verification_load1.md` | First load: all 13 tables match the source files cell by cell (136,000+ cells, 0 mismatches), and the totals and integrity checks pass. |
| `2026-11-30_204840_verification_load2.md` | After a repeat load: identical row counts, 0 duplicates, all checks pass. |

The rollback behavior (a duplicate transaction, a late foreign-key failure, a bad value, stale analysis) is proven in `checks/test_database.py`. Each test compares the full contents of every table before and after a failed load, using temporary SQLite files.
