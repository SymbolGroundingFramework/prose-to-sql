"""Stage 05 — compose.py. Groups where C15 is nameable; typed links; anchor key as LINK.

PIPELINE.md step contract (line 1093):

    MUST    Groups open only where C15 is nameable — boundary, type, order, parent. Links
            are TYPED. Nesting is NOT re-derived: step 04 owns it.
    SHOULD  Typed links for NESTED_IN, PRECEDES, CAUSES; the anchor key is written as a LINK.

Walk-through (line 583-587): seven claims from one sentence → NO group (C15 cannot name
four fields for an island); ONE NESTED_IN for the relative clause with method on the link;
one anchor-key link per fused phrase: source = phrase, target = anchor entity, method
`unpacked_from`.

C15 (line 2025): name all four — boundary, type (one reason), order (source-relative),
target — or do not open. Minimum-sufficient-semantics: compile only what the source
licenses; a lone predication stays ungrouped.

Boundary table (line 1124): the LLM decides WHETHER C15 IS NAMEABLE (a world-ish grouping
is a judgment). Python checks: links typed; nesting not duplicated; anchor key as a LINK.
Nesting comes from stage 04's recorded parent_predication_id — re-reading it as a link is
copying a fact, not re-deriving one.

OUTPUT: a JSONL artifact per document (out/compose_<doc>.jsonl), NOT database rows. The
script list says stage 05 "writes groups + typed links" and stage 08 is "the only writer"
to the ledger — group_member/semantic_link rows are materialized at 08, where synapse ids
exist. This stage's artifact keys on predication ids.

Link inventory this stage emits (all Python-computed from recorded facts — no LLM):
  * NESTED_IN  source=parent predication, target=child, method = the parser's clause dep
               when the child's start matches a clause candidate (structural), else
               'unmarked'. Never re-derived: parent_predication_id IS the fact.
  * anchor     source=fused_phrase_id, target=anchor_entity_id, link_type=PART_OF,
               family=part_whole, method='unpacked_from' — the walk-through's FP2→E_book.
               Only for fused phrases that carry an anchor (a LEGAL_GAP anchor emits no
               link; a declared hole cannot be a stored edge).

Exit codes: 0 success, 1/2 execution error, 3 validation gated.

Usage:
    py compose.py --document DOC_xxx [--stub] [--dry-run]
"""
import argparse
import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "db" / "ums.db"
WRAPPER = HERE / "llm_wrapper.py"
PROMPT_DIR = HERE / "out" / "prompts"
OUT_DIR = HERE / "out"

# Fallback only — `run()` reads the seeded table (group_kind_type) and refuses when it is
# empty. A validator with its own copy of a closed vocabulary keeps passing after the table
# changes; that is the second home these tables exist to remove. Do not extend this tuple.
GROUP_KINDS_CLOSED = (
    "document", "section", "paragraph", "list", "legal_section", "legal_clause",
    "dialogue_turn", "quotation_block", "sequence", "procedure", "timeline",
    "condition_bundle", "alternative_set", "contrast_set", "argument",
    "evidence_bundle", "unclassified_coordination", "causal_chain", "series",
)


def load_group_kinds(conn) -> tuple[str, ...]:
    """The closed group kinds, read from the seeded table (PIPELINE.md line 1903).

    Refusing on an empty table matters here more than elsewhere: a group kind is C15's "one
    reason", so if the vocabulary is empty every group is either unnameable or wrongly named,
    and the run would silently lose its composition record (L6).
    """
    rows = [r[0] for r in conn.execute(
        "SELECT group_kind FROM group_kind_type ORDER BY group_kind")]
    if not rows:
        raise RuntimeError(
            "group_kind_type is empty — run ums/init_db.py first. Without it every group is "
            "either unnameable or named off-canon.")
    return tuple(rows)


def _safe(text: str) -> str:
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(enc, "replace").decode(enc, "replace")


