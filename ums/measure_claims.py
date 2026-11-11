"""Is the claim table genuinely unused, or does the pipeline store claims elsewhere?

The run database has 24 synapses but 0 claims. Either claims live in a different table, or
the "claim" concept in the evaluator is computed on the fly from synapses and never stored.
This measures which, because "the claim table is empty" and "claims are not stored" are
different facts with different consequences.

Usage:  py measure_claims.py
"""
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RUN_DB = ROOT / "out_verify" / "live.db"


def main() -> int:
    conn = sqlite3.connect(str(RUN_DB))
    try:
        print(f"  run database: {RUN_DB}\n")

        # what actually holds the content
        for table in ("synapse", "predication", "claim", "predicate_occurrence", "synapse_group"):
            try:
                n = conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
            except sqlite3.OperationalError:
                print(f"  {table:<24} (no such table)")
                continue
            print(f"  {table:<24} {n:>5} rows")

        print("\n  --- synapse columns ---")
        cols = [r[1] for r in conn.execute("PRAGMA table_info(synapse)")]
        print("   ", ", ".join(cols))

        print("\n  --- a sample synapse row ---")
        row = conn.execute("SELECT * FROM synapse LIMIT 1").fetchone()
        if row:
            for name, val in zip(cols, row):
                sval = "" if val is None else str(val)
                if len(sval) > 70:
                    sval = sval[:67] + "..."
                print(f"    {name:<26} {sval}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
