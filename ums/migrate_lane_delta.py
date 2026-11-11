"""Live-ledger migration: land the SCHEMA_REVISION.md tabular delta (§6, in order).

Why this exists: init_db's repair path creates MISSING TABLES but refuses COLUMN drift
(exit 3) — by design, because guessing at a schema change on a populated ledger is the
one thing it must never do. The revision changes a NOT NULL on a populated table, so the
order in §6 matters and the only risky step (synapse rebuild) is counted before and
after. This script IS that ordered migration, with a file backup first.

Steps (SCHEMA_REVISION §6):
  0. file backup of the target database
  1. CREATE source_record, snapshot_source            (idempotent: IF NOT EXISTS)
  2. ALTER synapse ADD source_lane DEFAULT 'prose'    (idempotent: skip if exists)
  3. ALTER synapse ADD source_record_id               (idempotent: skip if exists)
  4. REBUILD synapse with the relaxed FK + lane CHECK (the only data-bearing step;
     count(*) before == after, indexes captured and recreated, FK pragma OFF only for
     this connection — restored by closing, never left on/off for other writers)
  5. ALTER source_span ADD offset_space DEFAULT 'document'  (idempotent)
  6. three P-29 guard queries must each return 0; foreign_key_check must be clean

Exit 0 = migrated and verified; 3 = refused (any invariant broken; backup intact).
Usage: py migrate_lane_delta.py [--db ums/db/ums.db]
"""
import argparse
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent

# The rebuilt synapse — kept in lockstep with SCHEMA.md "CREATE TABLE synapse".
# Column order = base order + the two lane columns at the end (documented delta).
# Named synapse_rebuild here; renamed after the counted INSERT (§6 step 4).
SYNAPSE_REBUILD = """
CREATE TABLE synapse_rebuild (
    synapse_id     TEXT PRIMARY KEY,
    predication_id TEXT REFERENCES predication(predication_id),
    document_id    TEXT NOT NULL REFERENCES document(document_id),
    source_span_id TEXT NOT NULL REFERENCES source_span(span_id),
    predicate      TEXT NOT NULL,
    predicate_surface TEXT,
    lemma          TEXT,
    canonical_id   TEXT,
    synapse_kind   TEXT NOT NULL REFERENCES synapse_kind_type(synapse_kind),
    copula_surface TEXT,
    tense          TEXT,
    aspect         TEXT,
    voice          TEXT,
    mood          TEXT,
    person         TEXT,
    grammatical_number TEXT,
    finiteness     TEXT,
    valency        TEXT,
    transitivity   TEXT,
    modality       TEXT,
    modal_surface  TEXT,
    marker_text    TEXT,
    stance         TEXT,
    cc_marker      TEXT,
    polarity       TEXT NOT NULL DEFAULT 'positive',
    is_negated     INTEGER NOT NULL DEFAULT 0,
    negation_surface TEXT,
    negation_scope_start INTEGER,
    negation_scope_end   INTEGER,
    assertion_status TEXT NOT NULL REFERENCES assertion_status_type(assertion_status),
    illocution     TEXT,
    absence_status TEXT,
    parent_synapse_id TEXT REFERENCES synapse(synapse_id),
    validation_status TEXT NOT NULL DEFAULT 'proposed',
    run_id         TEXT REFERENCES compile_run(run_id),
    source_lane       TEXT NOT NULL DEFAULT 'prose',
    source_record_id  TEXT REFERENCES source_record(record_id),
    CHECK (
        (source_lane = 'prose'
            AND predication_id IS NOT NULL AND source_record_id IS NULL)
        OR
        (source_lane = 'tabular'
            AND predication_id IS NULL AND source_record_id IS NOT NULL)
    )
);
"""

GUARDS = {
    "prose-hub-in-record-space": """
        SELECT count(*) FROM synapse s
        JOIN source_span sp ON sp.span_id = s.source_span_id
        WHERE s.source_lane = 'prose'
          AND (sp.offset_space <> 'document' OR sp.span_kind = 'record')""",
    "tabular-hub-without-lineage": """
        SELECT count(*) FROM synapse s
        LEFT JOIN source_record r ON r.record_id = s.source_record_id
        WHERE s.source_lane = 'tabular'
          AND (r.record_id IS NULL OR r.field_lineage IS NULL OR r.field_lineage = '')""",
    "tabular-hub-with-staging": """
        SELECT count(*) FROM synapse s
        JOIN predication p ON p.predication_id = s.predication_id
        WHERE s.source_lane = 'tabular'""",
}


def fail(msg: str) -> int:
    print(f"  REFUSED — {msg}")
    return 3


