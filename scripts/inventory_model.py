"""
Deterministic inventory calculations for The Coffee House.

Pure functions, no file I/O. Every number comes from these formulas; nothing
is estimated by an AI. All quantities use the ingredient's own unit (g, ml, each).

Formulas (as_of = the first day not yet covered by approved sales)
------------------------------------------------------------------
consumption(day, ing)  = sum over sales lines of quantity x recipe quantity_per_item
avg_daily_demand       = consumption over the 28 days before as_of / 28
weekday_index[w]       = mean consumption on weekday w / mean of the 7 weekday means
                         (all available sales days; the 7 indices average exactly 1)
forecast(day)          = avg_daily_demand x weekday_index[weekday(day)]
usable_on_hand         = snapshot lots - FEFO consumption of APPROVED sales - expired lots
days_of_inventory      = usable_on_hand / avg_daily_demand
reorder_point (ROP)    = avg_daily_demand x lead_time_days + safety_stock
coverage period        = lead_time_days + 7 (weekly ordering; an order must last one week after it arrives)
effective_usable       = usable_on_hand - stock projected to expire unused within the coverage period
net_requirement        = projected unmet demand in the week after arrival + safety_stock
                         - usable stock left at the end of the coverage period
order quantity         = max(net_requirement, MOQ), rounded UP to whole packs, then reduced
                         (not below MOQ) if it exceeds avg_daily_demand x shelf_life_days
order cost             = order quantity x unit_cost
waste cost             = quantity projected to expire unused x unit_cost

FEFO rules: lots are consumed in order of (expiration_date, received_date, batch_id).
A lot is usable THROUGH its expiration_date; at the start of any later day its
remainder becomes waste and is never used. Demand that cannot be served is
recorded as unmet demand; physical stock never goes below zero. No delivery is
assumed for any order.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd

DEMAND_WINDOW_DAYS = 28
FORECAST_DAYS = 7
REVIEW_PERIOD_DAYS = 7
OVERSTOCK_DAYS = 60
EPS = 1e-9

ORDER_NOW = "Order Now"
MONITOR = "Monitor"
SUFFICIENT = "Sufficient Stock"
OVERSTOCKED = "Overstocked"


# ---------------------------------------------------------------------------
# Demand
# ---------------------------------------------------------------------------
def ingredient_consumption(sales: pd.DataFrame, recipes: pd.DataFrame) -> pd.DataFrame:
    """Sales lines x recipes -> quantity_used per (sale_date, ingredient_id)."""
    if sales.empty:
        return pd.DataFrame(columns=["sale_date", "ingredient_id", "quantity_used"])
    m = sales[["sale_date", "menu_item_id", "quantity"]].merge(
        recipes[["menu_item_id", "ingredient_id", "quantity_per_item"]], on="menu_item_id", how="inner")
    m["quantity_used"] = m["quantity"].astype(float) * m["quantity_per_item"].astype(float)
    return m.groupby(["sale_date", "ingredient_id"], as_index=False)["quantity_used"].sum()


def daily_matrix(consumption: pd.DataFrame, ingredient_ids: list[str], start: date, end: date) -> pd.DataFrame:
    """Rows = every day start..end (inclusive), columns = ingredients, missing = 0."""
    days = [start + timedelta(days=k) for k in range((end - start).days + 1)]
    if consumption.empty:
        return pd.DataFrame(0.0, index=days, columns=ingredient_ids)
    c = consumption.assign(day=consumption["sale_date"].map(lambda s: date.fromisoformat(str(s))))
    piv = c.pivot_table(index="day", columns="ingredient_id", values="quantity_used", aggfunc="sum")
    return piv.reindex(index=days, columns=ingredient_ids).fillna(0.0)


def average_daily_demand(matrix: pd.DataFrame, as_of: date, window: int = DEMAND_WINDOW_DAYS) -> pd.Series:
    days = [as_of - timedelta(days=k) for k in range(window, 0, -1)]
    missing = [d for d in days if d not in matrix.index]
    if missing:
        raise ValueError(f"the {window}-day demand window {days[0]}..{days[-1]} is missing {len(missing)} day(s)")
    return matrix.loc[days].sum() / window


def weekday_index(matrix: pd.DataFrame) -> pd.DataFrame:
    """7 x ingredients. Mean demand per weekday divided by the mean of the 7 weekday means."""
    wd = pd.Index([d.weekday() for d in matrix.index], name="weekday")
    means = matrix.groupby(wd).mean()
    if list(means.index) != list(range(7)):
        raise ValueError("weekday index needs at least one sales day for every weekday")
    overall = means.mean(axis=0)
    return means.div(overall.where(overall > 0), axis=1).fillna(1.0)


def daily_forecast(avg: float, idx: list[float], start: date, days: int) -> list[tuple[date, float]]:
    return [(start + timedelta(days=k), avg * idx[(start + timedelta(days=k)).weekday()]) for k in range(days)]


# ---------------------------------------------------------------------------
# FEFO simulation
# ---------------------------------------------------------------------------
@dataclass
class Lot:
    batch_id: str
    expiration_date: date
    received_date: date
    quantity: float


@dataclass
class DayResult:
    day: date
    usable_start: float
    demand: float
    consumed: float
    expired: float      # expired at the start of this day
    unmet: float
    usable_end: float


@dataclass
class SimResult:
    days: list[DayResult]
    closing_expired: float                     # expired at close_date
    lots: list[Lot]
    remaining: dict[str, float]
    used: dict[str, float]
    wasted: dict[str, float]

    @property
    def total_waste(self) -> float:
        return sum(d.expired for d in self.days) + self.closing_expired

    @property
    def total_unmet(self) -> float:
        return sum(d.unmet for d in self.days)

    @property
    def total_consumed(self) -> float:
        return sum(d.consumed for d in self.days)

    @property
    def remaining_total(self) -> float:
        return sum(self.remaining.values())

    def remaining_lots(self) -> list[Lot]:
        return [Lot(l.batch_id, l.expiration_date, l.received_date, self.remaining[l.batch_id])
                for l in self.lots if self.remaining[l.batch_id] > EPS]


def simulate_fefo(lots: list[Lot], demand: list[tuple[date, float]], close_date: date) -> SimResult:
    """Serve daily demand first-expiring-first-out. close_date = day after the last simulated
    day; lots with expiration_date < close_date that are still left become waste."""
    order = sorted(lots, key=lambda l: (l.expiration_date, l.received_date, l.batch_id))
    remaining = {l.batch_id: float(l.quantity) for l in order}
    used = {l.batch_id: 0.0 for l in order}
    wasted = {l.batch_id: 0.0 for l in order}

    def expire(day: date) -> float:
        out = 0.0
        for l in order:
            if remaining[l.batch_id] > EPS and l.expiration_date < day:
                out += remaining[l.batch_id]
                wasted[l.batch_id] += remaining[l.batch_id]
                remaining[l.batch_id] = 0.0
        return out

    days = []
    for day, need in demand:
        expired = expire(day)
        start = sum(remaining.values())
        served = 0.0
        for l in order:
            if need - served <= EPS:
                break
            take = min(remaining[l.batch_id], need - served)
            if take > 0:
                remaining[l.batch_id] -= take
                used[l.batch_id] += take
                served += take
        days.append(DayResult(day, start, need, served, expired, max(need - served, 0.0),
                              sum(remaining.values())))
    closing = expire(close_date)
    return SimResult(days, closing, order, remaining, used, wasted)


# ---------------------------------------------------------------------------
# Ordering and classification
# ---------------------------------------------------------------------------
def reorder_point(avg: float, lead_time_days: int, safety_stock: float) -> float:
    return avg * lead_time_days + safety_stock


def classify(effective_usable: float, rop: float, forecast_7d: float, avg: float) -> str:
    if effective_usable <= rop + EPS:
        return ORDER_NOW
    if effective_usable <= rop + forecast_7d + EPS:
        return MONITOR
    if (avg <= EPS and effective_usable > EPS) or (avg > EPS and effective_usable / avg > OVERSTOCK_DAYS):
        return OVERSTOCKED
    return SUFFICIENT


def order_quantity(net: float, moq: float, pack: float, avg: float, shelf_life_days: int) -> tuple[float, list[str]]:
    notes = []
    qty = math.ceil(max(net, moq) / pack - EPS) * pack
    cap = avg * shelf_life_days
    if qty > cap + EPS:
        reduced = max(moq, math.floor(cap / pack + EPS) * pack)
        if reduced < qty:
            notes.append(f"reduced from {qty:g} to {reduced:g} so it can be used within the "
                         f"{shelf_life_days}-day shelf life")
            qty = reduced
        if moq > cap + EPS:
            notes.append(f"minimum order {moq:g} exceeds expected use within shelf life ({cap:.0f}); "
                         f"about {moq - cap:.0f} may expire")
    if qty < net - EPS:
        notes.append("covers less than the full requirement; reorder again sooner")
    return float(qty), notes


@dataclass
class IngredientParams:
    ingredient_id: str
    ingredient_name: str
    unit: str
    unit_cost: float
    shelf_life_days: int
    safety_stock: float
    supplier_id: str
    supplier_name: str
    lead_time_days: int
    min_order_qty: float
    pack_size: float


@dataclass
class IngredientAnalysis:
    row: dict
    sim7: SimResult
    sim_cover: SimResult
    forecast: list[tuple[date, float]]
    order: dict | None = None
    expiring: list[dict] = field(default_factory=list)


def analyze_ingredient(p: IngredientParams, lots: list[Lot], avg: float, idx: list[float],
                       as_of: date) -> IngredientAnalysis:
    usable = sum(l.quantity for l in lots)
    horizon7 = as_of + timedelta(days=FORECAST_DAYS)
    f7 = daily_forecast(avg, idx, as_of, FORECAST_DAYS)
    sim7 = simulate_fefo(lots, f7, horizon7)

    cover_days = p.lead_time_days + REVIEW_PERIOD_DAYS
    f_cover = daily_forecast(avg, idx, as_of, cover_days)
    sim_c = simulate_fefo(lots, f_cover, as_of + timedelta(days=cover_days))

    forecast_7d = sum(q for _, q in f7)
    rop = reorder_point(avg, p.lead_time_days, p.safety_stock)
    effective = usable - sim_c.total_waste
    unmet_before = sum(d.unmet for d in sim_c.days[: p.lead_time_days])
    unmet_after = sum(d.unmet for d in sim_c.days[p.lead_time_days:])
    net = unmet_after + p.safety_stock - sim_c.remaining_total
    status = classify(effective, rop, forecast_7d, avg)

    stockout_day = next((d.day for d in sim7.days if d.unmet > EPS), None)
    if unmet_before > EPS:
        shortage = "High"
    elif sim7.total_unmet > EPS:
        shortage = "Medium"
    else:
        shortage = "No risk"
    expiring_lots = [l for l in lots if l.expiration_date < horizon7]
    if sim7.total_waste > EPS:
        exp_risk = "High"
    elif expiring_lots:
        exp_risk = "Watch"
    else:
        exp_risk = "No risk"

    notes, order, qty = [], None, 0.0
    if status == ORDER_NOW:
        qty, notes = order_quantity(net, p.min_order_qty, p.pack_size, avg, p.shelf_life_days)
        order = {
            "ingredient_id": p.ingredient_id, "ingredient_name": p.ingredient_name,
            "supplier_id": p.supplier_id, "supplier_name": p.supplier_name,
            "order_date": as_of.isoformat(),
            "expected_arrival": (as_of + timedelta(days=p.lead_time_days)).isoformat(),
            "order_qty": qty, "unit": p.unit, "pack_size": p.pack_size, "packs": qty / p.pack_size,
            "unit_cost": p.unit_cost, "order_cost": qty * p.unit_cost,
            "reason": f"effective usable {effective:.0f} {p.unit} <= reorder point {rop:.0f} {p.unit}",
            "notes": "; ".join(notes),
        }
    if unmet_before > EPS:
        notes.append(f"about {unmet_before:.0f} {p.unit} of demand cannot be met before a new delivery arrives")

    row = {
        "ingredient_id": p.ingredient_id, "ingredient_name": p.ingredient_name, "unit": p.unit,
        "as_of_date": as_of.isoformat(), "status": status,
        "shortage_risk": shortage, "expiration_risk": exp_risk,
        "usable_on_hand": usable, "avg_daily_demand_28d": avg, "forecast_demand_7d": forecast_7d,
        "days_of_inventory": usable / avg if avg > EPS else None,
        "projected_waste_7d": sim7.total_waste, "projected_waste_cost_7d": sim7.total_waste * p.unit_cost,
        "projected_unmet_7d": sim7.total_unmet,
        "projected_stockout_date": stockout_day.isoformat() if stockout_day else "",
        "lead_time_days": p.lead_time_days, "safety_stock": p.safety_stock, "reorder_point": rop,
        "coverage_days": cover_days, "projected_waste_coverage": sim_c.total_waste,
        "effective_usable": effective,
        "effective_days_of_inventory": effective / avg if avg > EPS else None,
        "unmet_before_arrival": unmet_before, "net_requirement": net,
        "recommended_order_qty": qty, "order_cost": qty * p.unit_cost,
        "supplier_id": p.supplier_id, "notes": "; ".join(notes),
    }
    expiring = [{
        "basis": "projected (next 7 days)", "ingredient_id": p.ingredient_id,
        "ingredient_name": p.ingredient_name, "batch_id": l.batch_id, "unit": p.unit,
        "expiration_date": l.expiration_date.isoformat(),
        "days_until_expiry": (l.expiration_date - as_of).days,
        "quantity_at_as_of": l.quantity, "used_before_expiry": sim7.used[l.batch_id],
        "waste_qty": sim7.wasted[l.batch_id], "waste_cost": sim7.wasted[l.batch_id] * p.unit_cost,
    } for l in expiring_lots]
    return IngredientAnalysis(row, sim7, sim_c, f7, order, expiring)
