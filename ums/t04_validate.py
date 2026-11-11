"""t04_validate — before materializing: block on any violation (spec §6 T04).

Seven guards, exactly as specified:
  G1 grain        every snapshot row produced its hub(s) — one hub per row for
                  event tables; entity tables: every row represented (entity row
                  exists + >=1 attribute hub)
  G2 FK           every entity spoke resolves to an entity row; every synapse
                  spoke resolves to a hub in the per-table artifacts
  G3 not-null     the fields materialize requires (predicate, assertion_status,
                  stance, document_id, pred_span_id, closed synapse_kind)
  G4 P-29 span    every hub's pred_span_id is a record span (span_kind='record',
                  offset_space='record', owned by this snapshot)
  G5 lane         source_lane='tabular', source_record_id resolves,
                  predication_id IS NULL, dims.lemma IS NULL (no fabricated lemma)
  G6 P-29 fields  the source_record has non-empty JSON field_lineage
  G7 roles        every spoke role is one of the closed fifteen (read from the
                  seeded table — code reads the vocabulary)

"A violation blocks the commit" (exit 3). The validation_{slug}.jsonl it writes
IS stage-05's gate (materialize refuses without every guard PASS).

Usage: py t04_validate.py --descriptor fixtures/demo_orders.yaml [--db db/ums.db]
"""
import argparse
import csv
import io
import json
import sqlite3
import sys
from pathlib import Path

import yaml

import t01_describe

