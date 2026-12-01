"""
The Coffee House – Inventory & Ordering Dashboard (read-only).

    .venv\\Scripts\\streamlit.exe run app/app.py --server.address localhost

* Reads ONLY from the database built by scripts/load_database.py, never from CSVs.
* Read-only: SQLite is opened with mode=ro; the app issues SELECT statements only.
  It never places orders, approves batches, or changes data.
* No data caching: every page load / "Refresh data" re-queries the database.
* Connection, in order: env var COFFEE_DB_URL (SQLite only); the [mysql] section of
  Streamlit secrets (.streamlit/secrets.toml locally, the "Secrets" box on Streamlit
  Community Cloud), which requires TLS; else the local output/coffee_house.db.
  Other remote URLs are refused (see load_database.make_engine). Errors never show
  connection details.
* Presentation only: every number is calculated by the pipeline. Table values are
  pre-formatted text (with units) so screen readers get the same numbers as the screen.
"""

from __future__ import annotations

import os
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import URL, Engine, make_url

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.load_database import DEFAULT_SQLITE, ENV_VAR, TABLES, describe_url, make_engine  # noqa: E402

# --- Palette (status colors validated for color-vision deficiency on the cream surface) ---
CREAM, BEIGE, ESPRESSO, MUTED = "#fbf7f0", "#efe4d3", "#3b2a20", "#5e4f43"   # MUTED >= 4.5:1 on cream
BROWN, GRID, AXIS = "#7b4a2d", "#e8dfd0", "#d9cdb8"
STATUS_ORDER = ["Order Now", "Monitor", "Sufficient Stock", "Overstocked"]
STATUS_COLORS = {"Order Now": "#9c2f20", "Monitor": "#d98a1c", "Sufficient Stock": "#3a9a7a",
                 "Overstocked": "#6c5fc7"}
STATUS_TINTS = {"Order Now": "#f3d6d0", "Monitor": "#f8e5c6", "Sufficient Stock": "#d4ece3",
                "Overstocked": "#e2def5"}
STATUS_ICONS = {"Order Now": "▲", "Monitor": "●", "Sufficient Stock": "✓", "Overstocked": "■"}
RISK_RANK = {"High": 0, "Medium": 1}
RISK_TINTS = {"High": "#f3d6d0", "Medium": "#f8e5c6", "Watch": "#f8e5c6"}
FONT = "system-ui, -apple-system, 'Segoe UI', sans-serif"

