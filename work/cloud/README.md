# Cloud migration evidence (Phase 2, 2026-12-01)

The local SQLite database `output/coffee_house.db` was migrated to the user's **assigned** cloud MySQL database. The user approved this on 2026-12-01. These files contain **no credentials, host names, user names or database names**: every script output is redacted, and a scan on 2026-12-01 found none of those values in any file here.

| File | What it shows |
|---|---|
| `2026-12-01_092919_inspect.json` | Pre-migration inspection: the assigned database had 0 tables, so there were no name collisions and nothing unrelated to protect. TLS was on. |
| `2026-12-01_092929_migrate.json` | Migration: 14 tables created, 22,616 rows copied in one transaction (9.6 s). The SQLite backup was taken first. |
| `2026-12-01_092930_coffee_house_sqlite_backup.db` | Byte-identical backup of the local SQLite database taken before migrating. Git-ignored (`*.db`). |
| `2026-12-01_092947_verify.json` | Verification: all 14 tables match on row counts **and** SHA-256 content digests. 14 foreign keys are present. 159,362 cells were checked against the source files with 0 mismatches. Calculations (order cost, statuses, waste) match. Run 2 is confirmed. |
| `2026-12-01_093117_dashboard_mysql_check.json` | `app/app.py` was rendered headlessly against MySQL, using in-memory secrets with no file written. All displayed figures match MySQL, and no credential appears on the page. |
| `2026-12-01_094608_dashboard_browser_check.json` | **Live dashboard verified in Chrome (Chrome DevTools MCP).** The dashboard ran at `http://localhost:8501`, reading the user's own `.streamlit/secrets.toml` (never read by the agent). All 14 checks passed: the footer shows "Cloud MySQL (encrypted connection)", the MySQL session is TLS-encrypted, and every Run 2 figure on the page matches direct MySQL queries. There is no error banner and no credential text on the page. The console had 0 errors and 0 warnings (one known Streamlit data-grid "form field label" notice). |
| `2026-12-01_094608_dashboard_cloud_mysql.png` | Screenshot: header and metrics (as of Mon 30 Nov 2026, `new_sales_02.csv`, 12 to order, $1,677.60, 12 projected / 10 actual stockouts, $0.00 waste). |
| `2026-12-01_094608_dashboard_cloud_mysql_footer.png` | Screenshot: footer "Data source: Cloud MySQL (encrypted connection)". |
| `2026-12-01_100917_dryrun_2026-12-01_085538_new_sales_02.json` | **Read-only `publish-cloud --dry-run` of Run 2 against the live cloud.** Gates G1, G2 and G4 passed. The stale-overwrite guard verdict was `identical` (cloud and local ledgers both `new_sales_01`, `new_sales_02`), so there was nothing to publish. A cloud backup was taken and matches the cloud (22,616 rows, per-table SHA-256). Nothing was written to the cloud, and the Run 2 log is byte-identical. |
| `backups/2026-12-01_100917_…_cloud_before.db` | That backup of the cloud's 14 tables. Git-ignored (`*.db`). |
| `2026-12-01_100953_verify.json` | Read-only re-verification after the publish-step work and tests: the cloud is still identical to local (14/14 tables, cell check passed, Run 2 confirmed). |
| `2026-12-01_195318_deployed_dashboard_check.json` | **Deployed app verified in Chrome (Chrome DevTools MCP)** at https://the-coffee-houseapp.streamlit.app/, in an isolated browser context with no sign-in. The page is public and served over HTTPS. The footer shows "Cloud MySQL (encrypted connection)". Batch `new_sales_02.csv`, 20 of 20 ingredients, 12 orders totalling $1,677.60 (row costs add up), and $0.00 projected waste. The app console has 0 errors. A credential scan of the page text and HTML found 0 values. The only console errors come from Streamlit Cloud's hosting wrapper: 404/403 on its own user and analytics endpoints for an anonymous viewer. |
| `2026-12-01_deployed_public_url_signed_out.png` | Screenshot: the public URL, signed out, header and metrics. |
| `2026-12-01_deployed_dashboard_top.png` | Screenshot: the app frame, header, metrics and recommended orders. |
| `2026-12-01_deployed_dashboard_inventory.png` | Screenshot: the Inventory Status table. |
| `2026-12-01_deployed_dashboard_footer.png` | Screenshot: the deployed footer, "Data source: Cloud MySQL (encrypted connection)". |

The first browser attempt (09:42) was refused with MySQL error 1045 (access denied) because `secrets.toml` did not yet match `.env`. The connection test using `.env` succeeded at that point. After the user corrected the file, the reload connected. The dashboard now shows only the numeric MySQL error code and a fixed hint, never the driver message.

Run 2 state in MySQL: latest batch `new_sales_02.csv`, inventory as of 2026-11-30, approved batches `new_sales_01.csv` and `new_sales_02.csv`, 12 recommended orders totalling **$1,677.60**, and projected 7-day waste **$0.00**.

Reproduce (prints yes/no and counts only):

```powershell
.venv\Scripts\python.exe scripts\cloud_connection_test.py
.venv\Scripts\python.exe scripts\migrate_to_mysql.py verify
.venv\Scripts\python.exe checks\cloud_dashboard_check.py
```
