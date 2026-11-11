"""Which tables does the pipeline's ACTUAL output database populate?

corpus.db is the reference/vocabulary database. The pipeline's real output goes to a run
database (out_verify/live.db or similar). This measures THAT database, which is the honest
test of "is this table used or is it residue."

Usage:  py measure_rundb.py [path-to-run-db]
"""
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEFAULT = ROOT / "out_verify" / "live.db"


def main() -> int:
    db = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    if not db.exists():
        print(f"  missing: {db}")
        return 2

    conn = sqlite3.connect(str(db))
    try:
        names = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        counts = {}
        for n in names:
            try:
                counts[n] = conn.execute(f'SELECT count(*) FROM "{n}"').fetchone()[0]
            except sqlite3.OperationalError:
                counts[n] = -1

        print(f"  run database: {db}")
        print(f"  size        : {db.stat().st_size:,} bytes")
        print(f"  tables      : {len(names)}\n")

        populated = {n: c for n, c in counts.items() if c > 0}
        empty = {n: c for n, c in counts.items() if c == 0}

        print(f"  POPULATED: {len(populated)}")
        for n in sorted(populated, key=lambda x: -populated[x]):
            print(f"    {n:<30} {populated[n]:>7}")
        print(f"\n  EMPTY: {len(empty)}")
        for n in sorted(empty):
            print(f"    {n}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