st.set_page_config(page_title="The Coffee House – Inventory", page_icon="☕", layout="wide")
st.markdown(f"""
<style>
  .block-container {{ padding-top: 1.5rem; max-width: 1300px; }}
  h1 {{ color: {ESPRESSO}; font-weight: 700; font-size: clamp(1.45rem, 3.2vw, 2.4rem) !important;
        line-height: 1.2; padding-bottom: .2rem; }}
  h2 {{ color: {BROWN}; border-bottom: 2px solid {BEIGE}; padding-bottom: .3rem; margin-top: 1.2rem;
        font-size: clamp(1.25rem, 2.4vw, 1.9rem) !important; }}
  .info-line {{ color: {MUTED}; font-size: .95rem; line-height: 1.6; }}
  .info-line b {{ color: {ESPRESSO}; }}
  /* captions: Streamlit fades them with opacity .6 (measured 2.8–3.8:1 on cream in Chrome DevTools);
     use a solid darker colour instead (>= 4.5:1) */
  [data-testid="stCaptionContainer"] {{ opacity: 1 !important; }}
  [data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p {{ color: {MUTED} !important; }}
  /* KPI cards: wrap instead of truncating, scale value text with the screen */
  [data-testid="stMetric"] {{ background: #fffdf9; border: 1px solid {BEIGE}; border-radius: 10px; padding: .6rem .9rem; }}
  [data-testid="stMetricLabel"], [data-testid="stMetricLabel"] * {{ white-space: normal !important;
        overflow: visible !important; text-overflow: clip !important; }}
  [data-testid="stMetricLabel"] p {{ color: {MUTED}; font-size: .85rem; line-height: 1.25; }}
  [data-testid="stMetricValue"], [data-testid="stMetricValue"] * {{ color: {ESPRESSO}; white-space: normal !important;
        overflow: visible !important; text-overflow: clip !important; font-size: clamp(1.35rem, 2.3vw, 2rem); line-height: 1.2; }}
  .st-key-kpis [data-testid="stColumn"] > div, .st-key-kpis [data-testid="stVerticalBlock"],
  .st-key-kpis [data-testid="stElementContainer"], .st-key-kpis [data-testid="stMetric"] {{ height: 100%; }}
  /* keep two KPI cards per row on phones instead of five stacked cards */
  @media (max-width: 640px) {{
    .st-key-kpis [data-testid="stHorizontalBlock"] {{ flex-wrap: wrap !important; gap: .5rem !important; }}
    .st-key-kpis [data-testid="stColumn"] {{ flex: 1 1 calc(50% - .5rem) !important; min-width: calc(50% - .5rem) !important; }}
    [data-testid="stMetric"] {{ padding: .45rem .7rem; }}
  }}
  /* room above tables so their hover toolbar never covers the filter controls */
  [data-testid="stElementContainer"]:has([data-testid="stDataFrame"]) {{ margin-top: 1.4rem; }}
</style>
""", unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Database access (read-only, no data caching)
# ---------------------------------------------------------------------------
def database_url() -> tuple[str, bool]:
    """(url, from_secrets_mysql). Order: COFFEE_DB_URL env var (dev/tests) -> [mysql] section in
    .streamlit/secrets.toml (the user's assigned cloud database) -> COFFEE_DB_URL secret -> local SQLite."""
    url = os.environ.get(ENV_VAR)
    if url:
        return url, False
    try:
        if "mysql" in st.secrets:
            m = st.secrets["mysql"]
            missing = [k for k in ("host", "port", "user", "password", "database") if not str(m.get(k, "")).strip()]
            if missing:
                raise ValueError("the [mysql] section of .streamlit/secrets.toml is missing: " + ", ".join(missing))
            return URL.create("mysql+pymysql", username=str(m["user"]), password=str(m["password"]),
                              host=str(m["host"]), port=int(m["port"]), database=str(m["database"]),
                              query={"charset": "utf8mb4"}).render_as_string(hide_password=False), True
        url = st.secrets.get(ENV_VAR)
    except ValueError:
        raise
    except Exception:          # no secrets file configured
        url = None
    return url or f"sqlite:///{DEFAULT_SQLITE.as_posix()}", False


@st.cache_resource(show_spinner=False)
def get_engine(url: str, from_secrets_mysql: bool = False) -> Engine:
    """Caches the connection pool only, never query results."""
    u = make_url(url)
    if u.get_backend_name() == "sqlite":
        path = Path(u.database or "")
        if not path.exists():
            raise FileNotFoundError(f"database file not found: {path}")
        return create_engine(f"sqlite:///file:{path.as_posix()}?mode=ro&uri=true")
    if not from_secrets_mysql:
        return make_engine(url)      # other remote URLs stay refused unless explicitly allowed
    engine = make_engine(url, allow_remote=True)   # the user's assigned database, configured in secrets.toml
    with engine.connect() as conn:                 # refuse unencrypted connections
        cipher = (conn.execute(text("SHOW SESSION STATUS LIKE 'Ssl_cipher'")).fetchone() or ("", ""))[1]
    if not cipher:
        engine.dispose()
        raise ConnectionError("the MySQL connection is not encrypted (TLS); refusing to use it")
    return engine


def is_remote(url: str) -> bool:
    return make_url(url).get_backend_name() != "sqlite"


PROBLEMS: list[str] = []


def query(engine: Engine, sql, **params) -> pd.DataFrame:
    try:
        with engine.connect() as conn:
            return pd.read_sql(text(sql) if isinstance(sql, str) else sql, conn, params=params)
    except Exception as exc:     # remote errors can contain host/user names: show the error type only
        detail = "" if engine.dialect.name != "sqlite" else f": {str(exc).splitlines()[0][:160]}"
        PROBLEMS.append(f"{type(exc).__name__}{detail}")
        return pd.DataFrame()


def fmt_qty(v, unit: str = "") -> str:
    if v is None or pd.isna(v):
        return "–"
    return f"{v:,.0f} {unit}".strip() if abs(v) >= 10 or unit == "each" else f"{v:,.1f} {unit}".strip()


def fmt_money(v) -> str:
    return "–" if v is None or pd.isna(v) else f"${v:,.2f}"


def fmt_days(v) -> str:
    return "–" if v is None or pd.isna(v) else f"{v:,.1f}"


def fmt_date(s, with_year: bool = True) -> str:
    if s is None or (isinstance(s, float) and pd.isna(s)) or s == "":
        return "–"
    d = s if isinstance(s, date) else date.fromisoformat(str(s)[:10])
    return d.strftime("%a %d %b %Y" if with_year else "%a %d %b")


def fmt_ts(s) -> str:
    try:
        return datetime.fromisoformat(str(s)).strftime("%d %b %Y, %H:%M")
    except ValueError:
        return str(s) if s else "–"


def base_fig(height: int) -> go.Figure:
    fig = go.Figure()
    fig.update_layout(height=height, margin=dict(l=8, r=24, t=8, b=8), paper_bgcolor=CREAM, plot_bgcolor=CREAM,
                      font=dict(family=FONT, color=ESPRESSO, size=13), showlegend=False, barcornerradius=4,
                      hoverlabel=dict(bgcolor="#fffdf9", bordercolor=AXIS, font=dict(color=ESPRESSO, family=FONT)))
    fig.update_xaxes(showgrid=False, linecolor=AXIS, tickfont=dict(color=MUTED), zeroline=False)
    fig.update_yaxes(gridcolor=GRID, linecolor=AXIS, tickfont=dict(color=MUTED), zeroline=False)
    return fig


def tint(mapping: dict):
    return lambda v: f"background-color: {mapping[v]}; color: {ESPRESSO}; font-weight: 600" if v in mapping else ""


def status_label(s: str) -> str:
    return f"{STATUS_ICONS.get(s, '')} {s}".strip()


def columns_cfg(*numeric: str, **extra) -> dict:
    """Right-aligned number columns (values are formatted text). Ingredient is NOT pinned:
    Streamlit renders pinned columns in low-contrast grey (seen in Chrome DevTools testing)."""
    cfg = {c: st.column_config.TextColumn(alignment="right") for c in numeric}
    cfg.update(extra)
    return cfg


def ink(styler, col: str = "Ingredient"):
    """Full-contrast, slightly bolder ingredient names."""
    return styler.map(lambda v: f"color: {ESPRESSO}; font-weight: 500", subset=[col])


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
st.title("☕ The Coffee House – Inventory & Ordering Dashboard")

MYSQL_HINTS = {1045: "access denied: check user and password", 1044: "user has no access to that database",
               1049: "unknown database: check the database name", 2003: "cannot reach server: check host and port",
               2005: "unknown host: check the host name", 2013: "connection lost during login"}


def mysql_error_hint(exc: BaseException) -> str:
    """Numeric MySQL error code + fixed hint only. Never the driver message (it can contain host/user)."""
    orig = getattr(exc, "orig", None)
    code = orig.args[0] if orig is not None and getattr(orig, "args", None) else None
    if not isinstance(code, int):
        return ""
    return f", MySQL error {code}" + (f": {MYSQL_HINTS[code]}" if code in MYSQL_HINTS else "")


url = None
try:
    url, from_secrets = database_url()
    engine = get_engine(url, from_secrets)
except Exception as exc:
    if isinstance(exc, ValueError) or url is None or not is_remote(url):
        detail = str(exc)                  # local file problems / missing secret keys (names only)
    else:
        detail = f"Cloud database connection failed ({type(exc).__name__}{mysql_error_hint(exc)}). Check .streamlit/secrets.toml."
    st.error(f"**The database is not available.** {detail}\n\n"
             "Locally, build it with `.venv\\Scripts\\python.exe scripts\\load_database.py`, then refresh this page.")
    st.stop()

status_kv = query(engine, select(TABLES["pipeline_status"]))   # "key" is reserved in MySQL; let SQLAlchemy quote it
ps = dict(zip(status_kv["key"], status_kv["value"])) if not status_kv.empty else {}
inv = query(engine, """
    SELECT s.*, si.lead_time_days AS supplier_lead_time
    FROM ingredient_status s LEFT JOIN supplier_ingredients si ON si.ingredient_id = s.ingredient_id
    ORDER BY s.ingredient_name""")
orders = query(engine, """
    SELECT o.ingredient_id, o.ingredient_name, o.order_qty, o.unit, o.supplier_name, o.expected_arrival,
           o.order_cost, o.notes, si.lead_time_days, s.usable_on_hand, s.reorder_point,
           s.shortage_risk, s.projected_stockout_date
    FROM order_recommendations o
    JOIN ingredient_status s ON s.ingredient_id = o.ingredient_id
    JOIN supplier_ingredients si ON si.ingredient_id = o.ingredient_id""")
expiring = query(engine, "SELECT * FROM expiring_inventory ORDER BY expiration_date, ingredient_name")
stockouts = query(engine, "SELECT basis, date, ingredient_id, ingredient_name, unit, demand, served, unmet FROM stockouts")

latest = ps.get("latest_approved_batch", "none")
as_of = fmt_date(ps.get("analysis_as_of_date"))

# Stockouts split by basis: "actual" = already happened in approved sales; "projected" = next 7 days
if not stockouts.empty:
    stockouts["kind"] = stockouts["basis"].map(lambda b: "actual" if str(b).startswith("actual") else "projected")
    so_summary = (stockouts.sort_values("date")
                  .groupby(["kind", "ingredient_id", "ingredient_name", "unit"], as_index=False)
                  .agg(first_date=("date", "first"), last_date=("date", "last"), days_short=("date", "nunique"),
                       unmet=("unmet", "sum")))
else:
    so_summary = pd.DataFrame(columns=["kind", "ingredient_id", "ingredient_name", "unit", "first_date",
                                       "last_date", "days_short", "unmet"])
actual_so = so_summary[so_summary["kind"] == "actual"]
projected_so = so_summary[so_summary["kind"] == "projected"]

n_order = int((inv["status"] == "Order Now").sum()) if not inv.empty else 0
order_cost = float(orders["order_cost"].sum()) if not orders.empty else 0.0
waste_cost = float(inv["projected_waste_cost_7d"].sum()) if not inv.empty else 0.0

# ---------------------------------------------------------------------------
# 1. Overview – decision KPIs first
# ---------------------------------------------------------------------------
top = st.columns([4, 1])
top[0].markdown(
    f"<div class='info-line'><b>Inventory as of</b> {as_of} &nbsp;·&nbsp; "
    f"<b>Last successful update</b> {fmt_ts(ps.get('last_successful_update'))} &nbsp;·&nbsp; "
    f"<b>Latest approved sales batch</b> {latest if latest != 'none' else 'None yet (16 Nov snapshot)'}"
    f"<br>Read-only view of the {'cloud' if is_remote(url) else 'local'} database. Figures are calculated by the pipeline, not by this page.</div>",
    unsafe_allow_html=True)
if top[1].button("↻ Refresh data", width="stretch"):
    st.rerun()

with st.container(key="kpis"):
    k = st.columns(5)
    k[0].metric("Ingredients to order now", n_order)
    k[1].metric("Estimated ordering cost", fmt_money(order_cost))
    k[2].metric("Projected stockouts (next 7 days)", len(projected_so),
                help="Ingredients expected to run short in the next 7 days if no delivery arrives.")
    k[3].metric("Stockouts so far (actual)", len(actual_so),
                help="Ingredients whose approved sales already exceeded the stock on hand since the 16 Nov snapshot.")
    k[4].metric("Projected waste cost (7 days)", fmt_money(waste_cost),
                help="Stock expected to expire before it is used, valued at unit cost.")

# ---------------------------------------------------------------------------
# 2. Recommended orders
# ---------------------------------------------------------------------------
st.header("Recommended Orders")
if orders.empty:
    st.success(f"**No orders needed right now.** No ingredient has reached its reorder point as of {as_of}.")
    watch = inv.loc[inv["status"] == "Monitor", "ingredient_name"].tolist() if not inv.empty else []
    if watch:
        st.info("**Keep an eye on:** " + ", ".join(watch) + ". These are within a week of their reorder point.")
else:
    o = orders.assign(_r=orders["shortage_risk"].map(RISK_RANK).fillna(2)).sort_values(["_r", "projected_stockout_date"])

    def reason(r) -> str:
        parts = [f"Stock {fmt_qty(r['usable_on_hand'], r['unit'])} is at or below the reorder point "
                 f"{fmt_qty(r['reorder_point'], r['unit'])}."]
        if r["shortage_risk"] == "High":
            parts.append(f"Runs out {fmt_date(r['projected_stockout_date'], False)}, before a delivery can arrive.")
        elif r["shortage_risk"] == "Medium":
            parts.append(f"Runs out {fmt_date(r['projected_stockout_date'], False)} without this order.")
        if isinstance(r["notes"], str) and r["notes"]:
            parts.append(r["notes"][0].upper() + r["notes"][1:] + ".")
        return " ".join(parts)

    table = pd.DataFrame({
        "Priority": [{0: "1 · Urgent", 1: "2 · High"}.get(int(x), "3 · Normal") for x in o["_r"]],
        "Ingredient": o["ingredient_name"],
        "Order quantity": [fmt_qty(q, u) for q, u in zip(o["order_qty"], o["unit"])],
        "Estimated cost": [fmt_money(v) for v in o["order_cost"]],
        "Usable stock": [fmt_qty(v, u) for v, u in zip(o["usable_on_hand"], o["unit"])],
        "Supplier": o["supplier_name"],
        "Lead time": [f"{int(d)} day{'s' if int(d) != 1 else ''}" for d in o["lead_time_days"]],
        "Arrives": [fmt_date(d, False) for d in o["expected_arrival"]],
        "Reason": o.apply(reason, axis=1),
    })
    urgent = int((o["_r"] == 0).sum())
    if urgent:
        st.error(f"**{urgent} urgent order(s):** these ingredients will run out before a delivery can arrive. "
                 "Order today.")
    st.dataframe(ink(table.style.map(tint({"1 · Urgent": STATUS_TINTS["Order Now"],
                                           "2 · High": STATUS_TINTS["Monitor"]}), subset=["Priority"])),
                 hide_index=True,
                 column_config=columns_cfg("Order quantity", "Estimated cost", "Usable stock", "Lead time",
                                           Reason=st.column_config.TextColumn(width="large")))
    st.caption(f"Total estimated cost: {fmt_money(order_cost)} for {len(o)} order(s). Quantities respect supplier "
               "minimums and pack sizes. No order has been placed. This page is read-only.")

# ---------------------------------------------------------------------------
# 2b. Stockout watch – actual vs projected, no hover needed
# ---------------------------------------------------------------------------
st.header("Stockout Watch")
if actual_so.empty:
    st.success("**No stockouts have happened so far.** Approved sales since the 16 Nov snapshot were fully "
               "covered by stock on hand.")
else:
    st.error(f"**{len(actual_so)} ingredient(s) already ran short** in approved sales since the snapshot "
             "(simulated: sales were recorded, but stock could not cover them).")
if projected_so.empty:
    st.success("**No stockouts are projected in the next 7 days.**")
else:
    st.warning(f"**{len(projected_so)} ingredient(s) projected to run short in the next 7 days** if no delivery "
               "arrives.")
if not so_summary.empty:
    so = so_summary.assign(_k=so_summary["kind"].map({"actual": 0, "projected": 1})).sort_values(["_k", "first_date"])
    st.dataframe(pd.DataFrame({
        "Type": so["kind"].map({"actual": "Already happened", "projected": "Projected (next 7 days)"}),
        "Ingredient": so["ingredient_name"],
        "Shortage date": [fmt_date(d) for d in so["first_date"]],
        "Shortfall": [fmt_qty(v, u) for v, u in zip(so["unmet"], so["unit"])],
        "Days short": so["days_short"].astype(int),
    }).style.map(lambda v: f"background-color: {STATUS_TINTS['Order Now']}; font-weight: 600"
                 if v == "Already happened" else
                 (f"background-color: {STATUS_TINTS['Monitor']}; font-weight: 600"
                  if str(v).startswith("Projected") else ""), subset=["Type"]).pipe(ink),
        hide_index=True, column_config=columns_cfg("Shortfall", "Days short"))
    st.caption("Shortage date = first day demand exceeds usable stock. Shortfall = ingredient demand that could "
               "not be covered (unmet demand), in the ingredient's unit. No deliveries are assumed.")

# ---------------------------------------------------------------------------
# 3. Inventory status – sorted by urgency
# ---------------------------------------------------------------------------
st.header("Inventory Status")
if inv.empty:
    st.warning("No inventory analysis found in the database. Run the analysis and database load.")
else:
    f1, f2 = st.columns(2)
    pick_ing = f1.multiselect("Ingredient", sorted(inv["ingredient_name"]), placeholder="All ingredients")
    pick_status = f2.multiselect("Status", STATUS_ORDER, placeholder="All statuses")
    view = inv.assign(_s=inv["status"].map({s: i for i, s in enumerate(STATUS_ORDER)}).fillna(9),
                      _r=inv["shortage_risk"].map(RISK_RANK).fillna(2))
    view = view.sort_values(["_s", "_r", "days_of_inventory", "ingredient_name"], na_position="last")
    if pick_ing:
        view = view[view["ingredient_name"].isin(pick_ing)]
    if pick_status:
        view = view[view["status"].isin(pick_status)]

    status_table = pd.DataFrame({
        "Ingredient": view["ingredient_name"],
        "Status": view["status"],
        "Days remaining": [fmt_days(v) for v in view["days_of_inventory"]],
        "Usable stock": [fmt_qty(v, u) for v, u in zip(view["usable_on_hand"], view["unit"])],
        "Reorder point": [fmt_qty(v, u) for v, u in zip(view["reorder_point"], view["unit"])],
        "7-day forecast": [fmt_qty(v, u) for v, u in zip(view["forecast_demand_7d"], view["unit"])],
        "Shortage risk": view["shortage_risk"],
        "Expiration risk": view["expiration_risk"],
    })
    st.dataframe(
        ink(status_table.style.format({"Status": status_label})
            .map(tint(STATUS_TINTS), subset=["Status"])
            .map(tint(RISK_TINTS), subset=["Shortage risk", "Expiration risk"])),
        hide_index=True, height=min(38 + 35 * max(len(status_table), 1), 740),
        column_config=columns_cfg("Usable stock", "Reorder point", "7-day forecast", **{
            "Days remaining": st.column_config.TextColumn(alignment="right",
                                                          help="Usable stock ÷ average daily demand")}))
    st.caption(f"Showing {len(view)} of {len(inv)} ingredients, most urgent first. Days remaining = usable stock ÷ "
               "average daily demand (last 28 days). Reorder point = average daily demand × supplier lead time "
               "+ safety stock.")

    counts = view["status"].value_counts().reindex(STATUS_ORDER, fill_value=0)
    fig = base_fig(240)
    fig.add_bar(y=[status_label(s) for s in STATUS_ORDER], x=counts.values, orientation="h",
                marker_color=[STATUS_COLORS[s] for s in STATUS_ORDER], text=counts.values, textposition="outside",
                textfont=dict(color=ESPRESSO), cliponaxis=False,
                hovertemplate="%{y}: %{x} ingredient(s)<extra></extra>")
    fig.update_yaxes(autorange="reversed", showgrid=False, tickfont=dict(color=ESPRESSO, size=13))
    top_count = int(counts.max()) if len(counts) else 0
    fig.update_xaxes(title=dict(text="Number of ingredients", font=dict(color=MUTED)), showgrid=True, gridcolor=GRID,
                     tick0=0, dtick=1 if top_count <= 10 else 2, range=[0, max(top_count, 1) * 1.12])
    st.subheader("Ingredients by status")
    st.plotly_chart(fig, config={"displayModeBar": False})

# ---------------------------------------------------------------------------
# 4. Expiration and waste
# ---------------------------------------------------------------------------
st.header("Expiration and Waste")
if expiring.empty:
    st.success("No inventory lots expire within the next 7 days.")
else:
    exp_table = pd.DataFrame({
        "When": expiring["basis"].map(lambda b: "Already expired" if b.startswith("actual") else "Next 7 days"),
        "Ingredient": expiring["ingredient_name"],
        "Expires": [fmt_date(d, False) for d in expiring["expiration_date"]],
        "Days left": expiring["days_until_expiry"].astype(int),
        "Quantity at risk": [fmt_qty(v, u) for v, u in zip(expiring["waste_qty"], expiring["unit"])],
        "Estimated waste cost": [fmt_money(v) for v in expiring["waste_cost"]],
        "Quantity on hand": [fmt_qty(v, u) for v, u in zip(expiring["quantity_at_as_of"], expiring["unit"])],
        "Expected to be used": [fmt_qty(v, u) for v, u in zip(expiring["used_before_expiry"], expiring["unit"])],
        "Batch": expiring["batch_id"],
    })
    st.dataframe(ink(exp_table.style.map(lambda v: f"background-color: {STATUS_TINTS['Order Now']}; font-weight: 600"
                                         if v not in ("$0.00", "–") else "", subset=["Estimated waste cost"])),
                 hide_index=True, column_config=columns_cfg("Days left", "Quantity at risk", "Estimated waste cost",
                                                            "Quantity on hand", "Expected to be used"))
    st.caption("First-expiring stock is used first. 'Quantity at risk' is what is projected to expire before it "
               "can be used at the forecast demand.")

waste = inv[inv["projected_waste_cost_7d"] > 0].sort_values("projected_waste_cost_7d") if not inv.empty else inv
st.subheader("Projected waste cost by ingredient (next 7 days)")
if waste.empty:
    st.info("No waste is projected for the next 7 days.")
else:
    fig = base_fig(70 + 44 * len(waste))
    fig.add_bar(y=waste["ingredient_name"], x=waste["projected_waste_cost_7d"], orientation="h", marker_color=BROWN,
                text=[fmt_money(v) for v in waste["projected_waste_cost_7d"]], textposition="outside",
                textfont=dict(color=ESPRESSO), cliponaxis=False,
                customdata=list(zip(waste["projected_waste_7d"], waste["unit"])),
                hovertemplate="%{y}<br>$%{x:,.2f} (%{customdata[0]:,.0f} %{customdata[1]})<extra></extra>")
    fig.update_xaxes(title=dict(text="Estimated waste cost (USD)", font=dict(color=MUTED)), tickprefix="$",
                     showgrid=True, gridcolor=GRID)
    fig.update_yaxes(showgrid=False, tickfont=dict(color=ESPRESSO, size=13))
    st.plotly_chart(fig, config={"displayModeBar": False})

# ---------------------------------------------------------------------------
# 5. Demand forecast
# ---------------------------------------------------------------------------
st.header("Demand Forecast")
if inv.empty:
    st.warning("No forecast available.")
else:
    names = inv.sort_values("ingredient_name")
    order_first = names.assign(_o=names["status"].map({s: i for i, s in enumerate(STATUS_ORDER)})).sort_values(
        ["_o", "ingredient_name"])
    choice = st.selectbox("Ingredient", names["ingredient_name"].tolist(),
                          index=names["ingredient_name"].tolist().index(order_first["ingredient_name"].iloc[0]))
    row = inv[inv["ingredient_name"] == choice].iloc[0]
    fc = query(engine, "SELECT * FROM forecast_daily WHERE ingredient_id = :i ORDER BY date", i=row["ingredient_id"])
    if fc.empty:
        st.info(f"No forecast rows for {choice}.")
    else:
        unit = row["unit"]
        m = st.columns(3)
        m[0].metric("Average daily demand (last 28 days)", fmt_qty(row["avg_daily_demand_28d"], unit))
        m[1].metric("Forecast, next 7 days", fmt_qty(row["forecast_demand_7d"], unit))
        m[2].metric("Usable stock now", fmt_qty(row["usable_on_hand"], unit))
        labels = [fmt_date(d, False) for d in fc["date"]]
        fig = base_fig(320)
        fig.add_bar(x=labels, y=fc["forecast_demand"], marker_color=BROWN,
                    customdata=[fmt_date(d) for d in fc["date"]],
                    hovertemplate="%{customdata}<br>Forecast demand: %{y:,.0f} " + unit + "<extra></extra>")
        fig.update_layout(bargap=0.35)
        fig.update_yaxes(title=dict(text=f"Forecast demand ({unit} per day)", font=dict(color=MUTED)),
                         tickformat=",.0f")
        fig.update_xaxes(title=dict(text="Date", font=dict(color=MUTED)))
        st.plotly_chart(fig, config={"displayModeBar": False})
        unmet = fc["unmet"].sum()
        if unmet > 0:
            first = fc.loc[fc["unmet"] > 0, "date"].iloc[0]
            st.warning(f"Projected stockout: at this demand, {choice} runs out on **{fmt_date(first)}**. Projected "
                       f"unmet demand over the week is **{fmt_qty(unmet, unit)}** (no deliveries assumed).")
        with st.expander("Table view"):
            st.dataframe(pd.DataFrame({
                "Date": [fmt_date(d) for d in fc["date"]],
                "Forecast demand": [fmt_qty(v, unit) for v in fc["forecast_demand"]],
                "Usable stock at start": [fmt_qty(v, unit) for v in fc["usable_start"]],
                "Expired": [fmt_qty(v, unit) for v in fc["expired"]],
                "Unmet demand": [fmt_qty(v, unit) for v in fc["unmet"]],
            }), hide_index=True)

# ---------------------------------------------------------------------------
# 6. Limitations
# ---------------------------------------------------------------------------
st.header("Limitations")
st.markdown("""
- **Synthetic data.** All sales, recipes, inventory, supplier, and cost data were generated for this class
  project. They are not real café records.
- **No deliveries are assumed.** Recommended orders are not treated as received. A *simulated stockout* is
  ingredient demand that the stock on hand could not cover. It is recorded as unmet demand, and stock is
  never shown as negative. **Already happened** means approved sales exceeded stock; **projected** means the
  7-day forecast exceeds remaining stock.
- **Forecasting method.** Average daily ingredient demand over the most recent 28 days, scaled by a weekday
  pattern learned from all available sales (weekends are busier). There is no trend or holiday adjustment.
- **Stock rules.** Lots are used first-expiring-first-out, and expired stock is never used. Stock reflects the
  16 Nov 2026 snapshot minus approved sales batches only.
- **Read-only.** This page does not place orders, approve sales batches, or change the database.
""")

if PROBLEMS:
    with st.expander("⚠ Some data could not be read"):
        for p in dict.fromkeys(PROBLEMS):
            st.write(p)
def local_source(u: str) -> str:
    """Local SQLite file shown relative to the project (screenshots must not reveal personal paths)."""
    db = make_url(u).database or ""
    try:
        return f"`sqlite: {Path(db).resolve().relative_to(ROOT).as_posix()}`"
    except (ValueError, OSError):
        return f"`sqlite: {Path(db).name}`"


source = "Cloud MySQL (encrypted connection)" if is_remote(url) else local_source(url)
st.caption(f"Data source: {source} · page loaded {datetime.now():%d %b %Y %H:%M:%S}")