def _load(conn, document_id):
    doc = conn.execute(
        "SELECT document_id, source_name, language_code, raw_text FROM document"
        " WHERE document_id = ?", (document_id,)).fetchone()
    if not doc:
        return None
    preds = conn.execute(
        """SELECT p.predication_id, p.parent_predication_id, p.sentence_ordinal,
                  p.nesting_method,
                  s.ordinal AS sent_ord, s.start_char, s.end_char,
                  vo.lemma, vo.mood, vo.predicate_kind, s.span_id,
                  sp.surface_text AS claim_text
           FROM predication p
           JOIN source_span s ON s.span_id = p.span_id
           JOIN predicate_occurrence vo ON vo.predicate_id = p.predicate_id
           JOIN source_span sp ON sp.span_id = vo.span_id
           WHERE s.document_id = ?
           ORDER BY s.ordinal, p.sentence_ordinal, p.predication_id""",
        (document_id,)).fetchall()
    fps = conn.execute(
        """SELECT f.fused_phrase_id, f.anchor_entity_id, f.relation_type, f.burst_count,
                  f.phrase_text, f.source_span_id
           FROM fused_phrase f WHERE f.document_id = ?
           ORDER BY f.fused_phrase_id""", (document_id,)).fetchall()
    # clause candidates: parser dep labels for method attribution (structural, from stage 02
    # territory — recomputed here the same way stage 04 did, one parser pass)
    paras = conn.execute(
        """SELECT span_id, ordinal, start_char, end_char FROM source_span
           WHERE document_id = ? AND span_kind = 'paragraph' ORDER BY ordinal""",
        (document_id,)).fetchall()
    sents = conn.execute(
        """SELECT span_id, ordinal, start_char, end_char FROM source_span
           WHERE document_id = ? AND span_kind = 'sentence' ORDER BY ordinal""",
        (document_id,)).fetchall()
    return doc, preds, fps, paras, sents


def propose_group_candidates(preds, paras, sents) -> list[dict]:
    """Structural proposals for C15 — PLACES where a group could exist.

    Each carries what Python can prove without language knowledge:
      packaging_paragraph — claims inside one paragraph (boundary/order from stored spans)
      packaging_sentence  — claims inside one sentence
      procedure           — >=3 consecutive claims whose stored mood is imperative
                             (mood is stage-04's recorded fact, not a word list)
      document            — every claim (the outermost packaging target)
    The LLM says whether C15 can NAME each one; anything it rejects stays ungrouped.
    """
    def claims_in(lo, hi):
        return [p["predication_id"] for p in preds
                if lo <= p["start_char"] and p["end_char"] <= hi]

    cands = []
    for para in paras:
        ids = claims_in(para["start_char"], para["end_char"])
        if len(ids) >= 2:
            cands.append({
                "cand_id": f"para_{para['ordinal']}",
                "kind": "packaging_paragraph",
                "boundary": ids,
                "proposed_type": "paragraph",
                "target": "document",
                "basis": f"{len(ids)} claims inside paragraph {para['ordinal']}",
            })
    for sent in sents:
        ids = claims_in(sent["start_char"], sent["end_char"])
        if len(ids) >= 2:
            cands.append({
                "cand_id": f"sent_{sent['ordinal']}",
                "kind": "packaging_sentence",
                "boundary": ids,
                "proposed_type": "sequence",
                "target": None,
                "basis": f"{len(ids)} claims inside sentence {sent['ordinal']}",
            })
    # procedure: consecutive imperative claims (mood recorded by stage 04)
    run: list = []
    runs = []
    for p in preds:
        if (p["mood"] or "").lower() == "imperative":
            run.append(p["predication_id"])
        else:
            if len(run) >= 3:
                runs.append(list(run))
            run = []
    if len(run) >= 3:
        runs.append(run)
    for i, ids in enumerate(runs):
        cands.append({
            "cand_id": f"proc_{i}",
            "kind": "procedure",
            "boundary": ids,
            "proposed_type": "procedure",
            "target": "document",
            "basis": f"{len(ids)} consecutive claims with recorded mood=imperative",
        })
    if len(preds) >= 4:
        cands.append({
            "cand_id": "whole_doc",
            "kind": "packaging_document",
            "boundary": [p["predication_id"] for p in preds],
            "proposed_type": "document",
            "target": None,
            "basis": "all claims in the document",
        })
    return cands


