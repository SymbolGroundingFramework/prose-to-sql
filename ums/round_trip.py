"""RT — round_trip.py. Compare rehydrated prose against the frozen source. THE SCORE.

PIPELINE.md step contract (line 1101):

    MUST    Compares rehydrated against the FROZEN SOURCE. Reports critical loss as a
            FINDING, not a crash — a loss means the instrument worked.
    SHOULD  Two instruments: preservation (did what we stored come back?) and
            discrimination (do different meanings get different shapes?).

The exit-code contract (line 1190): exit 4 = critical semantic loss found — "No. This is
the product working. Record it and complete the run." So this script exits 4 when a
critical fires, and 4 is NOT a failure of the run.

Boundary (line 1132): the LLM decides nothing; the FINDING is accounting. Scoring may use
embeddings (a model's similarity judgment) — not used here: v1's metrics are string/structure
accounting over the two texts and the ledger, with every metric NAMED for what it is:

  surface          difflib ratio of source vs rehydrated character sequences (lexical shape)
  structure        (paragraph-count match + sentence-count ratio) / 2
  meaning_proxy    content-word F1: every alphabetic source token not in the rehydrator's
                   OWN stop-word list... NO. L8 forbids word lists — instead: recall over
                   the ledger's OWN stored surfaces (participant surfaces, predicate
                   surfaces, negation surfaces) present in the output. The ledger is the
                   claim inventory; "did the stored claims' words come back" is preservation,
                   named honestly as meaning_proxy (lexical), NOT semantic adequacy.
  sentence_order   covered sentence groups / total (from the rehydrate report) blended with
                   paragraph match — order key accounting.

CRITICAL CHECKS (all echo-based — the stored surface string must appear in the output;
language-neutral because the probe IS the source's own string):
  participant_loss   every entity's canonical_label / NP surface from the ledger absent
  tense_drift        a stored predicate_surface absent from the output (source-faithful mode)
  negation_lost      a stored negation_surface absent (polarity=negative claims)
  voice_flattened_*  a stored passive_aux... -> UMS schema lacks passive_aux_surface; use
                     voice=passive claims whose stored participant order flipped? v1 honest
                     version: voice=passive claim whose stored surface absent is covered by
                     tense_drift; a TRUE voice check needs the aux echo, which the ledger
                     does not hold (named gap G-AUX) — reported UNCHECKED, not passed.
  claim_loss         from the rehydrate coverage report (missing claim_ids)
  stance_promoted    UNCHECKED: G-STANCE (no stance column) — reported, never faked green.

DISCRIMINATION: pairwise ledger-shape distinctness across all documents — two documents with
identical (predicate, roles) multisets would mean the ledger cannot tell them apart.

Usage:
    py round_trip.py --document DOC_xxx
"""
import argparse
import difflib
import json
import re
import sqlite3
import sys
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


