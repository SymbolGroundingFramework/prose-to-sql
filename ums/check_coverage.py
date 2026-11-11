"""Check that every table in the built database is documented in SCHEMA.md.

A table the database has but the document never mentions is an undocumented part of the
contract. A table the document describes but the database lacks is a phantom. Both are
reported; only "in db, not documented" fails the run, because that is the case where a
coder reading the document would not know the table exists.

Usage:  py check_coverage.py
Exit 0 = every application table appears in the document's DDL.
"""
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOC = HERE.parent / "big_picture_docs" / "SCHEMA.md"
DB = HERE / "db" / "ums.db"


def main() -> int:
    doc = DOC.read_text(encoding="utf-8")
    declared = set(
        re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?([A-Za-z_][A-Za-z0-9_]*)", doc)
    )
    conn = sqlite3.connect(str(DB))
    try:
        actual = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'"
            )
        }
    finally:
        conn.close()

    undocumented = sorted(actual - declared)
    phantom = sorted(declared - actual)

    print(f"  CREATE TABLE names in doc : {len(declared)}")
    print(f"  application tables in db  : {len(actual)}\n")

    if undocumented:
        print(f"  IN DB BUT NOT DOCUMENTED ({len(undocumented)}):")
        for name in undocumented:
            print(f"    {name}")
    else:
        print("  ok  every application table has a CREATE TABLE in the document")

    if phantom:
        print(f"\n  IN DOC BUT NOT IN DB ({len(phantom)}):")
        for name in phantom:
            print(f"    {name}")
        print("      (may be illustrative examples or specified-not-built; review)")
    else:
        print("  ok  no phantom tables")

    ok = not undocumented
    print(f"\n  RESULT: {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
