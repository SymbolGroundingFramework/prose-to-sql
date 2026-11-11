"""t06_roundtrip — rehydrate each hub back to a row, compare column by column
against the source (TABULAR_PIPELINE_SPEC §6): "A row that cannot be recovered
means the compilation lost information. This is the correctness test."

L9 boundary: the rebuild reads the LEDGER ONLY — snapshot raw_text (frozen
provenance), source_record (row_key + lineage), synapse hubs, synapse_participant
spokes. The CSV files on disk are never opened; the snapshot's raw_text IS the
ledger's own copy of the source (T02 stored it verbatim).

Reconstruction rules (inverse of T03's mapping, so the test is meaningful):
  grain columns     <- source_record.row_key ('|'-joined in descriptor order)
  participant cols  <- the spoke whose ordinal matches the descriptor participant
                       list position (T03 assigns ordinals in descriptor order)
  timestamp col     <- the TIME spoke (T03 appends it last)
  attribute cols    <- the ATTRIBUTE spoke of the hub carrying attribute_column
Cell compare = string equality (CSV text in, TEXT stored, same bytes).

Also prints the COEXISTENCE DEMO (§8): one statement returning both lanes with
their lineage obligations visible, plus the live P-29 guard trio.

Usage: py t06_roundtrip.py --descriptor fixtures/demo_orders.yaml [--db db/ums.db]
Exit 0 = every row recovered exactly; 3 = information lost (the test failing).
"""
import argparse
import csv
import io
import json
import sqlite3
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
DEFAULT_DB = HERE / "db" / "ums.db"


def demo_queries(conn) -> None:
    """§8's point, made executable: prose said / records did — one container."""
    print("\n  --- COEXISTENCE DEMO (§8): one statement, two lanes ---")
    for r in conn.execute(
            "SELECT source_lane, count(*) n, count(DISTINCT predicate) p"
            " FROM synapse GROUP BY source_lane ORDER BY source_lane"):
        print(f"    {r[0]:<8} {r[1]:>3} hubs, {r[2]:>3} distinct predicates")
    row = conn.execute("""
        SELECT d1.source_name prose_doc, p.predicate prose_said,
               p1.span_kind prose_space,
               d2.source_name tab_table, t.predicate rec_did,
               r.table_name, r.row_key, r.field_lineage
        FROM (SELECT predicate, document_id, source_span_id FROM synapse
              WHERE source_lane='prose' LIMIT 1) p
        JOIN document d1 ON d1.document_id = p.document_id
        JOIN source_span p1 ON p1.span_id = p.source_span_id
        CROSS JOIN (SELECT predicate, document_id, source_span_id,
                           source_record_id FROM synapse
                    WHERE source_lane='tabular' LIMIT 1) t
        JOIN document d2 ON d2.document_id = t.document_id
        JOIN source_record r ON r.record_id = t.source_record_id""").fetchone()
    print(f"    prose   : {row['prose_doc']} asserts '{row['prose_said']}'"
          f"  [span:{row['prose_space']}]")
    print(f"    tabular : {row['tab_table']} asserts '{row['rec_did']}'"
          f"  [record:{row['table_name']}#{row['row_key']} fields={row['field_lineage']}]")
    print("    -> BOTH lineage obligations satisfied, one query, one hub table")
    print("  --- P-29 guards (live, must all be 0) ---")
    guards = {
        "prose-hub-in-record-space":
            "SELECT count(*) FROM synapse s JOIN source_span sp ON sp.span_id=s.source_span_id"
            " WHERE s.source_lane='prose' AND (sp.offset_space<>'document' OR sp.span_kind='record')",
        "tabular-hub-without-lineage":
            "SELECT count(*) FROM synapse s LEFT JOIN source_record r ON r.record_id=s.source_record_id"
            " WHERE s.source_lane='tabular' AND (r.record_id IS NULL OR r.field_lineage IS NULL"
            " OR r.field_lineage='')",
        "tabular-hub-with-staging":
            "SELECT count(*) FROM synapse s JOIN predication p ON p.predication_id=s.predication_id"
            " WHERE s.source_lane='tabular'",
    }
    for name, sql in guards.items():
        print(f"    {name}: {conn.execute(sql).fetchone()[0]}")


