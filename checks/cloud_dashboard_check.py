"""
Render app/app.py headlessly against the assigned cloud MySQL database (credentials loaded from .env into
in-memory Streamlit secrets; no secrets file is written) and compare the displayed figures with MySQL.
Prints no credentials; also asserts that no credential, host or user string appears anywhere on the page.

    .venv\\Scripts\\python.exe checks/cloud_dashboard_check.py
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import text  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from scripts.cloud_config import load_config, redact  # noqa: E402
from scripts.migrate_to_mysql import mysql_engine  # noqa: E402


def main() -> int:
    cfg = load_config()
    os.environ.pop("COFFEE_DB_URL", None)
    at = AppTest.from_file(str(ROOT / "app" / "app.py"), default_timeout=180)
    at.secrets["mysql"] = {"host": cfg.host, "port": cfg.port, "user": cfg.user, "password": cfg.password,
                           "database": cfg.database}
    at.run()
    page = " ".join([m.value for m in at.markdown] + [str(m.value) for m in at.metric] + [m.label for m in at.metric]
                    + [c.value for c in at.caption] + [e.value for e in at.error] + [s.value for s in at.success]
                    + [w.value for w in at.warning] + [i.value for i in at.info])
    for df in at.dataframe:
        page += " " + df.value.to_csv(index=False)
    m = {x.label: x.value for x in at.metric}
    eng = mysql_engine(cfg)
    with eng.connect() as c:
        ps = dict(c.execute(text("SELECT `key`, value FROM pipeline_status")).all())
        n_order = c.execute(text("SELECT COUNT(*) FROM ingredient_status WHERE status='Order Now'")).scalar()
        cost = float(c.execute(text("SELECT COALESCE(SUM(order_cost),0) FROM order_recommendations")).scalar())
        waste = float(c.execute(text("SELECT COALESCE(SUM(projected_waste_cost_7d),0) FROM ingredient_status")).scalar())
        so_p = c.execute(text("SELECT COUNT(DISTINCT ingredient_id) FROM stockouts WHERE basis LIKE 'projected%'")).scalar()
        so_a = c.execute(text("SELECT COUNT(DISTINCT ingredient_id) FROM stockouts WHERE basis LIKE 'actual%'")).scalar()
    eng.dispose()
    as_of = date.fromisoformat(ps["analysis_as_of_date"])
    checks = {
        "app rendered without exceptions": not at.exception,
        "footer shows Cloud MySQL (encrypted connection)": "Cloud MySQL (encrypted connection)" in page,
        "inventory as-of date matches MySQL": f"Inventory as of</b> {as_of:%a %d %b %Y}" in page,
        "latest batch matches MySQL (new_sales_02.csv)": f"batch</b> {ps['latest_approved_batch']}" in page
                                                          and ps["latest_approved_batch"] == "new_sales_02.csv",
        "ingredients to order matches MySQL": int(m.get("Ingredients to order now", -1)) == n_order,
        "ordering cost matches MySQL": m.get("Estimated ordering cost") == f"${cost:,.2f}",
        "projected waste matches MySQL": m.get("Projected waste cost (7 days)") == f"${waste:,.2f}",
        "projected / actual stockouts match MySQL": (int(m.get("Projected stockouts (next 7 days)", -1)) == so_p
                                                     and int(m.get("Stockouts so far (actual)", -1)) == so_a),
        "no credential, host, user or database name on the page": not any(s in page for s in cfg.secrets() if len(s) >= 3),
    }
    out = {"ok": all(checks.values()), "checks": checks,
           "displayed": {k: m.get(k) for k in ("Ingredients to order now", "Estimated ordering cost",
                                               "Projected stockouts (next 7 days)", "Stockouts so far (actual)",
                                               "Projected waste cost (7 days)")}}
    text_out = redact(json.dumps(out, indent=2), cfg)
    print(text_out)
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
