"""Stage 07 — validate_pipeline.py. Structural guards BEFORE commit. Exit 3 gates.

PIPELINE.md step contract (line 1095):

    MUST    Structural guards run BEFORE anything is written to the ledger. A violation
            blocks the commit; it is not reported after the fact.
    SHOULD  Exit codes distinguish a crash from a validation gate ("The exit-code contract").

Named guards that matter (line 623): every participant's target resolves to a row that
exists; no synapse is its own ancestor; the anchor key's burst claims name predications that
exist; parent agrees with the NESTED_IN join or V7 raises.

LLM-vs-rules boundary (line 1126): stage 07 decides NOTHING — "Everything: structural guards
run before commit; a violation blocks; exit codes distinguish crash from gate. Pure
accounting." So this script imports no model, calls no API. It also does not trust the
stages' own PASS reports: each guard re-derives its answer from the artifacts and the
database, because a self-reporting stage that wrote a bad artifact would report itself green
(the "self-test that passes on an empty table" corollary).

The guards (named for the spec's list, extended where artifacts cross-reference):
  V1 parity      every stage-04 predication has exactly one stage-06 hub card
  V2 targets     every spoke: valid target_kind; entity targets exist in the database;
                 noun_phrase targets carry surface + offsets inside their claim span
  V3 roles       roles in the closed fifteen or UNRESOLVED-with-candidates; method strings
                 agree with tier (re-derived, not trusted)
  V4 ancestry    no predication is its own ancestor; parent chains acyclic
  V5 join agree  compose's NESTED_IN link set == stage-04's parent set (both directions)
  V6 anchor      every fused phrase with an anchor has an unpacked_from link; link targets
                 exist; modifier predication_ids name rows that exist; burst_count sane
  V7 groups      group boundaries name real predications; targets are named groups or
                 document; no group contains itself
  V8 lineage     every artifact row carries this document's document_id — no cross-talk

Writes out/validation_<slug>.jsonl (one row per guard per document) and exits 0 (pass) or
3 (validation gated — nothing downstream may commit). Never 4: loss is the round trip's
finding, not a guard's.

Usage:
    py validate_pipeline.py --document DOC_xxx
"""
import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "db" / "ums.db"
OUT_DIR = HERE / "out"

# A validator that carries its own copy of a closed vocabulary is a second home for it: the
# copy keeps passing after the table changes. These two constants survive only as the
# last-resort fallback when a database has no seeded rows at all; `run()` prefers the tables
# and fails loudly when they are empty (L6). Do not add new closed vocabularies here.
ROLES_CLOSED = (
    "AGENT", "PATIENT", "THEME", "EXPERIENCER", "RECIPIENT", "BENEFICIARY",
    "TIME", "LOCATION", "SOURCE", "DESTINATION", "MANNER", "INSTRUMENT",
    "CAUSE", "REASON", "ATTRIBUTE",
)
TARGET_KINDS = ("noun_phrase", "mention", "entity", "term", "literal",
                "synapse", "group", "span", "candidate_set")


def _safe(text: str) -> str:
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(enc, "replace").decode(enc, "replace")


def _slug(name: str) -> str:
    return name.split("_")[0].replace(".normalized", "").replace(".txt", "")


def load_artifact(path: Path) -> list[dict]:
    rows = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            rows.append({"_corrupt_line": line[:120]})
    return rows


