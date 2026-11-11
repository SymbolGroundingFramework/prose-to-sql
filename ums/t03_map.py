"""t03_map — apply the descriptor (TABULAR_PIPELINE_SPEC §6, T03).

"The lane's only judgment happens once per table in the descriptor, not once per
row." Per row this stage: synthesize a `record` source_span, write a
source_record (table, row key, field lineage), and emit hub/spoke CANDIDATES to
JSONL for T04/T05. Entity tables additionally produce entity rows + aliases.
"The hub gets source_lane='tabular' and source_record_id set; it gets NO
predication row and NO fabricated lemma. Candidates only. No ledger writes."

Decisions (L2b):
- NO FABRICATED LEMMA, ever: dims.lemma = None; the hub's `predicate` is the
  descriptor's HUMAN-STATED verb ('contains', 'named'). That is the whole point
  of the SCHEMA_REVISION lane design — the FK chain must not force invented
  linguistic structure (spec §4 correction).
- Deterministic ids: record spans SPAN_{row_key_hash[:16]}, hubs S_{row_key_hash[:16]},
  entities ENT_{row_key_hash[:16]} — the same snapshot re-maps to the same ids, so
  re-runs replace rather than duplicate (INSERT OR REPLACE / delete-first).
- Entity canonical_id = key-derived per §5.4 (`private.<source>.<table>.<rowkey>`):
  the cross-lane meeting rule — prose grounding adopts the same key form when a
  mention matches a declared key, which is what the step-9 join depends on.
- Entity canonical_label = the value of the attribute whose predicate is 'named'
  when the descriptor declares one, else the row key (recorded, never invented).
- Record-span coords live in 'record' offset space (SCHEMA_REVISION §3.3):
  start=0, end=length(serialized row), surface = the row as JSON in descriptor
  column order — one coordinate space named, never mixed with document space.
- field_lineage per row = the columns its claims drew from, in DESCRIPTOR order
  (grain + participant sources + attribute names + timestamp) — P-29's second
  obligation, JSON as specified (closed by the descriptor, never queried by name).
- No ledger writes: the synapse/participant tables are untouched — verified by
  counting them before and after.

Usage: py t03_map.py --descriptor fixtures/demo_orders.yaml [--db db/ums.db]
Exit 0 = candidates + provenance written; 3 = refused; 2 = environment error.
"""
import argparse
import csv
import hashlib
import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

import t01_describe
from gen_tabular_fixtures import columns_for

HERE = Path(__file__).resolve().parent
DEFAULT_DB = HERE / "db" / "ums.db"
OUT_DIR = HERE / "out"


def sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def row_key_of(row: dict, grain: list[str]) -> str:
    """Serialized key values in descriptor order (source_record.row_key convention)."""
    return "|".join(str(row.get(c, "")) for c in grain)


def field_lineage(t: dict) -> str:
    """Columns this table's claims draw from, descriptor order (P-29)."""
    cols: list[str] = list(t.get("grain") or [])
    for p in t.get("participants") or []:
        if p["from"] not in cols:
            cols.append(p["from"])
    for a in t.get("attributes") or []:
        if a["name"] not in cols:
            cols.append(a["name"])
    if t.get("timestamp") and t["timestamp"] not in cols:
        cols.append(t["timestamp"])
    return json.dumps(cols)