def ledger_probes(conn, document_id: str) -> dict:
    """The stored surfaces that must come back — the preservation probes.

    H4 gap-exclusion (L6): a surface named ONLY in a DECLARED GAP is not promised —
    the renderer is forbidden from inventing gap content (rule 7), so demanding its
    echo makes the judge contradict the law. Measured: FX9's 'the sources' sat in 5
    gap details with zero resolved spokes. Rule: exclude a probe iff it is gap-named
    AND not carried by any resolved spoke (spoke-carried = promised, gap or not).
    """
    entity_labels = [r[0] for r in conn.execute(
        "SELECT DISTINCT e.canonical_label FROM entity e"
        " JOIN entity_alias a ON a.entity_id = e.entity_id"
        " WHERE a.scope_document_id = ? AND e.canonical_label IS NOT NULL",
        (document_id,))]
    np_surfaces = [r[0] for r in conn.execute(
        "SELECT DISTINCT surface_text FROM noun_phrase WHERE document_id = ?"
        " AND surface_text IS NOT NULL", (document_id,))]

    # gap-named surfaces (detail JSON's surface field) vs promised (resolved spokes)
    import json as _json
    gap_named: set = set()
    for g in conn.execute(
            "SELECT g.detail FROM interpretation_gap g"
            " JOIN source_span s ON s.span_id = g.source_span_id"
            " WHERE s.document_id = ?", (document_id,)):
        try:
            det = _json.loads(g["detail"] or "{}")
        except _json.JSONDecodeError:
            continue
        if det.get("surface"):
            gap_named.add(str(det["surface"]).casefold())
    spoke_carried: set = set()
    for r in conn.execute(
            "SELECT DISTINCT COALESCE(e.canonical_label, np.surface_text, '') AS lbl"
            " FROM synapse_participant sp"
            " JOIN synapse sy ON sy.synapse_id = sp.synapse_id"
            " LEFT JOIN entity e ON sp.target_kind = 'entity'"
            "   AND e.entity_id = sp.target_resource_id"
            " LEFT JOIN noun_phrase np ON sp.target_kind = 'noun_phrase'"
            "   AND np.noun_phrase_id = sp.target_resource_id"
            " WHERE sy.document_id = ? AND sp.role_code <> 'UNRESOLVED'"
            "   AND COALESCE(e.canonical_label, np.surface_text, '') <> ''",
            (document_id,)):
        spoke_carried.add(r[0].casefold())

    # --- probe precision (round 54, torture's 10 findings decomposed) ---------
    # (1) UNPROMISED: D43 lawfully exempts verbless retained fragments from
    # coverage (11 such sentences on torture: "(Crosstalk.)", "Caption: Figure 1",
    # "Second, timing") — nothing claims them, so nothing can render them; their
    # entity labels are NOT promised. Mirror of the round-20 gap-exclusion.
    claimless = []
    for s in conn.execute(
            "SELECT span_id, start_char, end_char FROM source_span"
            " WHERE document_id = ? AND span_kind = 'sentence'", (document_id,)):
        if not conn.execute("SELECT 1 FROM predication WHERE span_id = ? LIMIT 1",
                            (s["span_id"],)).fetchone():
            claimless.append((s["start_char"], s["end_char"]))

    def _in_claimless(a, b) -> bool:
        return any(pa <= a and b <= pb for pa, pb in claimless)

    excluded_unpromised = []
    kept_labels = []
    for lab in entity_labels:
        ms = conn.execute(
            "SELECT msp.start_char, msp.end_char FROM entity e"
            " JOIN entity_alias a ON a.entity_id = e.entity_id"
            " JOIN mention ms ON ms.normalized_surface = a.alias_normalized"
            " JOIN source_span msp ON msp.span_id = ms.span_id"
            " JOIN source_span s ON s.span_id = ms.span_id AND s.document_id = ?"
            " WHERE a.scope_document_id = ? AND e.canonical_label = ?",
            (document_id, document_id, lab)).fetchall()
        if ms and all(_in_claimless(r["start_char"], r["end_char"]) for r in ms):
            excluded_unpromised.append(lab)
        else:
            kept_labels.append(lab)
    entity_labels = kept_labels

    # (2) ALIASES: an entity may be rendered by ANY of its local mentions ("twelve
    # judges" renders plural while the canonical label is 'JUDGE') — probing the
    # canonical label alone false-positives; the alias SET (ledger data, L9-legal)
    # travels to the run, which checks presence against any member.
    alias_map = {}
    for r in conn.execute(
            "SELECT DISTINCT e.canonical_label, a.alias_surface FROM entity e"
            " JOIN entity_alias a ON a.entity_id = e.entity_id"
            " WHERE a.scope_document_id = ? AND e.canonical_label IS NOT NULL",
            (document_id,)):
        alias_map.setdefault(r["canonical_label"], set()).add(r["alias_surface"])

    # round-20 GAP exclusion (kept: gaps are declared, not promised)
    def keep(lbl) -> bool:
        low = str(lbl).casefold()
        return not (low in gap_named and low not in spoke_carried)

    excluded_gap = [x for x in (entity_labels + np_surfaces) if not keep(x)]
    entity_labels = [x for x in entity_labels if keep(x)]
    np_surfaces = [x for x in np_surfaces if keep(x)]
    excluded = excluded_gap + excluded_unpromised
    predicates = [r[0] for r in conn.execute(
        "SELECT DISTINCT predicate_surface FROM synapse WHERE document_id = ?"
        " AND predicate_surface IS NOT NULL", (document_id,))]
    negations = [r[0] for r in conn.execute(
        "SELECT DISTINCT negation_surface FROM synapse WHERE document_id = ?"
        " AND negation_surface IS NOT NULL AND negation_surface <> ''",
        (document_id,))]
    passive_claims = conn.execute(
        "SELECT count(*) FROM synapse WHERE document_id = ? AND voice = 'passive'",
        (document_id,)).fetchone()[0]
    # G-AUX upgrade (round 50): the ledger's passive predicate_surface CARRIES the
    # passive morphology ("was replaced") — surface echo (the probes below) IS voice
    # preservation for free-text surfaces, so voice_flattened is computable without
    # a passive_aux_surface column: collect the passive surfaces for the check.
    passive_surfaces = [r[0] for r in conn.execute(
        "SELECT predicate_surface FROM synapse WHERE document_id = ?"
        " AND voice = 'passive' AND predicate_surface IS NOT NULL"
        " AND predicate_surface <> ''", (document_id,))]
    shape = conn.execute(
        """SELECT group_concat(x, char(10)) FROM (
              SELECT predicate || ':' || (SELECT group_concat(role_code, '+')
                  FROM synapse_participant sp WHERE sp.synapse_id = sy.synapse_id) AS x
              FROM synapse sy WHERE sy.document_id = ?
              ORDER BY predicate, x)""",
        (document_id,)).fetchone()[0] or ""
    return {"entities": entity_labels, "noun_phrases": np_surfaces,
            "predicates": predicates, "negations": negations,
            "alias_map": {k: sorted(v) for k, v in alias_map.items()},
            "passive_claims": passive_claims,
            "passive_surfaces": passive_surfaces, "shape": shape,
            "excluded_gap_only": excluded}