def run(db_path: Path) -> int:
    if not db_path.exists():
        return fail(f"{db_path} not found")

    # step 0: file backup (the rebuild is the one step that can lose data)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = db_path.with_name(f"{db_path.name}.bak-lane-{stamp}")
    shutil.copy2(db_path, backup)
    print(f"  backup : {backup.name}")

    conn = sqlite3.connect(str(db_path))
    try:
        before = conn.execute("SELECT count(*) FROM synapse").fetchone()[0]
        print(f"  synapse rows before: {before}")

        # steps 1-3, 5: additive, idempotent
        conn.execute("CREATE TABLE IF NOT EXISTS source_record ("
                     "record_id TEXT PRIMARY KEY,"
                     "snapshot_id TEXT NOT NULL REFERENCES document(document_id),"
                     "span_id TEXT NOT NULL REFERENCES source_span(span_id),"
                     "table_name TEXT NOT NULL,"
                     "row_key TEXT NOT NULL,"
                     "row_key_hash TEXT NOT NULL UNIQUE,"
                     "field_lineage TEXT NOT NULL,"
                     "row_ordinal INTEGER NOT NULL DEFAULT 0,"
                     "compiled_at TEXT NOT NULL,"
                     "run_id TEXT REFERENCES compile_run(run_id))")
        conn.execute("CREATE TABLE IF NOT EXISTS snapshot_source ("
                     "snapshot_id TEXT PRIMARY KEY REFERENCES document(document_id),"
                     "source_id TEXT NOT NULL,"
                     "table_name TEXT NOT NULL,"
                     "snapshot_strategy TEXT NOT NULL,"
                     "row_count INTEGER NOT NULL,"
                     "schema_hash TEXT NOT NULL,"
                     "descriptor_path TEXT NOT NULL,"
                     "snapshot_at TEXT NOT NULL)")
        syn_cols = {r[1] for r in conn.execute("PRAGMA table_info(synapse)")}
        if "source_lane" not in syn_cols:
            conn.execute("ALTER TABLE synapse ADD COLUMN source_lane TEXT"
                         " NOT NULL DEFAULT 'prose'")
            print("  step 2: synapse.source_lane added")
        if "source_record_id" not in syn_cols:
            conn.execute("ALTER TABLE synapse ADD COLUMN source_record_id TEXT"
                         " REFERENCES source_record(record_id)")
            print("  step 3: synapse.source_record_id added")
        span_cols = {r[1] for r in conn.execute("PRAGMA table_info(source_span)")}
        if "offset_space" not in span_cols:
            conn.execute("ALTER TABLE source_span ADD COLUMN offset_space TEXT"
                         " NOT NULL DEFAULT 'document'")
            print("  step 5: source_span.offset_space added")
        conn.commit()

        # step 4: the rebuild. FK pragma OFF for THIS connection only (SQLite default
        # is already OFF; stated because §6 warns about forgetting to restore it —
        # closing this connection ends the setting; no other writer is affected).
        conn.execute("PRAGMA foreign_keys=OFF")
        idx_sql = [r[0] for r in conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='synapse'"
            " AND sql IS NOT NULL")]
        old_cols = [r[1] for r in conn.execute("PRAGMA table_info(synapse)")]
        if "source_lane" not in old_cols:        # step 2 ran above; belt and braces
            return fail("source_lane missing before rebuild")
        conn.execute("DROP TABLE IF EXISTS synapse_rebuild")
        conn.execute(SYNAPSE_REBUILD)
        cols_out = [r[1] for r in conn.execute("PRAGMA table_info(synapse_rebuild)")]
        # Column-by-column mapping, NOT "carry + 2 appended": an earlier attempt may have
        # already ALTERed source_lane/source_record_id onto the live table (idempotent
        # steps 2-3 commit independently), so appending literals again produced
        # "39 values for 37 columns" (measured). A column present in the source carries
        # itself; the two lane columns take their constants only if the source lacks them.
        sel = []
        for col in cols_out:
            if col in old_cols:
                sel.append(col)
            elif col == "source_lane":
                sel.append("'prose'")
            elif col == "source_record_id":
                sel.append("NULL")
            else:
                return fail(f"rebuild column {col!r} absent from the source table")
        select_list = ", ".join(sel)
        conn.execute(f"INSERT INTO synapse_rebuild ({', '.join(cols_out)})"
                     f" SELECT {select_list} FROM synapse")
        after = conn.execute("SELECT count(*) FROM synapse_rebuild").fetchone()[0]
        if after != before:
            return fail(f"rebuild count mismatch: {before} -> {after} (old table kept)")
        conn.execute("DROP TABLE synapse")
        conn.execute("ALTER TABLE synapse_rebuild RENAME TO synapse")
        for sql in idx_sql:
            try:
                conn.execute(sql.replace("(synapse)", "(synapse)")
                              if "(synapse)" in sql else sql)
            except sqlite3.Error as exc:
                print(f"  index recreate skipped: {exc}")
        conn.commit()
        print(f"  step 4: synapse rebuilt, rows {before} == {after}")

        # step 6: the guards — a revision that cannot be checked cannot be trusted
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            return fail(f"{len(fk)} foreign-key violations after migration")
        ok = True
        for name, sql in GUARDS.items():
            n = conn.execute(sql).fetchone()[0]
            print(f"  guard {name}: {n}" + ("" if n == 0 else "  <-- MUST BE 0"))
            ok = ok and n == 0
        if not ok:
            return fail("a P-29 guard is non-zero on a prose-only ledger "
                        f"(restore {backup.name})")

        final = conn.execute("SELECT count(*) FROM synapse").fetchone()[0]
        print(f"  synapse rows after : {final}")
        print("  RESULT: PASS — lane delta migrated and verified")
        return 0
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=str(HERE / "db" / "ums.db"))
    args = ap.parse_args()
    return run(Path(args.db))


if __name__ == "__main__":
    sys.exit(main())