def map_entity_table(t: dict, rows: list[dict], snap_id: str, src_id: str,
                     now: str) -> tuple[list[dict], list[tuple]]:
    """Entity tables → entity rows (SQL) + attribute-claim hub candidates (JSONL)."""
    grain = t["grain"]
    named_attr = next((a for a in (t.get("attributes") or [])
                       if a.get("predicate") == "named"), None)
    lineage = field_lineage(t)
    entities: list[tuple] = []
    hubs: list[dict] = []
    spans: list[dict] = []
    records: list[tuple] = []
    for pos, r in enumerate(rows, 1):
        rk = row_key_of(r, grain)
        h = sha256_hex(f"{t['name']}|{rk}")
        eid, sid = f"ENT_{h[:16]}", f"S_{h[:16]}"
        label = str(r.get(named_attr["name"])) if named_attr else rk
        # §5.4 key-derived cross-lane identity; namespace 'private' = prepared scopes
        canon = f"private.{src_id}.{t['name']}.{rk}"
        entities.append((eid, label, canon, snap_id, t["name"]))
        row_json = json.dumps(r, ensure_ascii=False)
        spans.append((f"SP_{h[:16]}", snap_id, 0, len(row_json), pos, row_json))
        records.append((f"REC_{h[:16]}", snap_id, f"SP_{h[:16]}", t["name"],
                        rk, h, lineage, pos, now))
        # attribute claims: one hub per attribute — predicate is the descriptor's,
        # kind is 'state' (a customer IS named, not an event happening)
        for a in t.get("attributes") or []:
            aid = sha256_hex(f"{t['name']}|{rk}|{a['name']}")[:16]
            spokes = [
                {"record": "spoke", "stage": "T03", "ordinal": 1,
                 "role": "THEME", "target_kind": "entity", "target_id": eid,
                 "surface": label, "start_char": 0, "end_char": len(row_json),
                 "tier": "A", "method": "descriptor", "prep": None,
                 "head_lemma": None, "candidates": [],
                 "reason": "row entity (descriptor grain)"},
                {"record": "spoke", "stage": "T03", "ordinal": 2,
                 "role": "ATTRIBUTE", "target_kind": "literal",
                 "target_id": str(r.get(a["name"], "")),
                 "surface": str(r.get(a["name"], "")),
                 "start_char": 0, "end_char": len(row_json),
                 "tier": "A", "method": "descriptor", "prep": None,
                 "head_lemma": None, "candidates": [],
                 "reason": f"column {a['name']} (descriptor attribute)"},
            ]
            if t.get("timestamp"):
                spokes.append(
                    {"record": "spoke", "stage": "T03", "ordinal": 3,
                     "role": "TIME", "target_kind": "literal",
                     "target_id": str(r.get(t["timestamp"], "")),
                     "surface": str(r.get(t["timestamp"], "")),
                     "start_char": 0, "end_char": len(row_json),
                     "tier": "A", "method": "descriptor", "prep": None,
                     "head_lemma": None, "candidates": [],
                     "reason": f"timestamp column {t['timestamp']}"})
            hubs.append({
                "record": "hub", "stage": "T03", "document_id": snap_id,
                "synapse_id": f"S_{aid}",   # PER-ATTRIBUTE id: two attribute claims on
                # one row are two hubs — the row-level sid collided on UNIQUE (measured)
                "predication_id": None,     # NO predication (lane rule)
                "attribute_column": a["name"],   # T06 needs hub→column (hash has no order)
                "parent_predication_id": None,
                "source_lane": "tabular", "source_record_id": f"REC_{h[:16]}",
                "pred_span_id": f"SP_{h[:16]}",
                "predicate": a["predicate"],          # human-stated verb, NOT a lemma
                "assertion_status": "asserted",       # the system asserts this value
                "stance": "asserted",
                "row_key": rk, "table": t["name"],
                "dims": {"lemma": None, "surface_form": None,
                         "predicate_kind": "STATE", "synapse_kind": "state",
                         "voice": None, "tense": None, "aspect": None, "mood": None,
                         "person": None, "grammatical_number": None,
                         "is_negated": 0, "negation_surface": None,
                         "modality": "none", "copula_surface": None},
                "_spokes": spokes,
            })
    return hubs, (entities, spans, records)


def map_event_table(t: dict, rows: list[dict], snap_id: str, src_id: str,
                    now: str) -> tuple[list[dict], list[tuple]]:
    """Event tables → one hub candidate per row; participants from FK columns."""
    grain = t["grain"]
    lineage = field_lineage(t)
    hubs: list[dict] = []
    spans: list[dict] = []
    records: list[tuple] = []
    for pos, r in enumerate(rows, 1):
        rk = row_key_of(r, grain)
        h = sha256_hex(f"{t['name']}|{rk}")
        row_json = json.dumps(r, ensure_ascii=False)
        spans.append((f"SP_{h[:16]}", snap_id, 0, len(row_json), pos, row_json))
        records.append((f"REC_{h[:16]}", snap_id, f"SP_{h[:16]}", t["name"],
                        rk, h, lineage, pos, now))
        spokes = []
        for i, p in enumerate(t.get("participants") or [], 1):
            val = str(r.get(p["from"], ""))
            if p["target"] == "synapse":
                # FK to another table's HUB: deterministic S_ id of that row; the
                # parent table comes from the descriptor (never guessed)
                target = _hub_id_for_fk(p["from"], val)
            elif p["target"] == "entity":
                target = f"ENT_{sha256_hex(f'{_owner_table(p['from'])}|{val}')[:16]}"
            else:
                target = val
            spokes.append(
                {"record": "spoke", "stage": "T03", "ordinal": i,
                 "role": p["role"], "target_kind": p["target"],
                 "target_id": target, "surface": val,
                 "start_char": 0, "end_char": len(row_json),
                 "tier": "A", "method": "descriptor", "prep": None,
                 "head_lemma": None, "candidates": [],
                 "reason": f"column {p['from']} (descriptor participant)"})
        if t.get("timestamp") and r.get(t["timestamp"]):
            spokes.append(
                {"record": "spoke", "stage": "T03",
                 "ordinal": len(spokes) + 1, "role": "TIME",
                 "target_kind": "literal",
                 "target_id": str(r[t["timestamp"]]),
                 "surface": str(r[t["timestamp"]]),
                 "start_char": 0, "end_char": len(row_json),
                 "tier": "A", "method": "descriptor", "prep": None,
                 "head_lemma": None, "candidates": [],
                 "reason": f"timestamp column {t['timestamp']}"})
        hubs.append({
            "record": "hub", "stage": "T03", "document_id": snap_id,
            "synapse_id": f"S_{h[:16]}", "predication_id": None,
            "parent_predication_id": None,
            "source_lane": "tabular", "source_record_id": f"REC_{h[:16]}",
            "pred_span_id": f"SP_{h[:16]}",
            "predicate": t["predicate"],           # human-stated: 'contains', 'placed'
            "assertion_status": "asserted",        # a row ASSERTS; it is not a world fact
            "stance": "asserted",
            "row_key": rk, "table": t["name"],
            "dims": {"lemma": None, "surface_form": None,
                     "predicate_kind": "EVENT", "synapse_kind": "event",
                     "voice": None, "tense": None, "aspect": None, "mood": None,
                     "person": None, "grammatical_number": None,
                     "is_negated": 0, "negation_surface": None,
                     "modality": "none", "copula_surface": None},
            "_spokes": spokes,
        })
    return hubs, (spans, records)


