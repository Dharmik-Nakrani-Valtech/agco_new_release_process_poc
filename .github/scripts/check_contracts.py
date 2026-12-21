#!/usr/bin/env python3
"""DEMO data-contract check. Keep your existing check_contracts.py if you have one.

Every src/data_contracts/*.json must define name, version and a non-empty columns list,
and each column needs a name and a type.
"""
import json
import pathlib
import sys


def main(folder: str = "src/data_contracts") -> int:
    errors = []
    for path in sorted(pathlib.Path(folder).glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for key in ("name", "version", "columns"):
            if key not in data:
                errors.append(f"{path}: missing '{key}'")
        for i, col in enumerate(data.get("columns", [])):
            if not {"name", "type"} <= col.keys():
                errors.append(f"{path}: column {i} needs 'name' and 'type'")
        if not data.get("columns"):
            errors.append(f"{path}: 'columns' must not be empty")
    for e in errors:
        print(f"::error::{e}")
    print(f"Checked contracts in {folder}: {len(errors)} error(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