def build_prompt(preds, cands) -> str:
    lines = []
    lines.append("You are the COMPOSITION stage of a prose-to-ledger pipeline.")
    lines.append("")
    lines.append("C15 — a group opens only if ALL FOUR fields can be named:")
    lines.append("  boundary : which claims are in")
    lines.append("  type     : ONE reason (a closed kind)")
    lines.append("  order    : source-relative position")
    lines.append("  target   : the larger object it sits in, or the document")
    lines.append("")
    lines.append("Closed group kinds: " + " ".join(GROUP_KINDS_CLOSED))
    lines.append("")
    lines.append("For each CANDIDATE below answer nameable: true or false.")
    lines.append("  - false when the boundary is merely adjacency (claims that share a sentence")
    lines.append("    but not a purpose are NOT a group — they stay ungrouped islands).")
    lines.append("  - false when you cannot state ONE reason (type) that covers exactly the")
    lines.append("    boundary.")
    lines.append("  - A lone predication or a coincidence of position is never a group.")
    lines.append("  - You may correct the proposed_type to any closed kind that fits better.")
    lines.append("")
    lines.append("OUTPUT: JSON array only:")
    lines.append('  {"cand_id": "...", "nameable": true|false,')
    lines.append('   "type": "<closed kind or null>", "target": "<cand_id|document|null>",')
    lines.append('   "reason": "the one reason, or why not"}')
    lines.append("")
    lines.append("CANDIDATES:")
    for c in cands:
        lines.append(f"  cand_id  : {c['cand_id']}")
        lines.append(f"  proposed : {c['proposed_type']}  ({c['kind']})")
        lines.append(f"  basis    : {c['basis']}")
        lines.append(f"  boundary : {len(c['boundary'])} claims — "
                     + ", ".join(c["boundary"][:6])
                     + ("..." if len(c["boundary"]) > 6 else ""))
        lines.append(f"  claim texts:")
        for cid in c["boundary"][:8]:
            p = next(x for x in preds if x["predication_id"] == cid)
            lines.append(f"    - {cid[:18]}: {p['claim_text']!r}")
        lines.append("")
    lines.append("Return the JSON array now.")
    return "\n".join(lines)


def call_llm(prompt: str, timeout: int = 300, attempts: int = 3):
    PROMPT_DIR.mkdir(parents=True, exist_ok=True)
    last_err = ""
    for attempt in range(1, attempts + 1):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        inf = PROMPT_DIR / f"comp_{stamp}.in.txt"
        outf = PROMPT_DIR / f"comp_{stamp}.out.txt"
        inf.write_text(prompt, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, str(WRAPPER), "--in-file", str(inf),
                 "--out-file", str(outf), "--source", "cloud"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout)
            if proc.returncode != 0:
                last_err = f"wrapper exit {proc.returncode}"
            elif outf.exists():
                resp = outf.read_text(encoding="utf-8").strip()
                if resp:
                    return resp, None
                last_err = "empty response"
            else:
                last_err = "no output file"
        except subprocess.TimeoutExpired:
            last_err = f"timeout after {timeout}s"
        finally:
            for f in (inf, outf):
                try:
                    f.unlink()
                except OSError:
                    pass
        if attempt < attempts:
            print(_safe(f"  attempt {attempt} failed ({last_err}); retrying"))
    return "", last_err


