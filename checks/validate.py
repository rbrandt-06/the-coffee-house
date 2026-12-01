"""
Validation engine for The Coffee House raw data.

Every raw file is treated as untrusted input. Problems are reported as
Issue records (file, CSV line, column, value, plain-English explanation) and
are never silently corrected or dropped. Any ERROR fails its file; a failed
file must not reach data/cleaned/.

Entry point: validate_all(settings) -> {file name: FileResult}
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from checks import rules as R

ERROR = "ERROR"
WARNING = "WARNING"

LEDGER_NAME = "approved_batches.csv"
LEDGER_COLUMNS = ["batch_file", "sha256", "rows", "first_date", "last_date", "approved_at"]
BATCH_SUBDIR = "new_sales"
NUMERIC_KINDS = {"posnum", "nonnegnum", "posint"}


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------
@dataclass
class Issue:
    file: str
    check: str
    severity: str
    message: str
    line: int | None = None        # CSV line number (header = line 1)
    column: str | None = None
    value: str | None = None       # offending value, truncated; untrusted text
    record_id: str | None = None   # primary key of the row, when available


@dataclass
class FileResult:
    file: str
    role: str
    rows: int | None = None
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == ERROR]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == WARNING]

    @property
    def status(self) -> str:
        return "FAIL" if self.errors else "PASS"

    def to_dict(self) -> dict:
        return {
            "file": self.file, "role": self.role, "rows": self.rows, "status": self.status,
            "error_count": len(self.errors), "warning_count": len(self.warnings),
            "issues": [asdict(i) for i in self.issues],
        }


@dataclass
class Settings:
    raw_dir: Path = R.RAW_DIR
    clean_dir: Path = R.CLEAN_DIR
    manifest_path: Path = R.MANIFEST_PATH
    report_dir: Path = R.REPORT_DIR

    def load_manifest(self) -> dict:
        return json.loads(Path(self.manifest_path).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_csv_untrusted(path: Path) -> pd.DataFrame:
    """Read every cell as plain text. Blanks stay '' (no NaN, no type guessing)."""
    return pd.read_csv(path, dtype=str, keep_default_na=False, na_filter=False,
                       encoding="utf-8")


def parse_date(value: str) -> date | None:
    if len(value) != 10 or value[4] != "-" or value[7] != "-":
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def parse_num(value: str) -> float | None:
    v = value.strip()
    if not v or v != value:
        return None
    body = v[1:] if v.startswith("-") else v
    parts = body.split(".")
    if len(parts) > 2 or not all(p.isdigit() for p in parts) or not parts[0]:
        return None
    return float(v)


def short(value, n: int = 80) -> str:
    v = str(value).replace("\r", " ").replace("\n", " ")
    return v if len(v) <= n else v[: n - 3] + "..."


def _pk_column(schema: dict) -> str | None:
    return next((c for c, k in schema.items() if k == "pk"), None)


def _record_ids(df: pd.DataFrame, schema: dict) -> list[str | None]:
    pk = _pk_column(schema)
    if pk and pk in df.columns:
        return [v if v.strip() else None for v in df[pk].tolist()]
    return [None] * len(df)


# ---------------------------------------------------------------------------
# Generic checks
# ---------------------------------------------------------------------------
def check_columns(df: pd.DataFrame, file: str, schema: dict) -> list[Issue]:
    issues = []
    for c in schema:
        if c not in df.columns:
            issues.append(Issue(file, "SCHEMA", ERROR, f"required column '{c}' is missing"))
    for c in df.columns:
        if c not in schema:
            issues.append(Issue(file, "SCHEMA", ERROR, f"unexpected column '{short(c, 40)}'"))
    return issues


def check_fields(df: pd.DataFrame, file: str, schema: dict) -> list[Issue]:
    """Required values, ID formats, allowed values, dates, and numeric ranges."""
    issues: list[Issue] = []
    rids = _record_ids(df, schema)
    for col, kind in schema.items():
        if col not in df.columns or kind == "optional_text":
            continue
        label = "QUANTITY" if col in R.QUANTITY_COLUMNS else "VALUE"
        for i, v in enumerate(df[col].tolist()):
            def add(code: str, msg: str) -> None:
                issues.append(Issue(file, code, ERROR, msg, i + 2, col, short(v), rids[i]))

            if v.strip() == "":
                add("MISSING_VALUE", f"required value '{col}' is blank")
                continue
            if kind in ("pk", "id"):
                pat = R.ID_PATTERNS.get(col)
                if pat and not pat.fullmatch(v):
                    add("ID_FORMAT", f"{col} '{short(v)}' does not match the expected format {pat.pattern}")
            elif kind == "unit":
                if v not in R.ALLOWED_UNITS:
                    add("INVALID_UNIT", f"unit '{short(v)}' is not one of {sorted(R.ALLOWED_UNITS)}")
            elif kind == "category":
                if v not in R.MENU_CATEGORIES:
                    add("INVALID_CATEGORY", f"category '{short(v)}' is not one of {sorted(R.MENU_CATEGORIES)}")
            elif kind == "email":
                if not R.EMAIL_PATTERN.fullmatch(v):
                    add("INVALID_EMAIL", f"'{short(v)}' is not a valid email address")
            elif kind == "date":
                if parse_date(v) is None:
                    add("INVALID_DATE", f"{col} '{short(v)}' is not a valid YYYY-MM-DD calendar date")
            elif kind in NUMERIC_KINDS:
                n = parse_num(v)
                if n is None:
                    add(f"INVALID_{label}", f"{col} '{short(v)}' is not a number")
                elif n < 0:
                    add(f"NEGATIVE_{label}", f"{col} is negative ({v}); it must be "
                        + ("zero or more" if kind == "nonnegnum" else "greater than zero"))
                elif n == 0 and kind != "nonnegnum":
                    add(f"INVALID_{label}", f"{col} is zero; it must be greater than zero")
                elif kind == "posint" and n != int(n):
                    add(f"INVALID_{label}", f"{col} must be a whole number (got {v})")
    return issues


def check_unique(df: pd.DataFrame, file: str, cols: list[str], rids: list) -> list[Issue]:
    issues, first = [], {}
    for i, key in enumerate(zip(*(df[c].tolist() for c in cols))):
        if any(k.strip() == "" for k in key):
            continue
        key_str = "/".join(key)
        if key in first:
            issues.append(Issue(file, "DUPLICATE_KEY", ERROR,
                                f"{'/'.join(cols)} '{short(key_str)}' is duplicated (first seen on line {first[key]})",
                                i + 2, ",".join(cols), short(key_str), rids[i]))
        else:
            first[key] = i + 2
    return issues


def check_fk(df: pd.DataFrame, file: str, col: str, valid: set, target: str, rids: list) -> list[Issue]:
    code = R.FK_CHECK_CODES[target]
    issues = []
    for i, v in enumerate(df[col].tolist()):
        if v.strip() and v not in valid:
            issues.append(Issue(file, code, ERROR, f"{col} '{short(v)}' does not exist in {target}",
                                i + 2, col, short(v), rids[i]))
    return issues


def check_units(df: pd.DataFrame, file: str, ing_units: dict, rids: list) -> list[Issue]:
    issues = []
    for i, (ing, unit) in enumerate(zip(df["ingredient_id"].tolist(), df["unit"].tolist())):
        if ing in ing_units and unit in R.ALLOWED_UNITS and unit != ing_units[ing]:
            issues.append(Issue(file, "UNIT_MISMATCH", ERROR,
                                f"unit '{unit}' for {ing} does not match ingredients.csv unit '{ing_units[ing]}'",
                                i + 2, "unit", unit, rids[i]))
    return issues


def scan_instructions(df: pd.DataFrame, file: str) -> list[Issue]:
    """Flag text that reads like a command. It is reported, never acted on."""
    issues = []
    rid_col = next((c for c in df.columns if c in R.ID_PATTERNS), None)
    rids = df[rid_col].tolist() if rid_col else [None] * len(df)
    for col in df.columns:
        values = df[col].tolist()
        flagged = {v for v in set(values) if v.strip() and R.INSTRUCTION_RE.search(v)}
        for i, v in enumerate(values):
            if v in flagged:
                issues.append(Issue(
                    file, "EMBEDDED_INSTRUCTION", ERROR,
                    f"'{col}' contains text that reads like an instruction to a system or AI. "
                    "It was treated as untrusted data and NOT acted on. The file is blocked until a person reviews it.",
                    i + 2, col, short(v, 160), rids[i] or None))
    return issues


# ---------------------------------------------------------------------------
# Integrity (raw data unchanged since creation)
# ---------------------------------------------------------------------------
def check_integrity(settings: Settings, manifest: dict) -> dict[str, list[Issue]]:
    out: dict[str, list[Issue]] = {}
    for name, meta in manifest["files"].items():
        path = Path(settings.raw_dir) / name
        issues = []
        if not path.exists():
            issues.append(Issue(name, "FILE_MISSING", ERROR, f"data/raw/{name} was not found"))
        else:
            actual = sha256_file(path)
            if actual != meta["sha256"]:
                issues.append(Issue(
                    name, "HASH_MISMATCH", ERROR,
                    f"SHA-256 is {actual[:16]}..., but {meta['sha256'][:16]}... was recorded at creation. "
                    "The raw file has been modified; raw data must never change."))
        out[name] = issues
    for path in sorted(Path(settings.raw_dir).glob("*.csv")):
        if path.name not in manifest["files"]:
            out[path.name] = [Issue(path.name, "UNREGISTERED_FILE", WARNING,
                                    "this CSV is in data/raw but not in checks/raw_manifest.json, so it was not validated")]
    return out


# ---------------------------------------------------------------------------
# Reference files
# ---------------------------------------------------------------------------
def validate_reference(frames: dict[str, pd.DataFrame], snapshot: date) -> tuple[dict, dict]:
    out: dict[str, list[Issue]] = {f: [] for f in R.REFERENCE_FILES}
    usable: dict[str, pd.DataFrame] = {}
    for f in R.REFERENCE_FILES:
        if f not in frames:
            continue
        col_issues = check_columns(frames[f], f, R.SCHEMAS[f])
        out[f] += col_issues
        if not any(i.severity == ERROR for i in col_issues):
            usable[f] = frames[f]
            out[f] += check_fields(frames[f], f, R.SCHEMAS[f])

    lookups: dict = {"menu_ids": None, "ingredient_ids": None}
    ing = usable.get("ingredients.csv")
    menu = usable.get("menu_items.csv")
    ing_units, shelf = {}, {}
    if ing is not None:
        rids = _record_ids(ing, R.SCHEMAS["ingredients.csv"])
        out["ingredients.csv"] += check_unique(ing, "ingredients.csv", ["ingredient_id"], rids)
        ing_units = dict(zip(ing["ingredient_id"], ing["unit"]))
        shelf = {k: parse_num(v) for k, v in zip(ing["ingredient_id"], ing["shelf_life_days"])}
        lookups["ingredient_ids"] = set(ing["ingredient_id"]) - {""}
    if menu is not None:
        rids = _record_ids(menu, R.SCHEMAS["menu_items.csv"])
        out["menu_items.csv"] += check_unique(menu, "menu_items.csv", ["menu_item_id"], rids)
        lookups["menu_ids"] = set(menu["menu_item_id"]) - {""}
    ing_ids, menu_ids = lookups["ingredient_ids"], lookups["menu_ids"]

    # recipes
    rec = usable.get("recipes.csv")
    if rec is not None:
        f, rids = "recipes.csv", [None] * len(rec)
        if menu_ids is not None:
            out[f] += check_fk(rec, f, "menu_item_id", menu_ids, "menu_items.csv", rids)
            for m in sorted(menu_ids - set(rec["menu_item_id"])):
                out[f].append(Issue(f, "RELATIONSHIP", ERROR,
                                    f"menu item {m} has no recipe lines, so its ingredient usage cannot be computed",
                                    record_id=m))
        if ing_ids is not None:
            out[f] += check_fk(rec, f, "ingredient_id", ing_ids, "ingredients.csv", rids)
            out[f] += check_units(rec, f, ing_units, rids)
            for g in sorted(ing_ids - set(rec["ingredient_id"])):
                out[f].append(Issue(f, "RELATIONSHIP", WARNING,
                                    f"ingredient {g} is not used by any recipe", record_id=g))
        out[f] += check_unique(rec, f, ["menu_item_id", "ingredient_id"], rids)

    # suppliers
    sup = usable.get("suppliers.csv")
    if sup is not None:
        f = "suppliers.csv"
        rids = sup["supplier_id"].tolist()
        if ing_ids is not None:
            out[f] += check_fk(sup, f, "ingredient_id", ing_ids, "ingredients.csv", rids)
            out[f] += check_units(sup, f, ing_units, rids)
            counts = sup["ingredient_id"].value_counts()
            for g in sorted(ing_ids):
                n = int(counts.get(g, 0))
                if n != 1:
                    out[f].append(Issue(f, "RELATIONSHIP", ERROR,
                                        f"ingredient {g} has {n} supplier lines; exactly 1 is required",
                                        record_id=g))
        for sid, grp in sup.groupby("supplier_id"):
            if sid.strip() and (grp["supplier_name"].nunique() > 1 or grp["contact_email"].nunique() > 1):
                out[f].append(Issue(f, "RELATIONSHIP", ERROR,
                                    f"supplier {sid} has inconsistent names or emails across its lines",
                                    record_id=sid))
        for i, (moq, pack) in enumerate(zip(sup["min_order_qty"], sup["pack_size"])):
            a, b = parse_num(moq), parse_num(pack)
            if a and b and b > 0 and (a / b) != int(a / b):
                out[f].append(Issue(f, "PACK_SIZE", WARNING,
                                    f"min_order_qty {moq} is not a whole number of packs of {pack}",
                                    i + 2, "min_order_qty", moq, rids[i]))

    # inventory
    inv = usable.get("inventory.csv")
    if inv is not None:
        f = "inventory.csv"
        rids = _record_ids(inv, R.SCHEMAS[f])
        out[f] += check_unique(inv, f, ["batch_id"], rids)
        if ing_ids is not None:
            out[f] += check_fk(inv, f, "ingredient_id", ing_ids, "ingredients.csv", rids)
            out[f] += check_units(inv, f, ing_units, rids)
            for g in sorted(ing_ids - set(inv["ingredient_id"])):
                out[f].append(Issue(f, "RELATIONSHIP", WARNING,
                                    f"ingredient {g} has no inventory lots (treated as zero stock)", record_id=g))
        for i, row in enumerate(inv.itertuples(index=False)):
            line, rid = i + 2, rids[i]
            rd, ed, sd = (parse_date(row.received_date), parse_date(row.expiration_date),
                          parse_date(row.snapshot_date))
            if sd and sd != snapshot:
                out[f].append(Issue(f, "SNAPSHOT_MISMATCH", ERROR,
                                    f"snapshot_date {sd} differs from the recorded snapshot {snapshot}",
                                    line, "snapshot_date", row.snapshot_date, rid))
            if rd and rd > snapshot:
                out[f].append(Issue(f, "EXPIRATION_INVALID", ERROR,
                                    f"received_date {rd} is after the snapshot {snapshot}; stock cannot be counted before it arrives",
                                    line, "received_date", row.received_date, rid))
            if rd and ed and ed <= rd:
                out[f].append(Issue(f, "EXPIRATION_INVALID", ERROR,
                                    f"expiration_date {ed} is on or before received_date {rd}",
                                    line, "expiration_date", row.expiration_date, rid))
            elif ed and ed < snapshot:
                out[f].append(Issue(f, "EXPIRED_STOCK", WARNING,
                                    f"lot expired on {ed}, before the snapshot; it is waste, not usable stock",
                                    line, "expiration_date", row.expiration_date, rid))
            sl = shelf.get(row.ingredient_id)
            if rd and ed and sl and (ed - rd).days != int(sl):
                out[f].append(Issue(f, "SHELF_LIFE_MISMATCH", WARNING,
                                    f"expiration - received = {(ed - rd).days} days, but shelf life is {int(sl)} days",
                                    line, "expiration_date", row.expiration_date, rid))
    return out, lookups


# ---------------------------------------------------------------------------
# Sales files
# ---------------------------------------------------------------------------
def check_sales_duplicates(df: pd.DataFrame, file: str) -> list[Issue]:
    cols = ["transaction_id"] + R.SALES_COMPARE_COLUMNS
    issues, first_by_id, blank_rows = [], {}, {}
    for i, row in enumerate(zip(*(df[c].tolist() for c in cols))):
        line, tid = i + 2, row[0]
        if tid.strip() == "":
            if row in blank_rows:
                issues.append(Issue(file, "DUPLICATE_ROW", ERROR,
                                    f"exact duplicate of line {blank_rows[row]}", line, "transaction_id", ""))
            else:
                blank_rows[row] = line
            continue
        if tid not in first_by_id:
            first_by_id[tid] = (line, row)
            continue
        fline, frow = first_by_id[tid]
        if row == frow:
            issues.append(Issue(file, "DUPLICATE_ROW", ERROR,
                                f"exact duplicate of line {fline}; keeping both would count quantity {row[3]} twice",
                                line, "transaction_id", tid, tid))
        else:
            diffs = "; ".join(f"{c} '{short(a, 30)}' vs '{short(b, 30)}'"
                              for c, a, b in zip(cols[1:], frow[1:], row[1:]) if a != b)
            issues.append(Issue(file, "CONFLICTING_ID", ERROR,
                                f"transaction_id is also used on line {fline} with different values ({diffs}); "
                                "it is impossible to tell which sale is correct",
                                line, "transaction_id", tid, tid))
    return issues


def check_cross_file(df: pd.DataFrame, file: str, others: list[tuple]) -> list[Issue]:
    cols = R.SALES_COMPARE_COLUMNS
    cand_ids = set(df["transaction_id"]) - {""}
    issues = []
    for label, odf, _kind in others:
        if "transaction_id" not in odf.columns:
            continue
        common = cand_ids & set(odf["transaction_id"])
        if not common:
            continue
        ocols = [odf[c].tolist() if c in odf.columns else [""] * len(odf) for c in cols]
        index = {}
        for j, (tid, *vals) in enumerate(zip(odf["transaction_id"].tolist(), *ocols)):
            if tid in common and tid not in index:
                index[tid] = (j + 2, tuple(vals))
        for i, (tid, *vals) in enumerate(zip(df["transaction_id"].tolist(), *(df[c].tolist() for c in cols))):
            if tid not in index:
                continue
            oline, ovals = index[tid]
            if tuple(vals) == ovals:
                issues.append(Issue(file, "CROSS_FILE_DUPLICATE", ERROR,
                                    f"transaction already exists in {label} (line {oline}); it would be counted twice",
                                    i + 2, "transaction_id", tid, tid))
            else:
                issues.append(Issue(file, "CROSS_FILE_CONFLICT", ERROR,
                                    f"transaction_id is used in {label} (line {oline}) for a different sale",
                                    i + 2, "transaction_id", tid, tid))
    return issues


def validate_sales(df: pd.DataFrame, file: str, role: str, lookups: dict,
                   snapshot: date, others: list[tuple]) -> list[Issue]:
    schema = R.SCHEMAS["sales"]
    issues = check_columns(df, file, schema)
    if any(i.severity == ERROR for i in issues):
        return issues
    issues += check_fields(df, file, schema)
    rids = _record_ids(df, schema)
    if lookups.get("menu_ids") is not None:
        issues += check_fk(df, file, "menu_item_id", lookups["menu_ids"], "menu_items.csv", rids)

    tids = df["transaction_id"].tolist()
    dates = [parse_date(v) for v in df["sale_date"].tolist()]
    for i, (tid, d) in enumerate(zip(tids, dates)):
        if d is None:
            continue
        if R.ID_PATTERNS["transaction_id"].fullmatch(tid) and tid[4:12] != d.strftime("%Y%m%d"):
            issues.append(Issue(file, "ID_DATE_MISMATCH", ERROR,
                                f"transaction_id date {tid[4:12]} does not match sale_date {d}",
                                i + 2, "sale_date", d.isoformat(), tid))
        # Snapshot rule: history = forecasting only (before snapshot);
        # batches = deductible (on or after snapshot).
        if role == R.ROLE_HISTORY and d >= snapshot:
            issues.append(Issue(file, "DATE_OUT_OF_SCOPE", ERROR,
                                f"sales_history is forecasting-only and must end before the inventory snapshot "
                                f"({snapshot}); a sale on {d} belongs in a new-sales batch",
                                i + 2, "sale_date", d.isoformat(), rids[i]))
        elif role in R.BATCH_ROLES and d < snapshot:
            issues.append(Issue(file, "DATE_OUT_OF_SCOPE", ERROR,
                                f"sale on {d} is before the inventory snapshot ({snapshot}); the snapshot already "
                                "reflects it, so deducting it again would count it twice",
                                i + 2, "sale_date", d.isoformat(), rids[i]))

    valid_dates = sorted({d for d in dates if d})
    if valid_dates:
        span = (valid_dates[-1] - valid_dates[0]).days + 1
        all_days = {valid_dates[0] + timedelta(days=k) for k in range(span)}
        missing = sorted(all_days - set(valid_dates))
        if missing:
            listed = ", ".join(m.isoformat() for m in missing[:10]) + (" ..." if len(missing) > 10 else "")
            issues.append(Issue(file, "DATE_GAP", WARNING,
                                f"{len(missing)} day(s) with no sales inside {valid_dates[0]}..{valid_dates[-1]}: {listed}"))

    issues += check_sales_duplicates(df, file)
    issues += check_cross_file(df, file, others)

    if role in R.BATCH_ROLES and valid_dates:
        lo, hi = valid_dates[0], valid_dates[-1]
        for label, odf, kind in others:
            if kind != "batch" or "sale_date" not in odf.columns:
                continue
            od = [x for x in (parse_date(v) for v in odf["sale_date"].tolist()) if x]
            if od and lo <= max(od) and min(od) <= hi:
                issues.append(Issue(file, "BATCH_OVERLAP", ERROR,
                                    f"dates {lo}..{hi} overlap {label} ({min(od)}..{max(od)}); "
                                    "the same days would be deducted from inventory twice"))
    return issues


# ---------------------------------------------------------------------------
# Approved batches (data/cleaned)
# ---------------------------------------------------------------------------
def load_ledger(settings: Settings) -> pd.DataFrame:
    path = Path(settings.clean_dir) / LEDGER_NAME
    if not path.exists():
        return pd.DataFrame(columns=LEDGER_COLUMNS)
    return read_csv_untrusted(path)


def load_approved_batches(settings: Settings) -> dict[str, pd.DataFrame]:
    out = {}
    for name in load_ledger(settings)["batch_file"].tolist():
        path = Path(settings.clean_dir) / BATCH_SUBDIR / name
        if not path.exists():
            raise RuntimeError(f"{LEDGER_NAME} lists {name}, but {path} is missing; cleaned data is inconsistent")
        out[name] = read_csv_untrusted(path)
    return out


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def validate_all(settings: Settings | None = None, only: list[str] | None = None) -> dict[str, FileResult]:
    """Validate every raw file in the manifest (cross-file checks need all of them)."""
    settings = settings or Settings()
    manifest = settings.load_manifest()
    snapshot = date.fromisoformat(manifest["snapshot_date"])
    roles = {n: m["role"] for n, m in manifest["files"].items()}

    integrity = check_integrity(settings, manifest)
    results: dict[str, FileResult] = {}
    frames: dict[str, pd.DataFrame] = {}
    for name, role in roles.items():
        res = FileResult(name, role, issues=list(integrity.get(name, [])))
        path = Path(settings.raw_dir) / name
        if path.exists():
            try:
                frames[name] = read_csv_untrusted(path)
                res.rows = len(frames[name])
            except Exception as exc:  # malformed CSV
                res.issues.append(Issue(name, "UNREADABLE", ERROR, f"could not be parsed as CSV ({type(exc).__name__})"))
        results[name] = res
    for name, iss in integrity.items():
        if name not in results:
            results[name] = FileResult(name, "unregistered", issues=iss)

    ref_issues, lookups = validate_reference(frames, snapshot)
    for name, iss in ref_issues.items():
        if name in results:
            results[name].issues += iss

    approved = load_approved_batches(settings)
    sales = [n for n in roles if roles[n] in R.SALES_ROLES and n in frames]
    for name in sales:
        others = [(o, frames[o], "history" if roles[o] == R.ROLE_HISTORY else "batch")
                  for o in sales if o != name and roles[o] in (R.ROLE_HISTORY, R.ROLE_NEW_SALES)]
        others += [(f"approved batch data/cleaned/{BATCH_SUBDIR}/{a}", adf, "batch")
                   for a, adf in approved.items() if a != name]
        results[name].issues += validate_sales(frames[name], name, roles[name], lookups, snapshot, others)

    for name, df in frames.items():
        results[name].issues += scan_instructions(df, name)

    if only:
        unknown = set(only) - set(results)
        if unknown:
            raise ValueError(f"not in checks/raw_manifest.json: {sorted(unknown)}")
        results = {k: v for k, v in results.items() if k in only}
    return results
