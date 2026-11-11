"""t02_snapshot — freeze the source (TABULAR_PIPELINE_SPEC §6, T02).

"Freeze the source. One `document` row per table snapshot: source_name = table
name, raw_text = serialized rows, content_sha256 = hash. Also write a
`snapshot_source` row carrying source_id, table_name, row_count, schema_hash,
descriptor_path. Refuse to run if the hash matches an existing snapshot
(idempotency)."

Decisions (L2b — why, not just what):
- raw_text = the CSV file's own bytes, verbatim. The frozen copy IS what the
  source contained; re-serializing would introduce a second formatter whose drift
  would be indistinguishable from source drift. T06 parses THIS text back with
  the same csv dialect the generator wrote (round-trip by construction).
- document_id = f"DOC_{sha256[:16]}" — content-derived, so the same bytes mint
  the same id (idempotency is structural, not bookkeeping).
- language_code = 'zxx' (ISO 639: "no linguistic content") — rows carry no
  language; claiming 'en' would be exactly the silent-language fallacy L9 forbids.
- schema_hash = sha256 of the descriptor-declared column order: a header that
  does not match the descriptor REFUSES (schema evolution = descriptor change
  first, per §9 — the run never guesses).
- T01's validation is reused verbatim (import, not copy): an invalid descriptor
  never reaches a snapshot.
All-or-nothing: every table validates before any row writes.

Usage: py t02_snapshot.py --descriptor fixtures/demo_orders.yaml [--db db/ums.db]
Exit 0 = all tables snapshotted; 3 = refused (already snapshotted / drift / invalid);
2 = environment error (db missing).
"""
import argparse
import csv
import hashlib
import io
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

import t01_describe
from gen_tabular_fixtures import columns_for

HERE = Path(__file__).resolve().parent
DEFAULT_DB = HERE / "db" / "ums.db"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--descriptor", required=True)
    ap.add_argument("--db", default=str(DEFAULT_DB))
    args = ap.parse_args()

    desc_path = Path(args.descriptor)
    if not desc_path.exists():
        print(f"  ERROR: descriptor {desc_path} not found")
        return 3
    desc = yaml.safe_load(desc_path.read_text(encoding="utf-8"))
    if not isinstance(desc, dict):
        print("  REFUSED — descriptor is not a mapping")
        return 3

    # T01 gate, reused: invalid descriptors never snapshot.
    try:
        roles = t01_describe.load_roles(Path(args.db))
    except RuntimeError as exc:
        print(f"  ERROR: {exc}")
        return 2
    problems = t01_describe.validate(desc, roles)
    if problems:
        print(f"  REFUSED — descriptor invalid ({len(problems)} violations, see T01):")
        for p in problems[:6]:
            print(f"    - {p}")
        return 3

    conn_dsn = (desc.get("connection") or {}).get("dsn") or ""
    csv_dir = Path(conn_dsn)
    if not csv_dir.is_absolute():
        csv_dir = desc_path.parent / conn_dsn
    tables = desc.get("tables") or []
    src = desc.get("source") or {}
    now = datetime.now(timezone.utc).isoformat()

    # ---- PASS 1: read + hash + validate EVERYTHING before any write --------
    planned = []          # (table, document_id, raw_text_bytes, row_count, schema_hash)
    for t in tables:
        name = t["name"]
        path = csv_dir / f"{name}.csv"
        if not path.exists():
            print(f"  REFUSED — table {name}: {path} not found (run gen_tabular_fixtures)")
            return 3
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        reader = csv.reader(io.StringIO(text))
        try:
            header = next(reader)
        except StopIteration:
            print(f"  REFUSED — table {name}: empty CSV")
            return 3
        expected = columns_for(t)
        if header != expected:
            print(f"  REFUSED — table {name}: CSV header {header} != descriptor columns "
                  f"{expected} — schema evolution: change the descriptor first (§9)")
            return 3
        n_rows = sum(1 for _ in reader)
        doc_id = f"DOC_{sha256_hex(raw)[:16]}"
        schema_hash = sha256_hex(",".join(header).encode("utf-8"))
        planned.append((name, doc_id, raw, n_rows, schema_hash, str(desc_path.resolve())))

    # ---- idempotency: refuse if ANY hash already exists (spec §6) ---------
    import sqlite3
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"  ERROR: database {db_path} not found — run init_db first")
        return 2
    conn = sqlite3.connect(str(db_path))
    try:
        for name, doc_id, raw, n, sch, dpath in planned:
            exists = conn.execute(
                "SELECT 1 FROM document WHERE content_sha256 = ?",
                (sha256_hex(raw),)).fetchone()
            if exists:
                print(f"  REFUSED — table {name}: snapshot hash already exists "
                      f"(document {doc_id}) — idempotency (spec §6). Delete that "
                      f"document first if a re-snapshot is intended.")
                return 3

        # ---- PASS 2: write all-or-nothing --------------------------------
        for name, doc_id, raw, n, sch, dpath in planned:
            text = raw.decode("utf-8")
            conn.execute(
                "INSERT INTO document(document_id, source_name, source_path,"
                " language_code, raw_text, content_sha256, ingested_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (doc_id, name, str(csv_dir / f"{name}.csv"), "zxx", text,
                 sha256_hex(raw), now))
            conn.execute(
                "INSERT INTO snapshot_source(snapshot_id, source_id, table_name,"
                " snapshot_strategy, row_count, schema_hash, descriptor_path,"
                " snapshot_at) VALUES(?,?,?,?,?,?,?,?)",
                (doc_id, src.get("id", "unknown"), name, "full", n, sch, dpath, now))
            print(f"    {name:<14} rows={n:>3}  doc={doc_id}  schema_hash={sch[:12]}…")
        conn.commit()

        # ---- verification (the delivered artifact, not the log) -----------
        for name, doc_id, raw, n, sch, dpath in planned:
            back = conn.execute(
                "SELECT raw_text, content_sha256 FROM document WHERE document_id = ?",
                (doc_id,)).fetchone()
            assert back is not None and back[1] == sha256_hex(raw) \
                and back[0].encode("utf-8") == raw, f"{name}: read-back mismatch"
            ss = conn.execute(
                "SELECT row_count, snapshot_strategy FROM snapshot_source"
                " WHERE snapshot_id = ?", (doc_id,)).fetchone()
            assert ss is not None and ss[0] == n and ss[1] == "full"
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            print(f"  REFUSED — {len(fk)} FK violations after snapshot")
            conn.rollback()
            return 3
        print(f"\n  RESULT: PASS — {len(planned)} tables frozen, verified read-back, "
              f"FK clean. T03 may map.")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())