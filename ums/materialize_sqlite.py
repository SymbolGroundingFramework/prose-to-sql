"""Stage 08 — materialize_sqlite.py. THE ONLY WRITER to the ledger.

PIPELINE.md step contract (line 1096):

    MUST    The only writer to the database. Bound SQL into the 3NF ledger. Nothing else
            writes. Every row traces to a span. Refuse partial commits.
    SHOULD  One writer module; refuse partial commits.

It turns prior artifacts into the ledger:
  predication + predicate_occurrence + synapses_<slug>.jsonl  -> synapse (34 cols, hub)
  synapses spokes                          -> noun_phrase (+ its span) and
                                              synapse_participant (the fifteen)
  compose_<slug>.jsonl links               -> semantic_link (NESTED_IN, anchor PART_OF)
  compose_<slug>.jsonl groups              -> synapse_group + group_member (C15 four fields)

GATING: refuses with exit 3 unless validation_<slug>.jsonl exists and every guard PASSes —
stage 07 gates the commit, exactly as the exit-code contract intends. Within one document's
write, everything runs inside a single transaction: any failure rolls the whole document back
(refuse partial commits).

Every row traces to a span: synapses use the predicate spans stage 04 created; noun phrases
get their own span rows over the frozen offsets; groups point at their claims' spans through
members (a group's own source_span is left NULL until a stage names one — declared below).

THREE NAMED SCHEMA GAPS this stage cannot fill (each reported, none invented):
  G-STANCE   RESOLVED (2026-10-29): `stance` now exists on synapse and materialize
             copies the stage-06 card's value; NULL = unknown, never a default.
  G-DIMS     synapse.finiteness/valency/transitivity are NOT NULL-less columns with no
             source: predicate_occurrence does not carry them and stage 04 never collected
             them (its contract listed them; my stage-04 prompt did not). Written NULL;
             closing needs a stage-04 field, not a guess here.
  G-ORDER    within-sentence claim order is not stored: predication.sentence_ordinal is the
             SENTENCE's ordinal for every claim in it, and PIPELINE.md line 2215 names
             predicate_token_index as the order key — a column SCHEMA.md's synapse lacks
             (it exists only in output/corpus.db, the pre-revision schema). Group member
             ordinals are document-order approximations until the owner restores the column.

Anchor-link mapping decision: target_kind_type has no `fused_phrase` value (closed 9, no
seed change allowed here), so the walk-through's `FP2 -PART_OF-> E_book` row is stored as
source_kind='span' (the fused phrase's own source_span_id) with evidence_json naming the
fused_phrase_id — queryable, typed, and no vocabulary was invented.

Exit codes: 0 success, 1/2 execution error, 3 validation gated.

Usage:
    py materialize_sqlite.py --document DOC_xxx
"""
import argparse
import json
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "db" / "ums.db"
OUT_DIR = HERE / "out"


def _safe(text: str) -> str:
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(enc, "replace").decode(enc, "replace")


def _slug(name: str) -> str:
    return name.split("_")[0].replace(".normalized", "").replace(".txt", "")


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def gate_on_validation(slug: str) -> tuple[bool, str]:
    """Stage 07 must have PASSED before anything may commit."""
    path = OUT_DIR / f"validation_{slug}.jsonl"
    if not path.exists():
        return False, (f"no validation report ({path.name}) — run stage 07 first; "
                       f"the commit is gated")
    rows = load_jsonl(path)
    if not rows:
        return False, f"validation report empty — refusing to commit"
    fails = [r for r in rows if r.get("status") != "PASS"]
    if fails:
        names = ", ".join(r.get("guard", "?") for r in fails)
        return False, f"validation gated: guards FAILING — {names}"
    return True, f"{len(rows)} guards PASS"


