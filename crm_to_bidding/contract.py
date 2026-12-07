"""Data contract: load it, validate CSV files against it, render it as Markdown.

The contract lives in docs/data_contract.toml. It is the single description of
every input table: columns, types, allowed values and how tables link.

    python -m crm_to_bidding.contract check   # validate data/synthetic against the contract
    python -m crm_to_bidding.contract docs    # rewrite docs/data_contract.md

Standard library only.
"""

from __future__ import annotations

import csv
import re
import sys
import tomllib
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "docs" / "data_contract.toml"
CONTRACT_MD = ROOT / "docs" / "data_contract.md"
DATA_DIR = ROOT / "data" / "synthetic"

DATE_FORMAT = "%Y-%m-%d"
DATETIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
TYPES = ("string", "integer", "number", "date", "datetime")
MAX_ERRORS_PER_TABLE = 20


def load_contract(path: Path = CONTRACT) -> dict:
    with path.open("rb") as f:
        contract = tomllib.load(f)
    for name, table in contract["tables"].items():
        for column in table["columns"]:
            if column["type"] not in TYPES:
                raise ValueError(f"{name}.{column['name']}: unknown type {column['type']}")
    return contract


def _check_value(value: str, column: dict) -> str | None:
    """Return a description of what is wrong with the value, or None."""
    kind = column["type"]
    try:
        if kind == "integer":
            number = int(value)
        elif kind == "number":
            number = float(value)
        elif kind == "date":
            datetime.strptime(value, DATE_FORMAT)
        elif kind == "datetime":
            datetime.strptime(value, DATETIME_FORMAT)
    except ValueError:
        return f"is not a valid {kind}"
    if kind in ("integer", "number"):
        if "min" in column and number < column["min"]:
            return f"is below the minimum {column['min']}"
        if "max" in column and number > column["max"]:
            return f"is above the maximum {column['max']}"
    if "enum" in column and value not in column["enum"]:
        return f"is not one of {', '.join(column['enum'])}"
    if "pattern" in column and not re.fullmatch(column["pattern"], value):
        return f"does not match the pattern {column['pattern']}"
    return None


def validate(data_dir: Path = DATA_DIR, contract: dict | None = None) -> list[str]:
    """Check every table in the contract. Returns a list of readable errors."""
    contract = contract or load_contract()
    errors: list[str] = []
    rows_by_table: dict[str, list[dict]] = {}

    for name, table in contract["tables"].items():
        path = Path(data_dir) / table["file"]
        table_errors: list[str] = []
        if not path.exists():
            if not table.get("optional"):
                errors.append(f"{table['file']}: file is missing")
            continue
        with path.open(encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            header = reader.fieldnames or []
            rows = list(reader)
        rows_by_table[name] = rows
        # A column marked optional may be left out of the file altogether.
        expected = [
            c["name"] for c in table["columns"] if not c.get("optional") or c["name"] in header
        ]
        if header != expected:
            missing = [c for c in expected if c not in header]
            extra = [c for c in header if c not in expected]
            detail = []
            if missing:
                detail.append(f"missing columns: {', '.join(missing)}")
            if extra:
                detail.append(f"unexpected columns: {', '.join(extra)}")
            if not detail:
                detail.append(f"columns are out of order, expected: {', '.join(expected)}")
            errors.append(f"{table['file']}: {'; '.join(detail)}")
            if missing:
                continue

        seen = {c["name"]: set() for c in table["columns"] if c.get("unique")}
        seen_keys = set()
        key = table.get("primary_key", [])
        for line, row in enumerate(rows, start=2):
            for column in table["columns"]:
                if column["name"] not in row:
                    continue  # an optional column left out of the file
                value = row[column["name"]]
                where = f"{table['file']} line {line}, {column['name']}"
                if value == "":
                    if column.get("required", True):
                        table_errors.append(f"{where}: value is required but empty")
                    continue
                problem = _check_value(value, column)
                if problem:
                    table_errors.append(f"{where}: '{value}' {problem}")
                if column["name"] in seen:
                    if value in seen[column["name"]]:
                        table_errors.append(f"{where}: '{value}' appears more than once")
                    seen[column["name"]].add(value)
            if key:
                key_value = tuple(row[k] for k in key)
                if key_value in seen_keys:
                    table_errors.append(
                        f"{table['file']} line {line}: duplicate key "
                        f"({', '.join(key)}) = {key_value}"
                    )
                seen_keys.add(key_value)
        if len(table_errors) > MAX_ERRORS_PER_TABLE:
            hidden = len(table_errors) - MAX_ERRORS_PER_TABLE
            table_errors = table_errors[:MAX_ERRORS_PER_TABLE]
            table_errors.append(f"{table['file']}: and {hidden} more errors")
        errors.extend(table_errors)

    for name, table in contract["tables"].items():
        if name not in rows_by_table:
            continue
        for column in table["columns"]:
            if "references" not in column:
                continue
            other_table, other_column = column["references"].split(".")
            if other_table not in rows_by_table:
                continue
            known = {r.get(other_column) for r in rows_by_table[other_table]}
            unknown = {
                r[column["name"]]
                for r in rows_by_table[name]
                if r.get(column["name"]) and r[column["name"]] not in known
            }
            if unknown:
                sample = ", ".join(sorted(unknown)[:3])
                errors.append(
                    f"{table['file']}, {column['name']}: {len(unknown)} values not found "
                    f"in {column['references']} (for example {sample})"
                )
    return errors


def render_markdown(contract: dict | None = None) -> str:
    contract = contract or load_contract()
    out = [
        "# Data contract",
        "",
        "Generated from `docs/data_contract.toml` by `python -m crm_to_bidding.contract docs`. "
        "Do not edit by hand.",
        "",
        contract["description"].strip(),
        "",
    ]
    for name, table in contract["tables"].items():
        optional = " (optional)" if table.get("optional") else ""
        out += [
            f"## {name}",
            "",
            f"File: `{table['file']}`{optional}. {table['description']}",
            "",
        ]
        if table.get("primary_key"):
            keys = ", ".join(f"`{k}`" for k in table["primary_key"])
            out += [f"One row per: {keys}.", ""]
        out += [
            "| Column | Type | Required | Rules | Meaning |",
            "|---|---|---|---|---|",
        ]
        for c in table["columns"]:
            rules = []
            if c.get("unique"):
                rules.append("unique")
            if "enum" in c:
                rules.append("one of " + ", ".join(f"`{v}`" for v in c["enum"]))
            if "min" in c:
                rules.append(f"min {c['min']}")
            if "max" in c:
                rules.append(f"max {c['max']}")
            if "pattern" in c:
                rules.append(f"pattern `{c['pattern']}`")
            if "references" in c:
                rules.append(f"must exist in `{c['references']}`")
            required = "yes" if c.get("required", True) else "no"
            if c.get("optional"):
                required = "no, and the column may be left out"
            out.append(
                f"| `{c['name']}` | {c['type']} | {required} | "
                f"{'; '.join(rules)} | {c['description']} |"
            )
        out.append("")
    return "\n".join(out)


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else "check"
    if command == "docs":
        CONTRACT_MD.write_text(render_markdown(), encoding="utf-8")
        print(f"Wrote {CONTRACT_MD.relative_to(ROOT)}")
        return 0
    if command == "check":
        errors = validate()
        if errors:
            print(f"Data contract: {len(errors)} problems")
            for error in errors:
                print(f"  {error}")
            return 1
        tables = len(load_contract()["tables"])
        print(f"Data contract: {tables} tables checked, no problems")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