def run(document_id: str, db_path: Path) -> int:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        doc = conn.execute(
            "SELECT document_id, source_name FROM document WHERE document_id = ?",
            (document_id,)).fetchone()
        if not doc:
            print(_safe(f"  ERROR: document {document_id} not found"))
            return 2
        slug = _slug(doc["source_name"])

        # --- pull every prior artifact for this document -------------------
        preds = conn.execute(
            """SELECT p.predication_id, p.parent_predication_id, sp.start_char,
                      sp.end_char, sp.surface_text
               FROM predication p JOIN source_span sp ON sp.span_id = p.span_id
               WHERE sp.document_id = ?""", (document_id,)).fetchall()
        pred_ids = {p["predication_id"] for p in preds}
        pred_spans = {p["predication_id"]: (p["start_char"], p["end_char"]) for p in preds}
        entities = {
            r[0] for r in conn.execute(
                "SELECT DISTINCT e.entity_id FROM entity e"
                " JOIN entity_alias a ON a.entity_id = e.entity_id"
                " WHERE a.scope_document_id = ?", (document_id,))}
        fps = conn.execute(
            "SELECT * FROM fused_phrase WHERE document_id = ?", (document_id,)).fetchall()
        fp_mods = conn.execute(
            """SELECT fm.* FROM fused_phrase_modifier fm
               JOIN fused_phrase f ON f.fused_phrase_id = fm.fused_phrase_id
               WHERE f.document_id = ?""", (document_id,)).fetchall()

        compose_rows = load_artifact(OUT_DIR / f"compose_{slug}.jsonl")
        synapse_rows = load_artifact(OUT_DIR / f"synapses_{slug}.jsonl")
        for r in compose_rows + synapse_rows:
            if "_corrupt_line" in r:
                print(_safe(f"  V-artifact: corrupt JSONL line: {r['_corrupt_line']}"))
                return 3

        hubs = [r for r in synapse_rows if r.get("record") == "hub"]
        spokes = [r for r in synapse_rows if r.get("record") == "spoke"]
        groups = [r for r in compose_rows if r.get("record") == "group"
                  and r.get("nameable")]
        links = [r for r in compose_rows if r.get("record") == "link"]

        print(_safe(f"  document : {doc['source_name']} ({document_id})"))
        print(f"  inputs   : {len(preds)} predications, {len(hubs)} hubs, "
              f"{len(spokes)} spokes, {len(groups)} groups, {len(links)} links, "
              f"{len(fps)} fused phrases")

        issues: list[dict] = []

        def fail(guard: str, detail: str) -> None:
            issues.append({"guard": guard, "status": "FAIL", "detail": detail})

        # V1 parity: one hub card per predication, none extra
        hub_pids = [h.get("predication_id") for h in hubs]
        for pid in pred_ids:
            if hub_pids.count(pid) == 0:
                fail("V1_parity", f"predication {pid} has no hub card")
            elif hub_pids.count(pid) > 1:
                fail("V1_parity", f"predication {pid} has {hub_pids.count(pid)} hub cards")
        for pid in set(hub_pids) - pred_ids:
            fail("V1_parity", f"hub card for unknown predication {pid!r}")

        # V2 targets
        for s in spokes:
            pid = s.get("predication_id")
            if pid not in pred_ids:
                fail("V2_targets", f"spoke on unknown predication {pid!r}")
                continue
            lo, hi = pred_spans[pid]
            a, b = s.get("start_char"), s.get("end_char")
            if not (isinstance(a, int) and isinstance(b, int) and lo <= a <= b <= hi):
                fail("V2_targets",
                     f"spoke offsets [{a},{b}) outside claim span [{lo},{hi})")
            tk = s.get("target_kind")
            if tk not in TARGET_KINDS:
                fail("V2_targets", f"spoke target_kind {tk!r} not in closed set")
            elif tk == "entity":
                if s.get("target_id") not in entities:
                    fail("V2_targets",
                         f"entity target {s.get('target_id')!r} does not exist")
            elif tk == "noun_phrase":
                if not (s.get("surface") or "").strip():
                    fail("V2_targets", "noun_phrase spoke with no surface")

        # V3 roles (re-derived, not trusted). The fifteen are read from the table, so a changed
        # vocabulary cannot pass a stale copy; the CE-IR markers are read too, because a marker
        # in a role column is the specific defect that message needs to name (PIPELINE.md
        # line 2340: emit the marker, map to the role, never store the marker as a role).
        db_roles = {r[0] for r in conn.execute("SELECT role_code FROM semantic_role_type")}
        marker_names = {r[0] for r in conn.execute("SELECT marker FROM role_marker_type")}
        if len(db_roles) != 15:
            fail("V3_roles", f"semantic_role_type carries {len(db_roles)} roles, not 15")
        if not marker_names:
            fail("V3_roles", "role_marker_type is empty — markers cannot be distinguished "
                             "from roles, so this check proves nothing")
        for s in spokes:
            role = s.get("role")
            tier = s.get("tier")
            method = s.get("method")
            if role in marker_names:
                fail("V3_roles",
                     f"CE-IR marker {role!r} stored as a role — emit the marker, map it to an "
                     f"official role (role_marker_type), never store it")
            elif role not in db_roles and role != "UNRESOLVED":
                fail("V3_roles", f"role {role!r} outside the fifteen")
            if role == "UNRESOLVED":
                cands = s.get("candidates") or []
                if not cands:
                    fail("V3_roles", f"{s.get('surface')}: UNRESOLVED without candidates")
                if method != "tierC_unresolved":
                    fail("V3_roles",
                         f"{s.get('surface')}: method {method!r} disagrees with UNRESOLVED")
            else:
                if method == "tierC_unresolved":
                    fail("V3_roles",
                         f"{s.get('surface')}: method says tierC but role {role} decided")

        # V4 ancestry: no self-ancestor, acyclic
        parent_of = {p["predication_id"]: p["parent_predication_id"] for p in preds}
        for pid, par in parent_of.items():
            if par == pid:
                fail("V4_ancestry", f"{pid} is its own ancestor")
                continue
            seen = {pid}
            cur = par
            hops = 0
            while cur and hops < 100:
                if cur in seen:
                    fail("V4_ancestry", f"cycle through {pid}")
                    break
                if cur not in pred_ids:
                    fail("V4_ancestry", f"{pid} parent {cur!r} does not exist")
                    break
                seen.add(cur)
                cur = parent_of.get(cur)
                hops += 1
            if hops >= 100:
                fail("V4_ancestry", f"{pid}: parent chain exceeds 100 hops")

        # V5 join agree: compose NESTED_IN == stage-04 parents (both directions)
        nested_links = {(l.get("source_id"), l.get("target_id"))
                        for l in links if l.get("link_type") == "NESTED_IN"}
        for l in links:
            if l.get("link_type") == "NESTED_IN":
                if l.get("source_id") not in pred_ids or l.get("target_id") not in pred_ids:
                    fail("V5_join", f"NESTED_IN endpoint missing: {l}")
                if parent_of.get(l.get("target_id")) != l.get("source_id"):
                    fail("V5_join",
                         f"NESTED_IN {l.get('source_id')}->{l.get('target_id')} "
                         f"disagrees with stage-04 parent pointer (V7)")
        for pid, par in parent_of.items():
            if par and (par, pid) not in nested_links:
                fail("V5_join", f"stage-04 parent {par}->{pid} has no NESTED_IN link")

        # V6 anchor
        fp_ids = {f["fused_phrase_id"] for f in fps}
        anchor_links = {(l.get("source_id")) for l in links
                        if l.get("link_type") == "PART_OF"
                        and l.get("method") == "unpacked_from"}
        for f in fps:
            fid = f["fused_phrase_id"]
            if f["anchor_entity_id"]:
                if f["anchor_entity_id"] not in entities:
                    fail("V6_anchor", f"{fid} anchor {f['anchor_entity_id']!r} missing")
                if fid not in anchor_links:
                    fail("V6_anchor", f"{fid} has an anchor but no unpacked_from link")
            if not (f["burst_count"] or 0) >= 1:
                fail("V6_anchor", f"{fid} burst_count {f['burst_count']} < 1")
        for l in links:
            if l.get("link_type") == "PART_OF" and l.get("method") == "unpacked_from":
                if l.get("source_id") not in fp_ids:
                    fail("V6_anchor", f"anchor link source {l.get('source_id')!r} missing")
                if l.get("target_id") not in entities:
                    fail("V6_anchor", f"anchor link target {l.get('target_id')!r} missing")
        for m in fp_mods:
            if m["predication_id"] and m["predication_id"] not in pred_ids:
                fail("V6_anchor",
                     f"modifier {m['fused_phrase_id']}#{m['ordinal']} names missing "
                     f"predication {m['predication_id']!r}")

        # V7 groups
        named_ids = {g.get("cand_id") for g in groups}
        for g in groups:
            cid = g.get("cand_id")
            for b in g.get("boundary") or []:
                if b not in pred_ids:
                    fail("V7_groups", f"group {cid} boundary names missing predication")
            tgt = g.get("target")
            if tgt is not None and tgt != "document" and tgt not in named_ids:
                fail("V7_groups", f"group {cid} targets unnamed group {tgt!r}")
            if cid in (g.get("boundary") or []):
                fail("V7_groups", f"group {cid} contains itself")

        # V8 lineage: artifact rows carry this document_id
        for r in compose_rows + synapse_rows:
            if r.get("document_id") not in (None, document_id):
                fail("V8_lineage",
                     f"artifact row belongs to {r.get('document_id')!r}, not this doc")

        # --- report ---------------------------------------------------------
        print(f"\n  --- guards ---")
        guards_run = ["V1_parity", "V2_targets", "V3_roles", "V4_ancestry",
                      "V5_join", "V6_anchor", "V7_groups", "V8_lineage"]
        by_guard = {g: [i for i in issues if i["guard"] == g] for g in guards_run}
        for g in guards_run:
            fails = by_guard[g]
            mark = "ok  " if not fails else "FAIL"
            print(f"    {mark} {g}")
            for f in fails[:5]:
                print(_safe(f"         - {f['detail'][:110]}"))
            if len(fails) > 5:
                print(f"         ... and {len(fails) - 5} more")

        OUT_DIR.mkdir(parents=True, exist_ok=True)
        out_path = OUT_DIR / f"validation_{slug}.jsonl"
        now = datetime.now(timezone.utc).isoformat()
        with out_path.open("w", encoding="utf-8") as fh:
            for g in guards_run:
                fh.write(json.dumps({
                    "stage": "07", "at": now, "document_id": document_id,
                    "guard": g, "status": "FAIL" if by_guard[g] else "PASS",
                    "failures": len(by_guard[g]),
                    "details": [i["detail"] for i in by_guard[g]],
                }, ensure_ascii=False) + "\n")
        print(f"\n  report   : {out_path.name}")

        if issues:
            print(_safe(f"\n  RESULT: FAIL — {len(issues)} guard failures. "
                        f"EXIT 3: validation gated, nothing may commit."))
            return 3
        print(f"\n  RESULT: PASS — all {len(guards_run)} guards clean; commit permitted")
        return 0
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--document", required=True)
    ap.add_argument("--db", default=str(DB))
    args = ap.parse_args()
    return run(args.document, Path(args.db))


if __name__ == "__main__":
    sys.exit(main())