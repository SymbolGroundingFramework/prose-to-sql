"""Audit SCHEMA.md's factual claims against the database built from it.

The document makes specific countable claims (56 tables, 45 link types, 19 group kinds...).
A document that asserts completeness it lacks is the "built is not used" trap applied to
itself. This script measures each claim and reports agreement or drift.

This is the doc-vs-db check, distinct from verify_seed.py's db-vs-db check.

Usage:  py audit_doc.py
Exit 0 = every claim agrees with the built database.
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
    conn = sqlite3.connect(str(DB))
    try:
        # measured facts
        app_tables = conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchone()[0]
        phys_tables = conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table'"
        ).fetchone()[0]
        counts = {
            t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in (
                "semantic_role_type", "link_type", "link_family_type", "group_kind_type",
                "stratum_type", "synapse_kind_type", "predicate_kind_type",
                "assertion_status_type", "quantifier_kind_type", "namespace",
                "completion_status_type", "target_kind_type", "member_kind_type",
            )
        }
        create_stmts = doc.count("CREATE TABLE")
        distinct_tables = len(set(re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?([A-Za-z_][A-Za-z0-9_]*)", doc)))

        checks: list[tuple[str, bool, str]] = []

        def check(label: str, ok: bool, detail: str) -> None:
            checks.append((label, ok, detail))

        # the document's headline count claims
        check(
            "application table count",
            "56 application tables" in doc and app_tables == 56,
            f"doc says 56, database has {app_tables}",
        )
        check(
            "physical table count",
            "57" in doc and phys_tables == 57,
            f"doc says 57, database has {phys_tables}",
        )

        # per-vocabulary row counts named in the table inventory
        for table, measured in counts.items():
            pattern = re.compile(rf"\| `{re.escape(table)}` \| (\d+) \|")
            matches = pattern.findall(doc)
            if not matches:
                check(f"{table} row count", False, "no row-count cell found in the doc")
                continue
            claimed = {int(m) for m in matches}
            ok = measured in claimed
            check(
                f"{table} row count",
                ok,
                f"doc claims {sorted(claimed)}, database has {measured}",
            )

        # the stratum values must not be the retired set
        retired = ("document", "utterance")
        stratum_rows = doc.count("| `stratum_type` | seed: discourse|document|utterance |")
        check(
            "stratum values not retired",
            stratum_rows == 0,
            f"{stratum_rows} stale 'discourse|document|utterance' seed lines remain",
        )

        # the anchor key must not still be labelled NOT BUILT
        stale_anchor = "SPECIFIED, NOT BUILT" in doc and "fused_phrase" in doc
        anchor_hdr = "## Full DDL, part 3 — the anchor key (SPECIFIED, NOT BUILT)" in doc
        check(
            "anchor key labelled BUILT",
            not anchor_hdr,
            "part 3 header still says SPECIFIED, NOT BUILT" if anchor_hdr else "header updated",
        )
        check(
            "no NOT BUILT claim for fused_phrase",
            "**Two tables are SPECIFIED and NOT BUILT: `fused_phrase`" not in doc,
            "stale NOT BUILT paragraph for fused_phrase remains"
            if "**Two tables are SPECIFIED and NOT BUILT: `fused_phrase`" in doc
            else "updated",
        )

        print(f"  doc   : {DOC}")
        print(f"  db    : {DB}")
        print(f"  'CREATE TABLE' strings in doc  : {create_stmts}  (includes prose mentions)")
        print(f"  distinct tables named in doc   : {distinct_tables}")
        print(f"  application tables in db       : {app_tables}")
        print(f"  physical tables in db          : {phys_tables}\n")

        failed = 0
        for label, ok, detail in checks:
            if not ok:
                failed += 1
            print(f"    {'ok ' if ok else 'BAD'} {label:<34} {detail}")

        print(f"\n  {len(checks) - failed}/{len(checks)} claims agree with the database")
        print(f"  RESULT: {'PASS' if failed == 0 else 'FAIL'}")
        return 0 if failed == 0 else 1
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
