"""Ground truth: which tables does the running pipeline actually populate?

Rather than infer from code text, ask the live database. output/corpus.db has been through
real runs; count its rows per table. A table with rows has been written by real code. A
table with zero rows in BOTH the live database and the new one is the honest residue
candidate — though "empty because no documents were compiled" is different from "empty
because nothing writes it", so this reports row counts and lets the reader judge.

Usage:  py measure_live.py
"""
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LIVE = ROOT / "output" / "corpus.db"
NEW = HERE / "db" / "ums.db"


def counts(db: Path) -> dict[str, int]:
    conn = sqlite3.connect(str(db))
    try:
        names = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        out = {}
        for n in names:
            try:
                out[n] = conn.execute(f'SELECT count(*) FROM "{n}"').fetchone()[0]
            except sqlite3.OperationalError:
                out[n] = -1
        return out
    finally:
        conn.close()


def main() -> int:
    for p in (LIVE, NEW):
        if not p.exists():
            print(f"  missing: {p}")
            return 2

    live = counts(LIVE)
    new = counts(NEW)
    all_names = sorted(set(live) | set(new))

    print(f"  live: {LIVE}")
    print(f"  new : {NEW}\n")

    populated = [n for n in all_names if live.get(n, 0) > 0]
    empty_live = [n for n in all_names if live.get(n, 0) == 0 and n in live]
    only_new = [n for n in all_names if n not in live]

    print(f"  tables in live db        : {len(live)}")
    print(f"  POPULATED in live db     : {len(populated)}")
    print(f"  empty in live db         : {len(empty_live)}")
    print(f"  in new db but not live   : {len(only_new)} {only_new}\n")

    print("  --- tables the RUNNING pipeline has written rows into ---")
    for n in sorted(populated, key=lambda x: -live[x]):
        print(f"    {n:<30} {live[n]:>7} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