def run(document_id: str, db_path: Path) -> int:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row  # without this fetchone() returns tuples and
    # doc["source_name"] raises TypeError — measured on the first RT run
    try:
        doc = conn.execute(
            "SELECT source_name, raw_text FROM document WHERE document_id = ?",
            (document_id,)).fetchone()
        if not doc:
            print(_safe(f"  ERROR: document {document_id} not found"))
            return 2
        slug = _slug(doc["source_name"])
        rehy_path = OUT_DIR / f"10_rehydrated_{slug}.txt"
        report_path = OUT_DIR / f"10_rehydrated_{slug}.report.json"
        if not rehy_path.exists():
            print(_safe(f"  ERROR: {rehy_path.name} not found — run stage 10 first"))
            return 2

        source = doc["raw_text"]  # the frozen source — THIS stage may read it
        rehy = rehy_path.read_text(encoding="utf-8")
        report = json.loads(report_path.read_text(encoding="utf-8")) \
            if report_path.exists() else {}
        probes = ledger_probes(conn, document_id)

        print(_safe(f"  document : {doc['source_name']} ({document_id})"))
        print(f"  source   : {len(source):,} chars   rehydrated: {len(rehy):,} chars")
        print(f"  ledger   : {len(probes['predicates'])} distinct predicates, "
              f"{len(probes['entities'])} entity labels, "
              f"{probes['passive_claims']} passive claims")

        # --- instruments ------------------------------------------------------
        surface = difflib.SequenceMatcher(None, source, rehy).ratio()

        src_paras = [p for p in source.split("\n\n") if p.strip()]
        out_paras = [p for p in rehy.split("\n\n") if p.strip()]
        src_sents = max(1, len(re.findall(r"[.!?]+(?:\s|$)", source)))
        out_sents = max(1, len(re.findall(r"[.!?]+(?:\s|$)", rehy)))
        struct = ((1.0 if len(src_paras) == len(out_paras)
                   else min(len(src_paras), len(out_paras))
                   / max(len(src_paras), len(out_paras)))
                  + (min(src_sents, out_sents) / max(src_sents, out_sents))) / 2

        # preservation probes — token-sequence presence, ONE HOME: rehydrate's
        # surface_present (stage and judge share the normalizer so they can never
        # disagree; substring-on-raw-text failed on sentence relocation per L644).
        from rehydrate import surface_present

        def present(s: str) -> bool:
            return surface_present(rehy, s)

        # alias-aware presence (round 54): a label counts present if the render
        # carries ANY doc-scoped alias of its entity ("twelve judges" for label
        # 'JUDGE'); falls back to the canonical label itself.
        from rehydrate import surface_present as _sp
        alias_map = probes.get("alias_map") or {}

        def present_any(label: str) -> bool:
            if _sp(rehy, label):
                return True
            return any(_sp(rehy, a) for a in (alias_map.get(label) or [])
                       if a and len(a) > 1)

        missing_entities = [e for e in probes["entities"] if not present_any(e)]
        # entity labels are alias-map surfaces (may include variants) — count recall
        ent_recall = (1.0 - len(missing_entities) / len(probes["entities"])) \
            if probes["entities"] else 1.0
        missing_pred = [p for p in probes["predicates"] if not present(p)]
        pred_recall = (1.0 - len(missing_pred) / len(probes["predicates"])) \
            if probes["predicates"] else 1.0
        missing_neg = [n for n in probes["negations"] if not present(n)]
        neg_recall = (1.0 - len(missing_neg) / len(probes["negations"])) \
            if probes["negations"] else 1.0

        # meaning_proxy: weighted preservation of the ledger's own claim-bearing surfaces
        meaning_proxy = 0.5 * ent_recall + 0.3 * pred_recall + 0.2 * neg_recall

        cover_ok = report.get("coverage_ok", False)
        coverage_ratio = report.get("rendered_claims", 0) / max(1, report.get("ledger_claims", 1))
        order_metric = coverage_ratio if cover_ok else coverage_ratio * 0.5

        composite = (surface + struct + meaning_proxy + order_metric) / 4

        # --- criticals (findings, exit 4) -------------------------------------
        critical = {}
        checks_run = []

        if report.get("missing"):
            critical["claim_loss"] = True
            checks_run.append(("claim_loss", True,
                               f"{len(report['missing'])} claim ids not rendered"))
        else:
            critical["claim_loss"] = False
            checks_run.append(("claim_loss", False, "all claims rendered"))

        if missing_entities:
            critical["participant_loss"] = True
            checks_run.append(("participant_loss", True,
                               f"missing surfaces: {missing_entities[:3]}"))
        else:
            critical["participant_loss"] = False
            checks_run.append(("participant_loss", False,
                               "all entity surfaces echoed"))

        if missing_pred:
            critical["tense_drift"] = True
            checks_run.append(("tense_drift", True,
                               f"stored predicate surfaces absent: {missing_pred[:3]}"))
        else:
            critical["tense_drift"] = False
            checks_run.append(("tense_drift", False,
                               "all predicate surfaces echoed"))

        if missing_neg:
            critical["negation_lost"] = True
            checks_run.append(("negation_lost", True,
                               f"stored negation surfaces absent: {missing_neg[:3]}"))
        else:
            critical["negation_lost"] = False
            checks_run.append(("negation_lost", False,
                               "all negation surfaces echoed"))

        # voice_flattened: UPGRADED to a real check (round 50) — a passive claim's
        # predicate_surface contains its passive morphology, and surface echo below
        # verifies presence, so an ABSENT passive surface = the render could not have
        # kept the voice (G-AUX's missing column turned out unnecessary: the surface
        # IS the carrier). Honest scope: presence, not word-order reconstruction.
        missing_passive = [p for p in probes.get("passive_surfaces", [])
                           if not present(p)]
        if probes.get("passive_surfaces"):
            if missing_passive:
                critical["voice_flattened"] = True
                checks_run.append(("voice_flattened", True,
                                   f"passive surface(s) absent from output: "
                                   f"{missing_passive[:2]}"))
            else:
                critical["voice_flattened"] = False
                checks_run.append(("voice_flattened", False,
                                   f"all {len(probes['passive_surfaces'])} passive"
                                   f" predicate surfaces echoed (morphology carries voice)"))
        else:
            critical["voice_flattened"] = False
            checks_run.append(("voice_flattened", False,
                               "no passive claims in this ledger"))

        # unchecked-by-design (never faked green)
        unchecked = [
            ("stance_promoted", "stance column now EXISTS in the ledger, but the render"
                                " has no stance instruction and no output-side detector"
                                " — a judgment question; computing it would need an LLM"
                                " judge, so it stays UNCHECKED, not passed"),
        ]

        # --- discrimination: pairwise ledger-shape distinctness ---------------
        all_docs = conn.execute(
            "SELECT document_id, source_name FROM document ORDER BY source_name").fetchall()
        shapes = {}
        for d in all_docs:
            if d[0] == document_id:
                shapes[d["source_name"]] = probes["shape"]
            else:
                p2 = ledger_probes(conn, d[0])
                shapes[d["source_name"]] = p2["shape"]
        names = list(shapes)
        collisions = []
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                if shapes[names[i]] and shapes[names[i]] == shapes[names[j]]:
                    collisions.append((names[i], names[j]))
        disc = 1.0 - (len(collisions) / max(1, len(names) * (len(names) - 1) / 2))

        # --- report -------------------------------------------------------------
        fired = [k for k, v in critical.items() if v]
        print(f"\n  --- instruments ---")
        print(f"    surface        : {surface:.4f}   (difflib char ratio — LEXICAL shape)")
        print(f"    structure      : {struct:.4f}   (paragraph + sentence count agreement)")
        print(f"    meaning_proxy  : {meaning_proxy:.4f}   "
              f"(entity {ent_recall:.2f} / pred {pred_recall:.2f} / neg {neg_recall:.2f} "
              f"surface recall — LEXICAL preservation, not semantic adequacy)")
        print(f"    order          : {order_metric:.4f}   (claim coverage accounting)")
        print(f"    composite      : {composite:.4f}   (unweighted mean of the four)")
        print(f"    discrimination: {disc:.4f}   "
              f"({len(names)} ledgers, {len(collisions)} shape collisions)")
        print(f"\n  --- criticals (a fire = FINDING, exit 4) ---")
        for name, fired_flag, detail in checks_run:
            mark = "FIRED" if fired_flag else "ok   "
            print(_safe(f"    {mark} {name:<18} {detail}"))
        for name, why in unchecked:
            print(_safe(f"    CHECK {name:<16} UNCHECKED — {why}"))

        result = {
            "stage": "RT", "document_id": document_id,
            "surface": round(surface, 4), "structure": round(struct, 4),
            "meaning_proxy": round(meaning_proxy, 4),
            "order": round(order_metric, 4),
            "composite": round(composite, 4),
            "discrimination": round(disc, 4),
            "critical": critical,
            "unchecked": {n: w for n, w in unchecked},
            "missing_entity_surfaces": missing_entities,
            "excluded_gap_only": probes.get("excluded_gap_only", []),
            "missing_predicate_surfaces": missing_pred,
            "missing_negation_surfaces": missing_neg,
            "status": "FAIL" if fired else "PASS",
        }
        out_path = OUT_DIR / f"11_round_trip_{slug}.json"
        out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False),
                            encoding="utf-8")
        print(f"\n  report   : {out_path.name}")

        if fired:
            print(_safe(f"\n  RESULT: CRITICAL LOSS — {fired}"))
            print("  EXIT 4: the instrument worked. Record it and complete the run.")
            return 4
        print(f"\n  RESULT: PASS — no critical loss")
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