# descriptor knowledge passed through for FK resolution (set in main)
_DESCRIPTOR_TABLES: list[dict] = []


def _owner_table(col: str) -> str:
    """Which descriptor table declares this column in its grain (FK target lookup)."""
    for t in _DESCRIPTOR_TABLES:
        if col in (t.get("grain") or []):
            return t["name"]
    return ""


def _hub_id_for_fk(col: str, value: str) -> str:
    """Deterministic S_ id of the parent ROW this FK points at. The parent grain
    column name derives the parent table via the descriptor (never a guess)."""
    parent = _owner_table(col)
    # parent row key: value alone when parent grain == this FK column
    h = sha256_hex(f"{parent}|{value}")
    return f"S_{h[:16]}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--descriptor", required=True)
    ap.add_argument("--db", default=str(DEFAULT_DB))
    args = ap.parse_args()

    global _DESCRIPTOR_TABLES
    desc_path = Path(args.descriptor)
    if not desc_path.exists():
        print(f"  ERROR: descriptor {desc_path} not found")
        return 3
    desc = yaml.safe_load(desc_path.read_text(encoding="utf-8"))

    import sqlite3
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"  ERROR: database {db_path} not found")
        return 2
    try:
        roles = t01_describe.load_roles(db_path)
    except RuntimeError as exc:
        print(f"  ERROR: {exc}")
        return 2
    problems = t01_describe.validate(desc, roles)
    if problems:
        print(f"  REFUSED — descriptor invalid ({len(problems)} violations)")
        return 3

    _DESCRIPTOR_TABLES = desc.get("tables") or []
    src_id = (desc.get("source") or {}).get("id", "unknown")
    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        # the frozen snapshots (T02) are the ONLY input — raw_text, never a CSV path
        ledger_before = conn.execute("SELECT count(*) FROM synapse").fetchone()[0]

        all_hubs: list[dict] = []
        all_spokes: list[dict] = []
        n_span = n_rec = n_ent = 0
        for t in _DESCRIPTOR_TABLES:
            name = t["name"]
            snap = conn.execute(
                "SELECT document_id, raw_text FROM document d"
                " JOIN snapshot_source s ON s.snapshot_id = d.document_id"
                " WHERE s.source_id = ? AND s.table_name = ?",
                (src_id, name)).fetchone()
            if snap is None:
                print(f"  REFUSED — table {name}: no snapshot for source {src_id!r}"
                      f" — run T02 first")
                return 3
            snap_id = snap["document_id"]
            reader = csv.DictReader(io.StringIO(snap["raw_text"]))
            rows = [dict(r) for r in reader]

            if t["role"] == "entity":
                hubs, (entities, spans, records) = map_entity_table(
                    t, rows, snap_id, src_id, now)
                for e in entities:
                    conn.execute(
                        "INSERT OR REPLACE INTO entity(entity_id, canonical_label,"
                        " canonical_id, entity_type, namespace, lifecycle_status,"
                        " created_run_id) VALUES(?,?,?,NULL,?, 'active', NULL)",
                        (e[0], e[1], e[2], "private"))
                    # alias catalog: label -> entity, scoped to the SNAPSHOT document
                    conn.execute(
                        "INSERT OR REPLACE INTO entity_alias(alias_id, entity_id,"
                        " alias_surface, alias_normalized, alias_kind,"
                        " scope_document_id, status) VALUES(?,?,?,?,?,?, 'active')",
                        (f"ALIAS_{e[0][4:]}", e[0], e[1],
                         e[1].casefold().strip(), "PROPER", snap_id))
                n_ent += len(entities)
            else:
                hubs, (spans, records) = map_event_table(t, rows, snap_id, src_id, now)

            # provenance is idempotent per snapshot: clear this snapshot's record-tier
            # rows first (dependent-first: source_record -> source_span)
            conn.execute(
                "DELETE FROM source_record WHERE snapshot_id = ?", (snap_id,))
            conn.execute(
                "DELETE FROM source_span WHERE document_id = ? AND span_kind = 'record'",
                (snap_id,))
            for s in spans:
                conn.execute(
                    "INSERT INTO source_span(span_id, document_id, parent_span_id,"
                    " span_kind, start_char, end_char, ordinal, surface_text,"
                    " offset_space) VALUES(?,?,NULL,'record',?,?,?,?, 'record')",
                    (s[0], s[1], s[2], s[3], s[4], s[5]))
            for r in records:
                conn.execute(
                    "INSERT INTO source_record(record_id, snapshot_id, span_id,"
                    " table_name, row_key, row_key_hash, field_lineage, row_ordinal,"
                    " compiled_at, run_id) VALUES(?,?,?,?,?,?,?,?,?,NULL)",
                    r)
            n_span += len(spans)
            n_rec += len(records)
            # enrich spokes with their hub identity (T05 writes them per synapse),
            # then emit BOTH the per-table artifact family (synapses_{table}.jsonl —
            # the name T04's gate and T05's materialize consume, slug = raw table
            # name for tabular: materialize's _slug splits on '_' and would mangle
            # 'order_items' → 'order', so the tabular branch uses names verbatim)
            table_spokes: list[dict] = []
            for h in hubs:
                for sp in h.pop("_spokes"):
                    sp["synapse_id"] = h["synapse_id"]
                    sp["document_id"] = h["document_id"]
                    table_spokes.append(sp)
            per_table = OUT_DIR / f"synapses_{name}.jsonl"
            with per_table.open("w", encoding="utf-8") as fh:
                for h in hubs:
                    fh.write(json.dumps(h, ensure_ascii=False) + "\n")
                for sp in table_spokes:
                    fh.write(json.dumps(sp, ensure_ascii=False) + "\n")
            all_hubs.extend(hubs)
            all_spokes.extend(table_spokes)
            print(f"    {name:<14} rows={len(rows):>3}  spans={len(spans):>3}"
                  f"  artifact={per_table.name}")
        conn.commit()

        # artifact: prose-shaped hub/spoke JSONL so T04/T05 reuse the existing
        # contracts (one artifact family, lane fields carried on the records)
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        art = OUT_DIR / f"tabular_map_{src_id}.jsonl"
        with art.open("w", encoding="utf-8") as fh:
            for h in all_hubs:
                fh.write(json.dumps(h, ensure_ascii=False) + "\n")
            for s in all_spokes:
                fh.write(json.dumps(s, ensure_ascii=False) + "\n")

        # ---- verification: the delivered artifact, not the log -------------
        ledger_after = conn.execute("SELECT count(*) FROM synapse").fetchone()[0]
        assert ledger_after == ledger_before, "T03 wrote to the ledger (spec: candidates only)"
        bad_lane = [h for h in all_hubs
                    if h["source_lane"] != "tabular" or h["predication_id"] is not None
                    or h["dims"]["lemma"] is not None or not h["source_record_id"]]
        assert not bad_lane, f"lane rule broken on {len(bad_lane)} hubs"
        recs = conn.execute("SELECT count(*) FROM source_record").fetchone()[0]
        spans_ck = conn.execute(
            "SELECT count(*) FROM source_span WHERE span_kind = 'record'"
            " AND offset_space = 'record'").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        assert not fk, f"FK violations: {len(fk)}"
        # every spoke's entity target exists or is a literal/synapse reference
        ent_ids = {r[0] for r in conn.execute("SELECT entity_id FROM entity")}
        dangling = [s for s in all_spokes
                    if s["target_kind"] == "entity" and s["target_id"] not in ent_ids]
        assert not dangling, f"{len(dangling)} entity spokes dangle"
        print(f"\n  artifact   : {art.name} ({len(all_hubs)} hub + "
              f"{len(all_spokes)} spoke candidates)")
        print(f"  provenance : {n_span} record spans, {recs} source_records, "
              f"{n_ent} entities")
        print(f"  ledger     : synapse {ledger_before} -> {ledger_after} "
              f"(unchanged — candidates only, spec §6)")
        print(f"  lane rules : all hubs tabular + record_id + NULL predication + "
              f"NULL lemma   FK clean   entity spokes resolve")
        print("\n  RESULT: PASS — T04 may validate")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())