HERE = Path(__file__).resolve().parent
DEFAULT_DB = HERE / "db" / "ums.db"
OUT_DIR = HERE / "out"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--descriptor", required=True)
    ap.add_argument("--db", default=str(DEFAULT_DB))
    args = ap.parse_args()

    desc = yaml.safe_load(Path(args.descriptor).read_text(encoding="utf-8"))
    src_id = (desc.get("source") or {}).get("id", "unknown")
    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    try:
        fifteen = {r[0] for r in conn.execute("SELECT role_code FROM semantic_role_type")}
        kinds = {r[0] for r in conn.execute("SELECT synapse_kind FROM synapse_kind_type")}
        ent_ids = {r[0] for r in conn.execute("SELECT entity_id FROM entity")}

        any_fail = False
        for t in desc.get("tables") or []:
            name = t["name"]
            snap = conn.execute(
                "SELECT document_id, raw_text FROM document d"
                " JOIN snapshot_source s ON s.snapshot_id = d.document_id"
                " WHERE s.source_id = ? AND s.table_name = ?",
                (src_id, name)).fetchone()
            if snap is None:
                print(f"  REFUSED — {name}: no snapshot (run T02)")
                return 3
            snap_id = snap["document_id"]
            art = OUT_DIR / f"synapses_{name}.jsonl"
            if not art.exists():
                print(f"  REFUSED — {name}: artifact {art.name} missing (run T03)")
                return 3
            hubs, spokes = [], []
            for line in art.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    r = json.loads(line)
                    (hubs if r.get("record") == "hub" else spokes).append(r)

            # G1 grain
            rows = [dict(r) for r in csv.DictReader(io.StringIO(snap["raw_text"]))]
            row_keys = {str(r.get((t.get("grain") or [""])[0], "")) for r in rows}
            hub_keys = {h.get("row_key") for h in hubs}
            g1 = (len(rows) > 0 and hub_keys == {h for h in hub_keys}
                  and len(hub_keys) == len(rows) if t["role"] == "event"
                  else len(hub_keys) == len(rows))
            g1 = len(hub_keys) == len(rows)  # one hub per row key (attr claims share row_key)
            # every row represented (entity rows exist for entity tables)
            if t["role"] == "entity":
                missing_ent = [h for h in hubs
                               if not any(e.startswith("ENT_") for e in
                                          {s["target_id"] for s in spokes
                                           if s["synapse_id"] == h["synapse_id"]
                                           and s["target_kind"] == "entity"})]
                g1 = g1 and not missing_ent

            # G2 FK
            hub_ids = {h["synapse_id"] for h in hubs}
            bad_ent = [s for s in spokes if s["target_kind"] == "entity"
                       and s["target_id"] not in ent_ids]
            bad_syn = [s for s in spokes if s["target_kind"] == "synapse"
                       and s["target_id"] not in _all_hub_ids(src_id, desc)]
            g2 = not bad_ent and not bad_syn

            # G3 not-null (what materialize needs)
            g3 = all(h.get("predicate") and h.get("assertion_status")
                     and h.get("stance") and h.get("document_id") == snap_id
                     and h.get("pred_span_id")
                     and (h.get("dims") or {}).get("synapse_kind") in kinds
                     for h in hubs)

            # G4 P-29 record span
            g4 = True
            for h in hubs:
                sp = conn.execute(
                    "SELECT span_kind, offset_space, document_id FROM source_span"
                    " WHERE span_id = ?", (h["pred_span_id"],)).fetchone()
                if sp is None or sp["span_kind"] != "record" \
                        or sp["offset_space"] != "record" or sp["document_id"] != snap_id:
                    g4 = False
                    break

            # G5 lane rule
            g5 = all(h.get("source_lane") == "tabular"
                     and h.get("source_record_id")
                     and h.get("predication_id") is None
                     and (h.get("dims") or {}).get("lemma") is None
                     for h in hubs)

            # G6 P-29 field lineage
            g6 = True
            for h in hubs:
                rec = conn.execute(
                    "SELECT field_lineage FROM source_record WHERE record_id = ?",
                    (h["source_record_id"],)).fetchone()
                if rec is None or not rec["field_lineage"]:
                    g6 = False
                    break

            # G7 roles (closed fifteen, read from the seeded table)
            g7 = all(s["role"] in fifteen for s in spokes)

            checks = [
                ("T4_G1_grain", g1, f"{len(hub_keys)} hub row_keys vs {len(rows)} rows"),
                ("T4_G2_fk", g2, f"{len(bad_ent)} bad entity / {len(bad_syn)} bad synapse refs"),
                ("T4_G3_notnull", g3, f"{len(hubs)} hubs checked"),
                ("T4_G4_record_span", g4, "every hub → record span of this snapshot"),
                ("T4_G5_lane", g5, "tabular + record_id + NULL predication/lemma"),
                ("T4_G6_field_lineage", g6, "source_record.field_lineage non-empty"),
                ("T4_G7_roles", g7, "spokes ⊆ closed fifteen (seeded table)"),
            ]
            rows_out = [{"guard": g, "status": "PASS" if ok else "FAIL", "detail": d}
                        for g, ok, d in checks]
            path = OUT_DIR / f"validation_{name}.jsonl"
            path.write_text("\n".join(json.dumps(r) for r in rows_out) + "\n",
                            encoding="utf-8")
            failed = [r["guard"] for r in rows_out if r["status"] != "PASS"]
            if failed:
                any_fail = True
                print(f"    {name:<14} REFUSED — failing: {', '.join(failed)}")
            else:
                print(f"    {name:<14} 7/7 guards PASS -> {path.name}")

        if any_fail:
            print("\n  RESULT: FAIL — a violation blocks the commit (spec §6 T04)")
            return 3
        print("\n  RESULT: PASS — every table validated; T05 may materialize")
        return 0
    finally:
        conn.close()


_HUB_CACHE: dict[str, set] = {}


def _all_hub_ids(src_id: str, desc: dict) -> set:
    """Hub ids across ALL of this source's per-table artifacts (cross-table FKs:
    order_items' AGENT points at an orders hub living in a different file)."""
    if src_id in _HUB_CACHE:
        return _HUB_CACHE[src_id]
    ids: set = set()
    for t in desc.get("tables") or []:
        art = OUT_DIR / f"synapses_{t['name']}.jsonl"
        if art.exists():
            for line in art.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    r = json.loads(line)
                    if r.get("record") == "hub":
                        ids.add(r.get("synapse_id"))
    _HUB_CACHE[src_id] = ids
    return ids


if __name__ == "__main__":
    sys.exit(main())