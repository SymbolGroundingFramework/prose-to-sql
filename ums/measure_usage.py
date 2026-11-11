"""Which tables does the RUNNING system actually populate?

The "56 tables" count mixes three things: seed tables that hold vocabulary, data tables
that hold claims, and tables that exist only in the DDL. This measures which tables the
live database actually writes rows into, so "documented" stops being confused with "used".

The honest answer for a ledger that is empty of documents is "none of the data tables have
rows yet" — but that says nothing about whether they WILL be used. The better question is:
does the running pipeline's code reference this table? A table no code writes is residue.

Usage:  py measure_usage.py
"""
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DB = HERE / "db" / "ums.db"
CODE = ROOT / "code"


def tables(conn: sqlite3.Connection) -> list[str]:
    return [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]


def code_text() -> str:
    """All pipeline Python source, concatenated. Excludes tests and dev hunt scripts."""
    parts = []
    for p in sorted(CODE.rglob("*.py")):
        rel = p.relative_to(CODE)
        if "tests" in rel.parts or p.name.startswith("_hunt"):
            continue
        try:
            parts.append(p.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return "\n".join(parts)


def main() -> int:
    conn = sqlite3.connect(str(DB))
    try:
        names = tables(conn)
        counts = {}
        for n in names:
            try:
                counts[n] = conn.execute(f'SELECT count(*) FROM "{n}"').fetchone()[0]
            except sqlite3.OperationalError:
                counts[n] = -1
    finally:
        conn.close()

    src = code_text()
    print(f"  code scanned: {CODE} ({len(src):,} chars)\n")

    seeded = [n for n in names if counts[n] > 0]
    empty = [n for n in names if counts[n] == 0]

    referenced = [n for n in names if re.search(rf"\b{re.escape(n)}\b", src)]
    unreferenced = [n for n in names if n not in referenced]

    print(f"  total tables        : {len(names)}")
    print(f"  seeded (rows > 0)   : {len(seeded)}")
    print(f"  empty               : {len(empty)}")
    print(f"  named in code       : {len(referenced)}")
    print(f"  NOT named in code   : {len(unreferenced)}\n")

    print("  --- empty AND never named in code (candidate residue) ---")
    dead = [n for n in empty if n not in referenced]
    for n in dead:
        print(f"    {n}")
    print(f"    ({len(dead)} tables)\n")

    print("  --- empty BUT named in code (designed, not yet exercised) ---")
    for n in empty:
        if n in referenced:
            print(f"    {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