def resolve_source_value(conn, sp) -> str:
    """Raw source value behind a spoke, resolved THROUGH THE LEDGER (still L9-legal:
    entity + source_record are ledger rows; the CSV files on disk stay unopened).

    Measured on T06's first run: materialize stores the RESOLVED id in
    target_resource_id, so customer_id rebuilt as 'ENT_8f3b…' — the test rightly
    called that information loss. The raw value survives in the identity chain the
    design already built:
      entity  -> canonical_id 'private.<src>.<table>.<rowkey>' (§5.4 key-derived)
                 — load-bearing for reversibility: a document-scoped random id
                   would make the source value genuinely unrecoverable.
      synapse -> the hub's source_record.row_key (the parent row's key).
      literal -> stored as-is (timestamps and quantities never move).
    """
    tk, tid = sp["target_kind"], str(sp["target_resource_id"])
    if tk == "entity":
        row = conn.execute("SELECT canonical_id FROM entity WHERE entity_id=?",
                           (tid,)).fetchone()
        cid = row["canonical_id"] if row else None
        if cid and cid.startswith("private."):
            parts = cid.split(".", 3)      # private, source, table, rowkey(rest)
            if len(parts) == 4:
                return parts[3]
        return tid                          # no key-derived id: report the id (test fails)
    if tk == "synapse":
        row = conn.execute(
            "SELECT r.row_key FROM source_record r"
            " JOIN synapse s ON s.source_record_id = r.record_id"
            " WHERE s.synapse_id = ?", (tid,)).fetchone()
        if row:
            return row["row_key"].split("|")[0]
        return tid
    return str(tid)                         # literal: stored verbatim


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--descriptor", required=True)
    ap.add_argument("--db", default=str(DEFAULT_DB))
    args = ap.parse_args()

    desc = yaml.safe_load(Path(args.descriptor).read_text(encoding="utf-8"))
    src_id = (desc.get("source") or {}).get("id", "unknown")
    # Descriptor = config (legal input, it IS the mapping). Attribute hubs identify
    # their column by predicate; predicates are unique per table (v1 rule — two
    # attributes sharing a predicate would be indistinguishable and T01 should one
    # day refuse that). Source DATA comes only from the ledger's own snapshot text.
    attr_map: dict[str, dict] = {
        t["name"]: {a["predicate"]: a["name"] for a in (t.get("attributes") or [])}
        for t in (desc.get("tables") or [])}
    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    try:
        total_rows = total_cells = 0
        lost_any = False
        for t in desc.get("tables") or []:
            name = t["name"]
            grain = t["grain"]
            snap = conn.execute(
                "SELECT document_id, raw_text FROM document d"
                " JOIN snapshot_source s ON s.snapshot_id = d.document_id"
                " WHERE s.source_id=? AND s.table_name=?", (src_id, name)).fetchone()
            if snap is None:
                print(f"  REFUSED — {name}: no snapshot (T02)")
                return 3
            snap_id = snap["document_id"]
            truth = [dict(r) for r in csv.DictReader(io.StringIO(snap["raw_text"]))]

            # ledger-side hubs + spokes for this snapshot
            hubs = conn.execute(
                "SELECT * FROM synapse WHERE document_id=? AND source_lane='tabular'",
                (snap_id,)).fetchall()
            spokes_by_hub: dict[str, list] = {}
            for sp in conn.execute(
                    "SELECT sp.* FROM synapse_participant sp JOIN synapse sy"
                    " ON sy.synapse_id=sp.synapse_id WHERE sy.document_id=?"
                    " AND sy.source_lane='tabular' ORDER BY sp.ordinal", (snap_id,)):
                spokes_by_hub.setdefault(sp["synapse_id"], []).append(sp)
            recs = {}
            for r in conn.execute(
                    "SELECT * FROM source_record WHERE snapshot_id=?", (snap_id,)):
                recs[r["row_key"]] = r

            # reconstruct rows from the LEDGER ONLY
            rebuilt: dict[str, dict] = {}
            for h in hubs:
                rk_row = conn.execute(
                    "SELECT row_key FROM source_record WHERE record_id=?",
                    (h["source_record_id"],)).fetchone()
                if rk_row is None:
                    continue
                rk = rk_row["row_key"]
                row = rebuilt.setdefault(rk, {})
                # grain columns from row_key (descriptor order, '|'-joined)
                for i, g in enumerate(grain):
                    row[g] = rk.split("|")[i] if i < len(rk.split("|")) else ""
                sps = spokes_by_hub.get(h["synapse_id"], [])
                if t["role"] == "event":
                    # ordinal i ↔ descriptor participant i; TIME spoke last
                    parts = t.get("participants") or []
                    for sp in sps:
                        if sp["role_code"] == "TIME" and t.get("timestamp"):
                            row[t["timestamp"]] = str(sp["target_resource_id"])
                            continue
                        idx = (sp["ordinal"] or 1) - 1
                        if 0 <= idx < len(parts):
                            row[parts[idx]["from"]] = resolve_source_value(conn, sp)
                else:  # entity table: attribute hub -> its column via the descriptor
                    attr_col = attr_map.get(name, {}).get(h["predicate"], "")
                    for sp in sps:
                        if sp["role_code"] == "ATTRIBUTE" and attr_col:
                            row[attr_col] = resolve_source_value(conn, sp)
                        elif sp["role_code"] == "TIME" and t.get("timestamp"):
                            row[t["timestamp"]] = str(sp["target_resource_id"])

            # column-by-column compare against the frozen source
            got_keys = set(rebuilt)
            missing_rows = [r for r in truth
                            if "|".join(str(r.get(g, "")) for g in grain) not in got_keys]
            cells = mismatches = 0
            details = []
            for tr in truth:
                rk = "|".join(str(tr.get(g, "")) for g in grain)
                rr = rebuilt.get(rk)
                if rr is None:
                    continue
                for col, want in tr.items():
                    cells += 1
                    have = str(rr.get(col, ""))
                    if have != str(want):
                        mismatches += 1
                        if len(details) < 5:
                            details.append(f"{name}#{rk}.{col}: want {want!r} got {have!r}")
            lost = bool(missing_rows) or mismatches > 0
            lost_any = lost_any or lost
            total_rows += len(truth)
            total_cells += cells
            status = "PASS" if not lost else "FAIL"
            print(f"    {name:<14} rows {len(truth) - len(missing_rows)}/{len(truth)}"
                  f"  cells {cells - mismatches}/{cells}  {status}")
            for d in details:
                print(f"        LOST: {d}")

        print(f"\n  TOTAL: {total_rows} rows, {total_cells} cells compared")
        demo_queries(conn)
        if lost_any:
            print("\n  RESULT: FAIL — information lost; the compilation is not"
                  " reversible (spec §6 T06)")
            return 3
        print("\n  RESULT: PASS — every row recovered column-for-column from the"
              " ledger alone")
        return 0
    finally:
        conn.close()


def _unused__attr_col_removed(h, conn) -> str:
    return ""


def _table_of(conn, h) -> str:
    rec = conn.execute("SELECT table_name FROM source_record WHERE record_id=?",
                       (h["source_record_id"],)).fetchone()
    return rec["table_name"] if rec else ""


if __name__ == "__main__":
    sys.exit(main())