def _extract_json(text: str):
    t = text.strip()
    if t.startswith("```"):
        t = "\n".join(ln for ln in t.splitlines()
                      if not ln.strip().startswith("```")).strip()
    s, e = t.find("["), t.rfind("]")
    if s < 0 or e <= s:
        raise ValueError(f"no JSON array: {t[:150]!r}")
    return json.loads(t[s:e + 1])


def structural_links(preds, fps, document_id) -> list[dict]:
    """NESTED_IN links from stage 04's recorded parents + anchor-key links per FP.

    Copying a stored fact into a typed edge, never re-deriving it (the step contract).
    NESTED_IN method: stage 04 records the clause kind (relcl/ccomp/advcl — a parser
    fact proposed to the model, decided per claim, validated against the proposal);
    a claim whose nesting carries no kind falls back to 'recorded_parent', the honest
    label for "this edge is the parent pointer, typed."
    """
    by_id = {p["predication_id"]: p for p in preds}
    links = []
    for p in preds:
        parent = p["parent_predication_id"]
        if not parent or parent not in by_id:
            continue
        links.append({
            "link_kind": "NESTED_IN",
            "source_id": parent,
            "target_id": p["predication_id"],
            "family": "composition",
            "link_type": "NESTED_IN",
            "method": p["nesting_method"] or "recorded_parent",
            "reason": "stage 04 recorded parent_predication_id + clause kind",
        })

    for fp in fps:
        anchor = fp["anchor_entity_id"]
        if not anchor:
            continue  # a LEGAL_GAP anchor emits no stored edge
        links.append({
            "link_kind": "anchor",
            "source_id": fp["fused_phrase_id"],
            "target_id": anchor,
            "family": "part_whole",
            "link_type": "PART_OF",
            "method": "unpacked_from",
            "reason": f"fused phrase {fp['burst_count']} claims anchored here",
        })
    return links


def validate(groups, links, cands, preds, fps, closed_kinds=GROUP_KINDS_CLOSED):
    """Structural corruption vs. a vocabulary miss are different failures.

    Returns `(problems, drops)`. `problems` are refusals — the record is self-contradictory
    (unknown candidate, boundary citing claims that do not exist), and writing it would store
    a lie. `drops` are the model naming a group kind that is not in the closed list: C15 says a
    group that cannot be named does not open, so the right outcome is an ungrouped set of
    claims plus a recorded reason — not a dead document. Treating the two alike is how one
    invented word (`document_section`) killed a whole fixture at stage 05.
    """
    problems = []
    drops = []
    pred_ids = {p["predication_id"] for p in preds}
    fp_ids = {f["fused_phrase_id"] for f in fps}
    cand_ids = {c["cand_id"] for c in cands}

    seen_cand = set()
    for g in groups:
        cid = g.get("cand_id")
        if cid not in cand_ids:
            problems.append(f"group for unknown candidate {cid!r}")
            continue
        seen_cand.add(cid)
        if not g.get("nameable"):
            continue
        if g.get("type") not in closed_kinds:
            # Off-canon: the group does not open. Marked unnameable in place so the writer and
            # the counts agree with the decision, and carried in `drops` so it is reported.
            g["nameable"] = False
            g["rejected_reason"] = (
                f"group kind {g.get('type')!r} is not in the closed list; C15 requires a "
                f"nameable reason, so the claims stay ungrouped")
            drops.append(g["rejected_reason"])
            continue
        boundary = g.get("boundary")
        if not isinstance(boundary, list) or not boundary:
            problems.append(f"{cid}: empty boundary")
        else:
            bad = [b for b in boundary if b not in pred_ids]
            if bad:
                problems.append(f"{cid}: boundary cites unknown claims {bad[:3]}")
        if not (g.get("reason") or "").strip():
            problems.append(f"{cid}: no reason (C15 type must be nameable)")
        tgt = g.get("target")
        if tgt is not None and tgt != "document" and tgt not in cand_ids:
            problems.append(f"{cid}: target {tgt!r} is neither 'document' nor a group")

    named = {g["cand_id"] for g in groups
             if g.get("nameable") and g.get("cand_id") in cand_ids}
    for g in groups:
        if g.get("nameable") and g.get("target") and g["target"] not in named \
                and g["target"] != "document":
            problems.append(
                f"{g.get('cand_id')}: targets group {g['target']!r} which was not named")

    # links: typed, sources/targets exist, nesting not duplicated
    nested_seen = set()
    for l in links:
        if l["link_type"] not in ("NESTED_IN", "PART_OF"):
            problems.append(f"link type {l['link_type']!r} not typed")
        if l["link_kind"] == "NESTED_IN":
            if l["source_id"] not in pred_ids or l["target_id"] not in pred_ids:
                problems.append(f"NESTED_IN endpoints not predication ids")
            if l["target_id"] in nested_seen:
                problems.append(f"duplicate NESTED_IN for child {l['target_id']}")
            nested_seen.add(l["target_id"])
        elif l["link_kind"] == "anchor":
            if l["source_id"] not in fp_ids:
                problems.append(f"anchor link source {l['source_id']} is not a fused phrase")
            if not l["target_id"]:
                problems.append("anchor link with null target")

    # every nested predication has exactly one NESTED_IN
    expected = {p["predication_id"] for p in preds if p["parent_predication_id"]}
    missing = expected - nested_seen
    if missing:
        problems.append(f"{len(missing)} nested claims have no NESTED_IN link")

    return problems, drops


