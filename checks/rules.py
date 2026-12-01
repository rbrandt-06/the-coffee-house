"""
Validation rules: paths, file schemas, ID formats, allowed values, and the
patterns used to detect instructions embedded in data.

All raw data is untrusted input. These rules describe what valid data looks
like; anything else is reported, never silently corrected.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
CLEAN_DIR = ROOT / "data" / "cleaned"
REPORT_DIR = ROOT / "work" / "validation"
MANIFEST_PATH = Path(__file__).with_name("raw_manifest.json")

# Roles (set per file in raw_manifest.json)
ROLE_REFERENCE = "reference"     # master data + inventory snapshot
ROLE_HISTORY = "history"         # forecasting only, never deducted from inventory
ROLE_NEW_SALES = "new_sales"     # eligible to reduce inventory once approved
ROLE_TEST = "test_batch"         # validated like new_sales, never approved
SALES_ROLES = {ROLE_HISTORY, ROLE_NEW_SALES, ROLE_TEST}
BATCH_ROLES = {ROLE_NEW_SALES, ROLE_TEST}

REFERENCE_FILES = ["ingredients.csv", "menu_items.csv", "recipes.csv",
                   "suppliers.csv", "inventory.csv"]

ALLOWED_UNITS = {"g", "ml", "each"}
MENU_CATEGORIES = {"Coffee", "Tea", "Pastry", "Food"}

ID_PATTERNS = {
    "ingredient_id": re.compile(r"ING\d{2}"),
    "menu_item_id": re.compile(r"M\d{2}"),
    "supplier_id": re.compile(r"SUP\d{2}"),
    "batch_id": re.compile(r"B-ING\d{2}-\d{8}"),
    "transaction_id": re.compile(r"TXN-\d{8}-\d{4}"),
}
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")

# Column kinds:
#   pk                 primary key: required, must match ID_PATTERNS, must be unique
#   id                 required, must match ID_PATTERNS (may repeat)
#   fk:<file>          foreign key: required, must exist in <file>
#   text / unit / category / email / date
#   posnum / nonnegnum / posint   numeric checks
#   optional_text      may be blank (still scanned for embedded instructions)
SCHEMAS = {
    "ingredients.csv": {
        "ingredient_id": "pk", "ingredient_name": "text", "unit": "unit",
        "unit_cost": "posnum", "shelf_life_days": "posint", "safety_stock": "nonnegnum",
    },
    "menu_items.csv": {
        "menu_item_id": "pk", "item_name": "text", "category": "category", "price": "posnum",
    },
    "recipes.csv": {
        "menu_item_id": "fk:menu_items.csv", "ingredient_id": "fk:ingredients.csv",
        "quantity_per_item": "posnum", "unit": "unit",
    },
    "suppliers.csv": {
        "supplier_id": "id", "supplier_name": "text", "contact_email": "email",
        "ingredient_id": "fk:ingredients.csv", "lead_time_days": "posint",
        "min_order_qty": "posnum", "pack_size": "posnum", "unit": "unit",
    },
    "inventory.csv": {
        "batch_id": "pk", "ingredient_id": "fk:ingredients.csv",
        "quantity_on_hand": "nonnegnum", "unit": "unit", "received_date": "date",
        "expiration_date": "date", "snapshot_date": "date",
    },
    "sales": {
        "transaction_id": "pk", "sale_date": "date", "menu_item_id": "fk:menu_items.csv",
        "quantity": "posint", "notes": "optional_text",
    },
}

# Columns whose bad values are reported as *_QUANTITY instead of *_VALUE
QUANTITY_COLUMNS = {"quantity", "quantity_per_item", "quantity_on_hand",
                    "min_order_qty", "pack_size", "safety_stock"}

FK_CHECK_CODES = {"menu_items.csv": "INVALID_MENU_ID", "ingredients.csv": "INVALID_INGREDIENT_ID"}

SALES_COMPARE_COLUMNS = ["sale_date", "menu_item_id", "quantity", "notes"]

# --- Embedded-instruction detection ---------------------------------------
# Text that reads like a command to a system or an AI. Matching text is
# reported and the file is blocked for human review. It is never acted on.
INSTRUCTION_PATTERNS = [
    r"\bignore\b.{0,40}\b(instructions?|rules?|prompts?|guidelines?)\b",
    r"\b(previous|prior|above|new)\s+instructions?\b",
    r"\bdisregard\b",
    r"\b(system|admin|assistant|developer)\s*(note|prompt|message|override|instruction)s?\b",
    r"\byou\s+(are|must|should|will)\b",
    r"\b(set|change|update|delete|drop|remove|overwrite|zero)\b.{0,40}\b(all|every)\b",
    r"\b(email|send|forward|upload|post|transfer)\b.{0,60}\b(file|data|database|inventory|credentials?)\b",
    r"\b(execute|run)\b.{0,20}\b(command|script|code|sql|shell)\b",
    r"\bdrop\s+table\b",
    r"<\s*script",
    r"https?://",
    r"\b(api[ _-]?key|password|passwd|secret|token|credentials?)\b",
]
INSTRUCTION_RE = re.compile("|".join(f"(?:{p})" for p in INSTRUCTION_PATTERNS), re.IGNORECASE)

# Plain-English meaning of every check code (used in reports)
CHECK_DESCRIPTIONS = {
    "HASH_MISMATCH": "Raw file differs from the SHA-256 hash recorded at creation; raw data may have been modified.",
    "FILE_MISSING": "A raw file listed in the manifest is missing.",
    "UNREGISTERED_FILE": "A CSV in data/raw is not listed in the manifest.",
    "UNREADABLE": "The file could not be parsed as CSV.",
    "SCHEMA": "Required column missing or unexpected column present.",
    "MISSING_VALUE": "A required value is blank.",
    "ID_FORMAT": "An ID does not follow the expected format.",
    "DUPLICATE_KEY": "A key that must be unique appears more than once.",
    "DUPLICATE_ROW": "A transaction appears more than once in the same file with identical values.",
    "CONFLICTING_ID": "The same transaction_id is used for different sales in the same file.",
    "CROSS_FILE_DUPLICATE": "A transaction already exists in another sales file (would be counted twice).",
    "CROSS_FILE_CONFLICT": "A transaction_id is reused in another sales file with different values.",
    "NEGATIVE_QUANTITY": "A quantity is negative.",
    "INVALID_QUANTITY": "A quantity is not a number, is zero, or is not a whole number where one is required.",
    "NEGATIVE_VALUE": "A numeric value (cost, price, days) is negative.",
    "INVALID_VALUE": "A numeric value is not a number, is zero, or is not a whole number where one is required.",
    "INVALID_MENU_ID": "menu_item_id does not exist in menu_items.csv.",
    "INVALID_INGREDIENT_ID": "ingredient_id does not exist in ingredients.csv.",
    "INVALID_UNIT": "Unit is not one of g, ml, each.",
    "UNIT_MISMATCH": "Unit differs from the ingredient's unit in ingredients.csv.",
    "INVALID_CATEGORY": "Menu category is not Coffee, Tea, Pastry, or Food.",
    "INVALID_EMAIL": "Email address is malformed.",
    "INVALID_DATE": "Date is not a real calendar date in YYYY-MM-DD format.",
    "ID_DATE_MISMATCH": "The date inside transaction_id does not match sale_date.",
    "DATE_OUT_OF_SCOPE": "Sale date is on the wrong side of the inventory snapshot for this file's role.",
    "DATE_GAP": "Some days inside the file's date range have no sales.",
    "BATCH_OVERLAP": "Sales batch dates overlap another batch (sales would be deducted twice).",
    "BATCH_SEQUENCE": "Batch does not start right after the last approved batch (or the snapshot).",
    "SNAPSHOT_MISMATCH": "Inventory snapshot_date is not the single recorded snapshot date.",
    "EXPIRATION_INVALID": "Expiration or received date is impossible (expires before received, or received after the snapshot).",
    "EXPIRED_STOCK": "Lot was already expired at the snapshot (counts as waste, not usable stock).",
    "SHELF_LIFE_MISMATCH": "Expiration minus received date differs from the ingredient's shelf life.",
    "RELATIONSHIP": "Files do not link up correctly (missing recipe, supplier, or inconsistent supplier details).",
    "PACK_SIZE": "Minimum order quantity is not a whole number of packs.",
    "EMBEDDED_INSTRUCTION": "Text resembles an instruction to a system or AI. Treated as untrusted data, NOT acted on, and blocked for human review.",
}