def _run_tabular(conn, document_id, doc, slug) -> int:
    """T05 for the tabular lane (TABULAR_PIPELINE_SPEC §6) — the SAME writer,
    extended for lanes, not a second home for writing.

    Why an extension and not reuse-as-is: the prose path iterates PREDICATIONS
    (measured: `if not preds: run stage 04 first`), and a tabular hub has no
    predication BY DESIGN (SCHEMA_REVISION: a fabricated lemma is the forbidden
    thing). So this path iterates the ARTIFACT's hubs instead, carries
    source_lane/source_record_id explicitly (the prose INSERT omits them, which
    is fine — their DEFAULTS are exactly 'prose'/NULL), and keys spokes by the
    hub's synapse_id. Verification is in-run: lane CHECK probes + FK check, the
    same guards SCHEMA_REVISION §4 makes the acceptance.
    """
    art = OUT_DIR / f"synapses_{slug}.jsonl"
    if not art.exists():
        print(_safe(f"  BAD — {art.name} missing; run T03 first"))
        return 1
    hubs, spokes = [], []
    for line in art.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            (hubs if r.get("record") == "hub" else spokes).append(r)
    if not hubs:
        print(_safe("  BAD — no hub candidates in artifact; run T03 first"))
        return 1

    now = datetime.now(timezone.utc).isoformat()
    run_id = f"RUN_{uuid.uuid4().hex[:12]}"
    try:
        conn.execute("BEGIN")
        # idempotent: children before parents (FK is ON for this connection)
        conn.execute(
            "DELETE FROM synapse_participant WHERE synapse_id IN"
            " (SELECT synapse_id FROM synapse WHERE document_id = ?)",
            (document_id,))
        conn.execute("DELETE FROM synapse WHERE document_id = ?", (document_id,))
        conn.execute(
            "INSERT INTO compile_run(run_id, pipeline_version, started_at,"
            " completed_at, config_json, input_path, input_sha256)"
            " VALUES(?,?,?,?,?,?,?)",
            (run_id, "ums-v1", now, None,
             json.dumps({"stage": "T05", "document": doc["source_name"]}),
             None, None))

        n_hub = n_spoke = dup = 0
        for h in hubs:
            d = h.get("dims") or {}
            kind = (d.get("synapse_kind") or "").lower()
            if conn.execute("SELECT 1 FROM synapse_kind_type WHERE synapse_kind = ?",
                            (kind,)).fetchone() is None:
                raise RuntimeError(
                    f"synapse_kind {kind!r} is not in the closed seed — refusing")
            conn.execute(
                "INSERT INTO synapse(synapse_id, predication_id, document_id,"
                " source_span_id, predicate, predicate_surface, lemma, canonical_id,"
                " synapse_kind, copula_surface, tense, aspect, voice, mood, person,"
                " grammatical_number, finiteness, valency, transitivity, modality,"
                " modal_surface, marker_text, cc_marker, polarity, is_negated,"
                " negation_surface, negation_scope_start, negation_scope_end,"
                " assertion_status, illocution, absence_status, parent_synapse_id,"
                " validation_status, stance, run_id, source_lane, source_record_id)"
                f" VALUES({','.join(['?'] * 37)})",
                (h["synapse_id"], None, h["document_id"], h["pred_span_id"],
                 h["predicate"], None, None, None, kind,
                 None, None, None, None, None, None, None, None, None, None,
                 None, None, None, None, "positive", 0, None, None, None,
                 h["assertion_status"], None, None, None,
                 "valid", h.get("stance"), run_id,
                 "tabular", h["source_record_id"]))
            n_hub += 1
        seen = set()
        for s in spokes:
            sid = s.get("synapse_id")
            if not sid:
                continue
            ukey = (sid, s["role"], s.get("target_id"), s.get("ordinal"))
            if ukey in seen:
                dup += 1          # UNIQUE(synapse, role, target, ordinal): schema's rule
                continue
            seen.add(ukey)
            conn.execute(
                "INSERT INTO synapse_participant(synapse_id, role_code, target_kind,"
                " target_resource_id, ordinal, confidence, span_id, method)"
                " VALUES(?,?,?,?,?,?,NULL,?)",
                (sid, s["role"], s["target_kind"], s.get("target_id"),
                 s.get("ordinal") or 0, 1.0, s.get("method")))
            n_spoke += 1
        conn.commit()
    except Exception as exc:                       # noqa: BLE001 — refuse, roll back, report
        conn.rollback()
        print(_safe(f"  REFUSED — {exc}"))
        return 1

    # ---- in-run verification: the delivered artifact, not the log ---------
    n_written = conn.execute(
        "SELECT count(*) FROM synapse WHERE document_id = ?"
        " AND source_lane = 'tabular'", (document_id,)).fetchone()[0]
    assert n_written == n_hub, f"wrote {n_written} for {n_hub} candidates"
    fk = conn.execute("PRAGMA foreign_key_check").fetchall()
    assert not fk, f"{len(fk)} FK violations"
    guards = {
        "prose-hub-in-record-space":
            "SELECT count(*) FROM synapse s JOIN source_span sp"
            " ON sp.span_id = s.source_span_id WHERE s.source_lane = 'prose'"
            " AND (sp.offset_space <> 'document' OR sp.span_kind = 'record')",
        "tabular-hub-without-lineage":
            "SELECT count(*) FROM synapse s LEFT JOIN source_record r"
            " ON r.record_id = s.source_record_id WHERE s.source_lane = 'tabular'"
            " AND (r.record_id IS NULL OR r.field_lineage IS NULL OR r.field_lineage = '')",
        "tabular-hub-with-staging":
            "SELECT count(*) FROM synapse s JOIN predication p"
            " ON p.predication_id = s.predication_id WHERE s.source_lane = 'tabular'",
    }
    for gname, gsql in guards.items():
        n = conn.execute(gsql).fetchone()[0]
        assert n == 0, f"P-29 guard {gname} = {n} (must be 0)"
    sample = conn.execute(
        "SELECT synapse_id, predication_id, lemma, source_record_id, predicate"
        " FROM synapse WHERE document_id = ? LIMIT 1", (document_id,)).fetchone()
    assert sample["predication_id"] is None and sample["lemma"] is None \
        and sample["source_record_id"], "lane row shape wrong on read-back"

    print(f"  hubs      : {n_written} tabular synapses (predication_id NULL, lemma NULL)")
    print(f"  spokes    : {n_spoke} written ({dup} schema-rule dups skipped)")
    print(f"  guards    : FK clean · P-29 all 0 · lane row shape ok")
    print(f"\n  RESULT: PASS (run {run_id})")
    return 0