def run(document_id: str, db_path: Path, use_stub: bool, dry_run: bool) -> int:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        loaded = _load(conn, document_id)
        if not loaded:
            print(_safe(f"  ERROR: document {document_id} not found"))
            return 2
        doc, preds, fps, paras, sents = loaded
        print(_safe(f"  document : {doc['source_name']} ({document_id})"))
        print(f"  claims   : {len(preds)}   fused phrases: {len(fps)}")
        if not preds:
            print(_safe("  BAD — no claims; run stage 04 first"))
            return 1

        cands = propose_group_candidates(preds, paras, sents)
        nested = sum(1 for p in preds if p["parent_predication_id"])
        print(f"  group candidates proposed : {len(cands)} (structural only)")
        print(f"  nested claims (stage-04 fact): {nested}")
        print(f"  mode     : {'STUB (no LLM)' if use_stub else 'LLM decides'}")

        if use_stub:
            # stub: reject every group (the conservative default: islands stay islands)
            groups = [{"cand_id": c["cand_id"], "nameable": False, "type": None,
                       "target": None,
                       "reason": "stub run: no C15 judgment made"}
                      for c in cands]
        else:
            prompt = build_prompt(preds, cands)
            resp, err = call_llm(prompt)
            if err:
                print(_safe(f"  REFUSED — model call failed: {err}"))
                return 1
            try:
                groups = _extract_json(resp)
            except (ValueError, json.JSONDecodeError) as exc:
                print(_safe(f"  REFUSED — unusable JSON: {exc}"))
                return 1

        links = structural_links(preds, fps, document_id)
        # The BOUNDARY is Python's structural proposal, not the model's field to return —
        # the model judges nameability/type/target/reason only (boundary table line 1124).
        # Measured defect: the validator demanded `boundary` the prompt never requested and
        # failed 7/7 documents on "empty boundary". Merge the proposal's membership here.
        cand_by_id = {c["cand_id"]: c for c in cands}
        for g in groups:
            cid = g.get("cand_id")
            if cid in cand_by_id and not g.get("boundary"):
                g["boundary"] = cand_by_id[cid]["boundary"]

        # STRUCTURAL REPAIR (measured on FX3/FX5): the model named sentence groups that
        # target a paragraph group it simultaneously REJECTED — a dangling reference. The
        # topology is accounting, not judgment, so Python walks the chain upward and
        # retargets to the nearest stored ancestor ('document' when none), reporting each
        # repair. The model's C15 judgments themselves are untouched.
        by_cid = {g.get("cand_id"): g for g in groups if g.get("cand_id")}
        named_ids = {g["cand_id"] for g in groups
                     if g.get("nameable") and g.get("cand_id")}
        repaired = 0
        for g in groups:
            if not g.get("nameable"):
                continue
            tgt = g.get("target")
            hops = 0
            while tgt is not None and tgt != "document" and tgt not in named_ids and hops < 5:
                parent = by_cid.get(tgt)
                tgt = parent.get("target") if parent else None
                hops += 1
            final = tgt if (tgt == "document" or tgt in named_ids) else None
            final = final or "document"
            if g.get("target") != final:
                print(_safe(
                    f"    repaired target {g.get('cand_id')}: "
                    f"{g.get('target')!r} -> {final!r} (parent group was rejected)"))
                g["target"] = final
                repaired += 1
        if repaired:
            print(f"    {repaired} dangling group targets repaired (structural)")

        try:
            closed_kinds = load_group_kinds(conn)
        except RuntimeError as exc:
            print(_safe(f"  ERROR: {exc}"))
            return 3
        problems, drops = validate(groups, links, cands, preds, fps, closed_kinds)
        print("\n  --- accounting ---")
        if drops:
            print(f"    {len(drops)} group(s) did not open (C15: no nameable reason):")
            for d in drops[:6]:
                print(_safe(f"      - {d}"))
            print(f"    their claims stay ungrouped — recorded, not dropped (L6)")
        if problems:
            print(_safe(f"    VIOLATIONS ({len(problems)}):"))
            for p in problems[:12]:
                print(_safe(f"      - {p}"))
            print(_safe("\n  RESULT: FAIL — composition record incomplete. Nothing written."))
            return 3

        named = [g for g in groups if g.get("nameable")]
        rejected = [g for g in groups if not g.get("nameable")]
        print(f"    ok  every group names C15's four fields (or is rejected)")
        print(f"    ok  links typed; NESTED_IN not duplicated; anchors declared")
        print(f"    groups named : {len(named)}  rejected : {len(rejected)}")
        for g in named:
            print(_safe(f"      {g['type']:<24} {len(g.get('boundary') or [])} claims "
                        f"-> {g.get('target') or 'document'}"))
        n_nested_links = sum(1 for l in links if l["link_kind"] == "NESTED_IN")
        n_anchor_links = sum(1 for l in links if l["link_kind"] == "anchor")
        print(f"    links        : {n_nested_links} NESTED_IN + "
              f"{n_anchor_links} anchor (unpacked_from)")

        if dry_run:
            print(f"\n  DRY RUN — nothing written.")
            return 0

        OUT_DIR.mkdir(parents=True, exist_ok=True)
        slug = doc["source_name"].split("_")[0].replace(".normalized", "").replace(".txt", "")
        out_path = OUT_DIR / f"compose_{slug}.jsonl"
        now = datetime.now(timezone.utc).isoformat()
        with out_path.open("w", encoding="utf-8") as fh:
            for g in groups:
                fh.write(json.dumps({
                    "stage": "05", "record": "group", "at": now,
                    "document_id": document_id, **g}, ensure_ascii=False) + "\n")
            for l in links:
                fh.write(json.dumps({
                    "stage": "05", "record": "link", "at": now,
                    "document_id": document_id, **l}, ensure_ascii=False) + "\n")
        # read back
        n = sum(1 for _ in out_path.open(encoding="utf-8"))
        print(f"\n  --- written ---")
        print(f"    artifact : {out_path.name} ({n} records)")
        if n != len(groups) + len(links):
            print(f"\n  RESULT: FAIL — {n} records for {len(groups) + len(links)} computed")
            return 1
    finally:
        conn.close()

    print(f"\n  RESULT: PASS")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--document", required=True)
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--stub", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    return run(args.document, Path(args.db), args.stub, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())