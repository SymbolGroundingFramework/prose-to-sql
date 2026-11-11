"""Verify that the newly built+seeded database reproduces the live database's vocabularies.

Deterministic. No LLM. This is the "built vs used" check applied to stage 01-02: the new
schema must carry the same closed vocabularies the running system carries, or every later
stage validates against a different canon than the one in production.

Compares 13 type tables between ums/db/ums.db and output/corpus.db.
Exit 0 = identical, 1 = drift found (drift is reported row by row, not as a count).

Usage:
    py verify_seed.py
    py verify_seed.py --db ums/db/ums.db --ref output/corpus.db
"""
import argparse
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEFAULT_DB = HERE / "db" / "ums.db"
DEFAULT_REF = ROOT / "output" / "corpus.db"

TABLES = [
    "semantic_role_type",
    "link_family_type",
    "link_type",
    "stratum_type",
    "group_kind_type",
    "assertion_status_type",
    "quantifier_kind_type",
    "namespace",
    "synapse_kind_type",
    "predicate_kind_type",
    "target_kind_type",
    "member_kind_type",
    "completion_status_type",
]

# Rows this build adds on purpose to close a defect in the reference. They are reported as
# INTENDED, not as drift — a difference we chose, with a reason, is not the same failure as
# a difference nobody noticed. Each entry needs a justification or it belongs in TABLES.
INTENDED_ADDITIONS = {
    "stratum_type": {
        ("work",): (
            "group_kind_type carries stratum 'work' for group kind 'series', but the "
            "reference seeds no 'work' row — a dangling reference in the running system. "
            "Seeded here so every group kind's stratum resolves."
        ),
    },
}


def rows(conn: sqlite3.Connection, table: str) -> list[tuple]:
    """Every row of a type table, keyed deterministically. rowid order keeps seed order.

    NULL and '' are treated as the same "no description" — the live database seeds empty
    strings where the schema allows NULL, and that difference carries no meaning. Any
    other difference is reported as drift.
    """
    try:
        raw = [tuple(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
    except sqlite3.OperationalError as exc:
        return [("__ERR__", str(exc))]
    return [tuple("" if v is None else v for v in row) for row in raw]


# Tables that exist in the built schema and NOT in the reference at all. The reference
# (output/corpus.db) is the old lane's running database; it predates these tables, so a
# row-by-row comparison would report "absence" as drift. They are still verified — they must
# exist, carry rows, and be non-empty — just not against a database that never had them.
# Every entry needs the reason it is legitimately absent from the reference.
BUILD_ONLY = {
    "role_marker_type": (
        "CE-IR marker -> role map (PIPELINE.md line 1831). The old lane never stored a "
        "marker at all, so there is nothing in corpus.db to compare against."
    ),
    "burst_relation_type": (
        "The four burst relation types as a closed table (PIPELINE.md line 1846). The old "
        "lane validated them in code — that second home is exactly what this table removes."
    ),
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--ref", default=str(DEFAULT_REF))
    args = ap.parse_args()

    db_path, ref_path = Path(args.db), Path(args.ref)
    for p in (db_path, ref_path):
        if not p.exists():
            print(f"ERROR: {p} not found.")
            return 2

    built = sqlite3.connect(str(db_path))
    ref = sqlite3.connect(str(ref_path))
    try:
        print(f"  built : {db_path}")
        print(f"  ref   : {ref_path}\n")
        ok = True
        for table in TABLES:
            mine = rows(built, table)
            theirs = rows(ref, table)
            if mine == theirs:
                print(f"    ok  {table:<26} {len(mine):>3} rows — identical")
                continue

            # split the difference into "we meant to add this" and "unexplained"
            intended = INTENDED_ADDITIONS.get(table, {})
            extras = [r for r in mine if r not in theirs]
            missing = [r for r in theirs if r not in mine]
            unexplained = [r for r in extras if r not in intended]

            if extras and not missing and not unexplained:
                print(f"    ok  {table:<26} {len(mine):>3} rows — {len(extras)} INTENDED addition(s)")
                for row in extras:
                    print(f"          + {row}")
                    print(f"            why: {intended[row]}")
                continue

            ok = False
            print(f"    BAD {table:<26} built {len(mine)} / ref {len(theirs)} — DRIFT")
            for r in unexplained[:6]:
                print(f"          only in built: {r}")
            for r in missing[:6]:
                print(f"          only in ref  : {r}")

        # Build-only tables: must exist and be seeded, but have no counterpart to diff.
        for table, why in BUILD_ONLY.items():
            exists = built.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()[0]
            n = built.execute(f"SELECT count(*) FROM {table}").fetchone()[0] if exists else 0
            if n:
                print(f"    ok  {table:<26} {n:>3} rows — BUILD-ONLY, no reference counterpart")
            else:
                ok = False
                print(f"    BAD {table:<26} missing or empty — {why}")

        print(f"\n  RESULT: {'PASS' if ok else 'FAIL'}")
        return 0 if ok else 1
    finally:
        built.close()
        ref.close()


if __name__ == "__main__":
    sys.exit(main())