def run(document_id: str, db_path: Path) -> int:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        doc = conn.execute(
            "SELECT document_id, source_name, language_code FROM document"
            " WHERE document_id = ?", (document_id,)).fetchone()
        if not doc:
            print(_safe(f"  ERROR: document {document_id} not found"))
            return 2
        # Tabular snapshots (T02 rows in snapshot_source) take the T05 branch with
        # the RAW table name as slug — prose _slug splits on '_' and would mangle
        # 'order_items' into 'order'. Same gate either way: validation_{slug}.jsonl.
        is_tabular = conn.execute(
            "SELECT 1 FROM snapshot_source WHERE snapshot_id = ?",
            (document_id,)).fetchone() is not None
        slug = doc["source_name"] if is_tabular else _slug(doc["source_name"])

        ok, why = gate_on_validation(slug)
        print(_safe(f"  document : {doc['source_name']} ({document_id})"))
        print(f"  gate     : {why}")
        if not ok:
            print(_safe("\n  RESULT: GATED — stage 07 has not cleared this document."))
            return 3
        if is_tabular:
            return _run_tabular(conn, document_id, doc, slug)

        # --- load artifacts --------------------------------------------------
        preds = conn.execute(
            """SELECT p.predication_id, p.parent_predication_id, p.sentence_ordinal,
                      p.assertion_status, p.predicate_id,
                      vo.* ,
                      sp.span_id AS pred_span_id, sp.surface_text AS claim_text
               FROM predication p
               JOIN predicate_occurrence vo ON vo.predicate_id = p.predicate_id
               JOIN source_span sp ON sp.span_id = vo.span_id
               WHERE sp.document_id = ?
               ORDER BY p.sentence_ordinal, p.predication_id""",
            (document_id,)).fetchall()
        if not preds:
            print(_safe("  BAD — no claims; run stage 04 first"))
            return 1
        syn = load_jsonl(OUT_DIR / f"synapses_{slug}.jsonl")
        comp = load_jsonl(OUT_DIR / f"compose_{slug}.jsonl")
        hubs = {h["predication_id"]: h for h in syn if h.get("record") == "hub"}
        spokes = [r for r in syn if r.get("record") == "spoke"]
        links = [r for r in comp if r.get("record") == "link"]
        groups = [r for r in comp if r.get("record") == "group" and r.get("nameable")]
        fps = conn.execute(
            "SELECT * FROM fused_phrase WHERE document_id = ?",
            (document_id,)).fetchall()

        print(f"  inputs   : {len(preds)} preds, {len(spokes)} spokes, "
              f"{len(links)} links, {len(groups)} groups")

        now = datetime.now(timezone.utc).isoformat()
        run_id = f"RUN_{uuid.uuid4().hex[:12]}"

        try:
            conn.execute("BEGIN")
            # --- clear prior ledger rows for this document (idempotent) -------
            # ID-SPACE FIX (measured: group_member reached 502 rows vs 210 expected —
            # nothing was ever deleted): group_member.member_id holds SYNAPSE ids
            # (member_kind='synapse'), but the old delete joined it to
            # predication.predication_id. Two different id spaces → zero matches →
            # every re-run appended a fresh copy of every group.
            # ORDER FIX (measured: FOREIGN KEY constraint failed at the group delete on
            # every re-run once groups existed): with FK enforcement on, a parent
            # (synapse_group) cannot be deleted while children (group_member) still
            # reference it. synapse_group carries no document_id, so capture the stale
            # group ids through the members FIRST, clear every child row, then the parents.
            stale_gids = [r[0] for r in conn.execute(
                "SELECT DISTINCT gm.group_id FROM group_member gm"
                " JOIN synapse sy ON sy.synapse_id = gm.member_id"
                " WHERE sy.document_id = ? AND gm.member_kind = 'synapse'",
                (document_id,)).fetchall()]
            conn.execute(
                "DELETE FROM group_member WHERE member_kind = 'synapse'"
                " AND member_id IN (SELECT synapse_id FROM synapse"
                "  WHERE document_id = ?)",
                (document_id,))
            if stale_gids:
                ph = ",".join(["?"] * len(stale_gids))
                conn.execute(
                    f"DELETE FROM group_member WHERE group_id IN ({ph})", stale_gids)
                conn.execute(
                    f"DELETE FROM synapse_group WHERE group_id IN ({ph})", stale_gids)
            conn.execute(
                "DELETE FROM semantic_link WHERE source_id IN"
                " (SELECT synapse_id FROM synapse WHERE document_id = ?)"
                " OR target_id IN (SELECT synapse_id FROM synapse"
                "  WHERE document_id = ?)"
                # anchor links are span-sourced (source_kind='span') — without this side
                # they accumulated across runs (measured: 26 links where 9 were computed)
                " OR (source_kind = 'span' AND source_id IN"
                "     (SELECT span_id FROM source_span WHERE document_id = ?))",
                (document_id, document_id, document_id))
            # role gaps this stage owns are keyed by predication; delete only those so
            # stage 03.5's pronoun gaps (keyed by mention) survive untouched — AND
            # stage-04's DECLARED-ELISION gaps (kind='elided', also keyed by
            # predication) survive: measured round 48, this doc-scoped rewrite was
            # silently eating the model's declarations the moment 08 ran.
            conn.execute(
                "DELETE FROM interpretation_gap WHERE subject_object_id IN"
                " (SELECT p.predication_id FROM predication p"
                "  JOIN source_span s ON s.span_id = p.span_id"
                "  WHERE s.document_id = ?) AND gap_kind <> 'elided'", (document_id,))
            conn.execute(
                "DELETE FROM synapse_participant WHERE synapse_id IN"
                " (SELECT synapse_id FROM synapse WHERE document_id = ?)",
                (document_id,))
            conn.execute(
                "DELETE FROM noun_phrase WHERE document_id = ?", (document_id,))
            conn.execute(
                "DELETE FROM synapse WHERE document_id = ?", (document_id,))

            conn.execute(
                "INSERT INTO compile_run(run_id, pipeline_version, started_at,"
                " config_json, input_path, input_sha256) VALUES(?,?,?,?,?,?)",
                (run_id, "ums-v1", now,
                 json.dumps({"stage": "08", "document": doc["source_name"]}),
                 None, None))

            # --- synapse rows (the hub) -------------------------------------
            # Two passes: create every row first (all parents resolvable by id), then
            # UPDATE the parent mirror — preds come in (sentence_ordinal, uuid) order, so
            # a child can precede its parent and a single-pass insert would silently null
            # parent_synapse_id on valid nests (V7's mirror must agree with the join).
            p2s: dict[str, str] = {}
            syn_rows = []
            for p in preds:
                sid = f"S_{uuid.uuid4().hex[:16]}"
                p2s[p["predication_id"]] = sid
                syn_rows.append((p, sid))
            n_synapse = 0
            n_parent_mirror = 0
            for p, sid in syn_rows:
                # synapse_kind_type seeds LOWERCASE (event, state, ...); stage 04 stored
                # predicate_kind's UPPERCASE form in predicate_occurrence.synapse_kind
                # (which has NO FK — so it passed there and fails HERE). Lower-case and
                # verify membership: an unknown kind is refused, never trusted.
                kind = (p["synapse_kind"] or p["predicate_kind"] or "").lower()
                if conn.execute("SELECT 1 FROM synapse_kind_type WHERE synapse_kind = ?",
                                (kind,)).fetchone() is None:
                    raise RuntimeError(
                        f"synapse_kind {kind!r} is not in the closed seed — refusing")
                polarity = "negative" if p["is_negated"] else "positive"
                parent = None  # set in pass 2
                # G-STANCE resolved: walkthrough line 563/394 — the stance rides the
                # stage-06 card and lands on the hub row. NULL = unknown, never guessed.
                stance = (hubs.get(p["predication_id"]) or {}).get("stance")
                conn.execute(
                    "INSERT INTO synapse(synapse_id, predication_id, document_id,"
                    " source_span_id, predicate, predicate_surface, lemma, canonical_id,"
                    " synapse_kind, copula_surface, tense, aspect, voice, mood, person,"
                    " grammatical_number, finiteness, valency, transitivity, modality,"
                    " modal_surface, marker_text, cc_marker, polarity, is_negated,"
                    " negation_surface, negation_scope_start, negation_scope_end,"
                    " assertion_status, illocution, absence_status, parent_synapse_id,"
                    " validation_status, stance, run_id)"
                # 35 columns -> 35 placeholders, built by join so the count can never
                # drift from the column list (the class of bug that failed stage 04's
                # first write: hand-counted VALUES, 17 for 18)
                f" VALUES({','.join(['?'] * 35)})",
                    (sid, p["predication_id"], document_id, p["pred_span_id"],
                     p["lemma"], p["surface_form"], p["lemma"], None,
                     kind, p["copula_surface"], p["tense"], p["aspect"],
                     p["voice"], p["mood"], p["person"], p["grammatical_number"],
                     None,  # G-DIMS: finiteness — no source column; see module docstring
                     None,  # G-DIMS: valency
                     None,  # G-DIMS: transitivity
                     p["modality"], None, None, None, polarity,
                     p["is_negated"], p["negation_surface"], None, None,
                     p["assertion_status"], None, None, parent,
                     "valid", stance, run_id))
                n_synapse += 1
            for p, sid in syn_rows:
                if p["parent_predication_id"] and p["parent_predication_id"] in p2s:
                    conn.execute(
                        "UPDATE synapse SET parent_synapse_id = ? WHERE synapse_id = ?",
                        (p2s[p["parent_predication_id"]], sid))
                    n_parent_mirror += 1
            if n_parent_mirror:
                print(f"    parent mirror set on {n_parent_mirror} synapses (V7)")

            # --- noun phrases (own spans over frozen offsets) ---------------
            np_by_key: dict[tuple, str] = {}
            n_np = 0
            for s in spokes:
                if s.get("target_kind") != "noun_phrase":
                    continue
                key = (s.get("start_char"), s.get("end_char"), s.get("surface"))
                if key in np_by_key:
                    continue
                np_id = f"NP_{uuid.uuid4().hex[:16]}"
                span_id = f"SPAN_{uuid.uuid4().hex[:16]}"
                pid = s["predication_id"]
                parent_span = p2s.get(pid)  # predicate span of the hosting claim
                pred_row = next(x for x in preds if x["predication_id"] == pid)
                conn.execute(
                    "INSERT INTO source_span(span_id, document_id, parent_span_id,"
                    " span_kind, start_char, end_char, ordinal, surface_text)"
                    " VALUES(?,?,?,?,?,?,?,?)",
                    (span_id, document_id, pred_row["pred_span_id"], "noun_phrase",
                     s["start_char"], s["end_char"], n_np, s["surface"]))
                conn.execute(
                    "INSERT INTO noun_phrase(noun_phrase_id, document_id, span_id,"
                    " head_lemma, canonical_id, part_of_speech, surface_text, prep,"
                    " grammatical_number, definiteness, determiner_surface,"
                    " quantifier_kind, exhaustivity, temporal_relation, parent_np_id,"
                    " degree, comparative_base_np_id, location_path, possessor_span,"
                    " reference_mode, cardinality_value, resolved_entity_id, confidence)"
                    # 23 columns: 6 params (?,) + canonical_id/pos NULLs inline + NULLs
                    # through resolved_entity_id (col 22) + confidence 1.0 (col 23).
                    # line 1 covers cols 1-15; line 2 = 7 NULLs (16-22) + 1.0.
                    " VALUES(?,?,?,?,NULL,NULL,?, ?,NULL,NULL,NULL,NULL,NULL,NULL,NULL,"
                    " NULL,NULL,NULL,NULL,NULL,NULL,NULL,1.0)",
                    (np_id, document_id, span_id,
                     (s.get("head_lemma") or s["surface"]), s["surface"],
                     s.get("prep")))
                np_by_key[key] = np_id
                n_np += 1

            # --- spokes -----------------------------------------------------
            n_spoke = 0
            n_gap = 0
            dup_spokes = 0
            seen_spoke = set()
            for s in spokes:
                pid = s["predication_id"]
                if pid not in p2s:
                    continue
                # UNRESOLVED is NOT a spoke: role_code REFERENCES the closed fifteen, and
                # 'UNRESOLVED' is not one of them — the FK is the schema insisting a gap is
                # not a role. interpretation_gap is the declared home (gap_kind='unresolved',
                # candidates in detail JSON, the claim's span for lineage).
                if s.get("role") == "UNRESOLVED":
                    pred_row = next(x for x in preds if x["predication_id"] == pid)
                    conn.execute(
                        "INSERT INTO interpretation_gap(gap_id, interpretation_id,"
                        " gap_kind, subject_object_id, detail, source_span_id,"
                        " created_at) VALUES(?,?, ?,?,?,?,?)",
                        (f"GAP_{uuid.uuid4().hex[:16]}", None, "unresolved", pid,
                         json.dumps({"surface": s.get("surface"),
                                     "candidates": s.get("candidates") or [],
                                     "reason": s.get("reason"),
                                     "method": s.get("method")}),
                         pred_row["pred_span_id"], now))
                    n_gap += 1
                    continue
                if s.get("target_kind") == "noun_phrase":
                    key = (s.get("start_char"), s.get("end_char"), s.get("surface"))
                    target = np_by_key.get(key)
                    if not target:
                        dup_spokes += 1
                        continue
                else:
                    target = s.get("target_id")
                ukey = (p2s[pid], s["role"], target, s.get("ordinal"))
                if ukey in seen_spoke:
                    dup_spokes += 1  # UNIQUE(synapse, role, target, ordinal) — schema's rule
                    continue
                seen_spoke.add(ukey)
                conn.execute(
                    "INSERT INTO synapse_participant(synapse_id, role_code, target_kind,"
                    " target_resource_id, ordinal, confidence, span_id, method)"
                    " VALUES(?,?,?,?,?,?,NULL,?)",
                    (p2s[pid], s["role"], s["target_kind"], target,
                     s.get("ordinal") or 0, 1.0, s.get("method")))
                n_spoke += 1

            # --- semantic links ----------------------------------------------
            n_link = 0
            fp_by_id = {f["fused_phrase_id"]: f for f in fps}
            for l in links:
                if l.get("link_type") == "NESTED_IN":
                    src = p2s.get(l["source_id"])
                    tgt = p2s.get(l["target_id"])
                    if not src or not tgt:
                        continue
                    conn.execute(
                        "INSERT INTO semantic_link(link_id, stratum, family, link_type,"
                        " source_kind, source_id, target_kind, target_id, confidence,"
                        " status, method, evidence_json, ordinal)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (f"SL_{uuid.uuid4().hex[:16]}", "discourse", "composition",
                         "NESTED_IN", "synapse", src, "synapse", tgt, 1.0, "active",
                         l.get("method") or "recorded_parent",
                         json.dumps({"reason": l.get("reason")}), 0))
                    n_link += 1
                elif l.get("link_type") == "PART_OF":
                    fp = fp_by_id.get(l["source_id"])
                    if not fp or not l.get("target_id"):
                        continue
                    # mapping decision (module docstring): no fused_phrase target_kind
                    # exists in the closed 9, so the phrase is addressed by its
                    # source_span_id and evidence_json names the fused_phrase_id.
                    conn.execute(
                        "INSERT INTO semantic_link(link_id, stratum, family, link_type,"
                        " source_kind, source_id, target_kind, target_id, confidence,"
                        " status, method, evidence_json, ordinal)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (f"SL_{uuid.uuid4().hex[:16]}", "discourse", "part_whole",
                         "PART_OF", "span", fp["source_span_id"], "entity",
                         l["target_id"], 1.0, "active", "unpacked_from",
                         json.dumps({"fused_phrase_id": l["source_id"],
                                     "reason": l.get("reason")}), 0))
                    n_link += 1

            # --- groups (C15's four fields) -----------------------------------
            n_group = 0
            g_id_by_cand: dict[str, str] = {}
            for g in groups:
                gid = f"G_{uuid.uuid4().hex[:16]}"
                g_id_by_cand[g["cand_id"]] = gid
                kind = g["type"]
                stratum = conn.execute(
                    "SELECT stratum FROM group_kind_type WHERE group_kind = ?",
                    (kind,)).fetchone()
                stratum = stratum[0] if stratum else "discourse"
                conn.execute(
                    "INSERT INTO synapse_group(group_id, group_kind, stratum,"
                    " organizing_reason, operator, completion_status, status, label,"
                    " parent_group_id, source_span_id, confidence)"
                    " VALUES(?,?,?,?,NULL,?,?,?,?,NULL,1.0)",
                    (gid, kind, stratum, g.get("reason") or "",
                     "complete", "proposed",
                     f"{kind}:{len(g.get('boundary') or [])} claims", None))
                n_group += 1
            # second pass: parent links (target cand_id -> group_id)
            for g in groups:
                gid = g_id_by_cand[g["cand_id"]]
                tgt = g.get("target")
                parent_gid = g_id_by_cand.get(tgt) if tgt and tgt != "document" else None
                if parent_gid:
                    conn.execute(
                        "UPDATE synapse_group SET parent_group_id = ? WHERE group_id = ?",
                        (parent_gid, gid))
                # members: boundary claims in document order
                ordered_pids = [p["predication_id"] for p in preds]
                boundary = sorted(g["boundary"], key=lambda x: ordered_pids.index(x)
                                  if x in ordered_pids else 9999)
                for i, bpid in enumerate(boundary):
                    sid = p2s.get(bpid)
                    if not sid:
                        continue
                    try:
                        conn.execute(
                            "INSERT INTO group_member(group_id, member_kind, member_id,"
                            " ordinal, membership_reason) VALUES(?,?,?,?,?)",
                            (gid, "synapse", sid, i, g.get("reason")))
                    except sqlite3.IntegrityError:
                        pass  # UNIQUE(group, kind, member): dual membership already present

            # NO commit yet: read-back verification runs INSIDE the transaction first.
            # (Measured defect: verifying after commit meant a count mismatch exited 1
            # with the rows already durable — a partial commit by any honest reading.)
        except Exception as exc:
            conn.rollback()
            import traceback
            traceback.print_exc()
            print(_safe(f"\n  ROLLED BACK — {type(exc).__name__}: {exc}"))
            print("  Nothing committed: refuse partial commits (step contract).")
            return 1

        # --- read back, INSIDE the transaction --------------------------------
        checks = {
            "synapse": n_synapse,
            "noun_phrase": n_np,
            "synapse_participant": n_spoke,
            "semantic_link": n_link,
            "synapse_group": n_group,
            "interpretation_gap": n_gap,
        }
        print(f"\n  --- verifying before commit (run {run_id}) ---")
        all_ok = True
        for table, computed in checks.items():
            if table == "synapse":
                got = conn.execute("SELECT count(*) FROM synapse WHERE document_id = ?",
                                   (document_id,)).fetchone()[0]
            elif table == "noun_phrase":
                got = conn.execute(
                    "SELECT count(*) FROM noun_phrase WHERE document_id = ?",
                    (document_id,)).fetchone()[0]
            elif table == "synapse_participant":
                got = conn.execute(
                    "SELECT count(*) FROM synapse_participant WHERE synapse_id IN"
                    " (SELECT synapse_id FROM synapse WHERE document_id = ?)",
                    (document_id,)).fetchone()[0]
            elif table == "semantic_link":
                # anchor links have source_kind='span' (the FP's span), not a synapse —
                # counting only synapse-sourced links would undercount and fake a BAD
                got = conn.execute(
                    "SELECT count(*) FROM semantic_link WHERE source_id IN"
                    " (SELECT synapse_id FROM synapse WHERE document_id = ?)"
                    " OR (source_kind = 'span' AND source_id IN"
                    "     (SELECT span_id FROM source_span WHERE document_id = ?))",
                    (document_id, document_id)).fetchone()[0]
            elif table == "interpretation_gap":
                # count only ROLE gaps (keyed by this doc's predication ids) — pronoun
                # gaps from stage 03.5 share the span space and are not this stage's rows,
                # and stage-04's DECLARED-ELISION gaps (kind='elided', same pid keying)
                # are deliberately preserved rows this stage neither wrote nor owns
                # (measured round 48: excluding them made read-back 1 vs computed 0
                # and refused an otherwise clean commit).
                got = conn.execute(
                    "SELECT count(*) FROM interpretation_gap WHERE"
                    " subject_object_id IN (SELECT p.predication_id FROM predication p"
                    "  JOIN source_span s ON s.span_id = p.span_id"
                    "  WHERE s.document_id = ?) AND gap_kind <> 'elided'",
                    (document_id,)).fetchone()[0]
            else:
                got = conn.execute(
                    "SELECT count(*) FROM synapse_group WHERE group_id IN"
                    " (SELECT gm.group_id FROM group_member gm JOIN synapse s"
                    "  ON s.synapse_id = gm.member_id WHERE s.document_id = ?)",
                    (document_id,)).fetchone()[0]
            mark = "ok  " if got == computed else "BAD "
            if got != computed:
                all_ok = False
            print(f"    {mark} {table:<20} computed {computed:>4} / read back {got:>4}")
        if dup_spokes:
            print(f"    note  {dup_spokes} spokes skipped by UNIQUE(synapse,role,target,"
                  f"ordinal) — schema's dedup rule")
        if not all_ok:
            conn.rollback()
            print(_safe("\n  RESULT: FAIL — read-back mismatch, ROLLED BACK"))
            print("  Nothing committed: verification runs before commit (step contract).")
            return 1

        # every row traces to a span — verify
        orphan = conn.execute(
            """SELECT count(*) FROM synapse s LEFT JOIN source_span sp
               ON sp.span_id = s.source_span_id
               WHERE s.document_id = ? AND sp.span_id IS NULL""",
            (document_id,)).fetchone()[0]
        if orphan:
            conn.rollback()
            print(_safe(f"    BAD  {orphan} synapses without a span — ROLLED BACK"))
            return 1
        print(f"    ok   every synapse traces to a span")

        # everything reconciles: NOW the transaction commits
        conn.commit()
        print(f"    ok   COMMITTED (run {run_id})")

        print(f"\n  NAMED GAPS (declared, not invented):")
        n_stance = sum(1 for p in preds
                       if (hubs.get(p["predication_id"]) or {}).get("stance"))
        if n_stance:
            print(f"    G-STANCE  resolved: {n_stance} hubs carry a stance column value")
        else:
            print("    G-STANCE  all stance values unknown (NULL) this run")
        print(f"    G-DIMS    finiteness/valency/transitivity NULL — no source column")
        print(f"    G-ORDER   within-sentence claim order unstored (see module docstring)")
        print(f"\n  RESULT: PASS")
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