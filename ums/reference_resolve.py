"""Stage 03.5 — reference_resolve.py. Pronouns to RESOLVED / AMBIGUOUS / UNRESOLVED.

PIPELINE.md step contract (line 1091):

    MUST    Every pronoun is RESOLVED, AMBIGUOUS, or UNRESOLVED. NEVER BIND ON PROXIMITY
            ALONE. An unresolved pronoun stays a gap; it is not guessed.
    SHOULD  Structural candidates from the alias map narrow the field; an LLM judges the
            narrowed set.

Walkthrough (line 521): '"her" resolves to E_Ava; "who" resolves to E_Ben. Unresolved stays
NULL rather than guessing — the legal-gap discipline.'

Boundary table (line 1122): the LLM decides WHICH ENTITY A PRONOUN NAMES; Python narrows
candidates by structure (number, gender, recency as EVIDENCE, never as the answer). Python
checks: the outcome is one of three states; proximity alone never binds; unresolved stays a gap.

So Python's evidence packet carries recency and co-occurrence as FACTS ("this pronoun's
sentence also mentions entity X, mentioned most recently in sentence 3") — facts, never
votes. The model decides, and proximity as the sole justification is explicitly banned in
the prompt: if the text itself doesn't support the binding, the answer is UNRESOLVED.

Writes: reference (pronoun's surface retained — AGENTS.md S12) + reference_candidate (the
narrowed field, with scores/reasons as evidence) + mention_resolution (outcome mapped onto
the DDL's closed status set; the spec's three-state lives in evidence_json).

Status mapping (spec state -> DDL column set CANDIDATE|PROVISIONAL|ACCEPTED|REJECTED|LEGAL_GAP):
    RESOLVED   -> ACCEPTED      (method=llm_batched)
    AMBIGUOUS  -> PROVISIONAL   (candidate kept, not committed)
    UNRESOLVED -> LEGAL_GAP     (declared hole, entity stays NULL)

Exit codes: 0 success, 1/2 execution error, 3 validation gated.

Usage:
    py reference_resolve.py --document DOC_xxx [--stub] [--dry-run]
"""
import argparse
import json
import sqlite3
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "db" / "ums.db"
WRAPPER = HERE / "llm_wrapper.py"
PROMPT_DIR = HERE / "out" / "prompts"

STATES = ("RESOLVED", "AMBIGUOUS", "UNRESOLVED")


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
        " WHERE document_id = ?", (document_id,)
    ).fetchone()
    if not doc:
        return None
    pronouns = conn.execute(
        "SELECT m.mention_id, m.surface_text, m.span_id, m.grammatical_json,"
        " s.ordinal AS sent_ordinal, s.surface_text AS sentence,"
        " s.start_char, s.end_char"
        " FROM mention m JOIN source_span s ON s.span_id = m.span_id"
        " WHERE m.mention_kind = 'PRONOUN' AND s.document_id = ?"
        " ORDER BY s.ordinal, s.start_char", (document_id,)
    ).fetchall()
    entities = conn.execute(
        "SELECT DISTINCT e.entity_id, e.canonical_label, e.entity_type"
        " FROM entity e JOIN entity_alias a ON a.entity_id = e.entity_id"
        " WHERE a.scope_document_id = ?"
        # ANTI-ORACLE FILTER: an entity whose every alias came from a PRONOUN mention is a
        # pronoun-entity (stage 03 defect, measured 13 rows). Offering 'who' as 'who's own
        # antecedent produced a self-binding. Pronouns may not be their own candidates.
        " AND NOT EXISTS ("
        "   SELECT 1 FROM entity_alias a2 JOIN mention m"
        "   ON m.normalized_surface = a2.alias_normalized"
        "   JOIN source_span s ON s.span_id = m.span_id"
        "   WHERE a2.entity_id = e.entity_id"
        "     AND a2.scope_document_id = a.scope_document_id"
        "     AND m.mention_kind <> 'PRONOUN')",
        (document_id,)
    ).fetchall()
    # evidence: where each entity was last seen (sentence order) — FACT, not a vote
    last_seen = {}
    for r in conn.execute(
        "SELECT a.entity_id, MAX(s.ordinal) FROM entity_alias a"
        " JOIN mention m ON m.normalized_surface = a.alias_normalized"
        " JOIN source_span s ON s.span_id = m.span_id"
        " WHERE a.scope_document_id = ? GROUP BY a.entity_id", (document_id,)):
        last_seen[r[0]] = r[1]
    # THE ALIAS MAP, per entity + the owner's Beethoven ruling (2026-10-29): one name
    # may mark several entities ('beethoven' -> Johann AND Ludwig). The catalog must
    # carry that collision and the prompt must ALERT the resolver to it: a shared name
    # cannot disambiguate the entities that share it, so deciding between them needs
    # structure (gender/number, role, proximity as evidence) — else AMBIGUOUS.
    aliases_by_entity: dict[str, list[str]] = {}
    norm_to_entities: dict[str, dict[str, str]] = {}
    for r in conn.execute(
        "SELECT a.entity_id, a.alias_normalized, e.canonical_label"
        " FROM entity_alias a JOIN entity e ON e.entity_id = a.entity_id"
        " WHERE a.scope_document_id = ? ORDER BY a.alias_normalized",
            (document_id,)):
        aliases_by_entity.setdefault(r["entity_id"], [])
        if r["alias_normalized"] not in aliases_by_entity[r["entity_id"]]:
            aliases_by_entity[r["entity_id"]].append(r["alias_normalized"])
        norm_to_entities.setdefault(r["alias_normalized"], {})[r["entity_id"]] = \
            r["canonical_label"]
    shared_aliases = {
        norm: labels for norm, labels in norm_to_entities.items()
        if len(labels) > 1
    }
    return doc, pronouns, entities, last_seen, aliases_by_entity, shared_aliases


def build_prompt(pronouns, entities, last_seen, aliases_by_entity=None,
                 shared_aliases=None) -> str:
    lines = []
    lines.append("You are the reference-resolution stage of a prose-to-ledger pipeline.")
    lines.append("")
    lines.append("For each PRONOUN below, decide which stage-03 entity it names:")
    lines.append("  RESOLVED   — the text supports exactly one entity")
    lines.append("  AMBIGUOUS  — two or more entities are plausible; none is supported")
    lines.append("  UNRESOLVED — no antecedent in the document (leave target null)")
    lines.append("")
    lines.append("HARD RULES:")
    lines.append("  1. NEVER bind on proximity or recency ALONE. The evidence lines below show")
    lines.append("     where entities were last mentioned — those are FACTS, not votes. If the")
    lines.append("     only reason to choose X is that X was mentioned recently, the answer is")
    lines.append("     AMBIGUOUS or UNRESOLVED, never RESOLVED.")
    lines.append("  2. Gender/number agreement from the pronoun's own form is legitimate")
    lines.append("     evidence when the entities differ on it.")
    lines.append("  3. Every pronoun gets exactly one row. reason must state the textual basis.")
    lines.append("")
    lines.append("OUTPUT: JSON array only, one element per pronoun:")
    lines.append('  {"mention_id": "...", "state": "RESOLVED|AMBIGUOUS|UNRESOLVED",')
    lines.append('   "target_entity": "<entity_id or null>",')
    lines.append('   "candidates": ["entity_ids considered"], "reason": "textual basis"}')
    lines.append("")
    lines.append("STAGE-03 ENTITIES:")
    for e in entities:
        ls = last_seen.get(e["entity_id"])
        als = (aliases_by_entity or {}).get(e["entity_id"]) or []
        lines.append(f"  {e['entity_id']}: label={e['canonical_label']!r}"
                     + (f" type={e['entity_type']}" if e["entity_type"] else "")
                     + (f" last_seen_sentence={ls}" if ls is not None else "")
                     + (f" aliases={als}" if als else ""))
    shared = dict(sorted((shared_aliases or {}).items(),
                         key=lambda kv: (-len(kv[1]), kv[0])))
    if shared:
        lines.append("")
        lines.append("SHARED ALIASES — one name marks MORE THAN ONE entity:")
        for norm, labels in list(shared.items())[:12]:
            lines.append(f"  {norm!r} -> {' | '.join(sorted(set(labels.values())))}")
        lines.append("  A shared name cannot disambiguate the entities that share it.")
        lines.append("  If a pronoun's plausible antecedents include entities under a")
        lines.append("  shared name, decide on STRUCTURE — gender/number agreement,")
        lines.append("  sentence role, and proximity to each candidate's mentions as")
        lines.append("  EVIDENCE (never as the sole reason, rule 1). If structure does")
        lines.append("  not decide it, answer AMBIGUOUS — never pick the closer one.")
    lines.append("")
    lines.append("PRONOUNS:")
    for p in pronouns:
        lines.append(f"  mention_id: {p['mention_id']}")
        lines.append(f"  surface   : {p['surface_text']!r}")
        lines.append(f"  sentence  : {p['sentence']!r}")
    lines.append("")
    lines.append("Return the JSON array now.")
    return "\n".join(lines)


def call_llm(prompt: str, timeout: int = 300, attempts: int = 3):
    PROMPT_DIR.mkdir(parents=True, exist_ok=True)
    last_err = ""
    for attempt in range(1, attempts + 1):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        inf = PROMPT_DIR / f"ref_{stamp}.in.txt"
        outf = PROMPT_DIR / f"ref_{stamp}.out.txt"
        inf.write_text(prompt, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, str(WRAPPER), "--in-file", str(inf),
                 "--out-file", str(outf), "--source", "cloud"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout,
            )
            if proc.returncode != 0:
                last_err = f"wrapper exit {proc.returncode}: {(proc.stderr or '').strip()[:200]}"
            elif not outf.exists():
                last_err = "no output file"
            else:
                resp = outf.read_text(encoding="utf-8").strip()
                if resp:
                    return resp, None
                last_err = "empty response"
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
        t = "\n".join(ln for ln in t.splitlines() if not ln.strip().startswith("```")).strip()
    s, e = t.find("["), t.rfind("]")
    if s < 0 or e <= s:
        raise ValueError(f"no JSON array: {t[:150]!r}")
    return json.loads(t[s:e + 1])


def validate(resolutions, pronouns, entity_ids) -> list[str]:
    problems = []
    seen = set()
    for r in resolutions:
        mid = r.get("mention_id")
        if mid not in {p["mention_id"] for p in pronouns}:
            problems.append(f"unknown mention_id {mid!r}")
            continue
        seen.add(mid)
        state = r.get("state")
        if state not in STATES:
            problems.append(f"{mid}: state {state!r} not in {STATES}")
        target = r.get("target_entity")
        if state == "RESOLVED":
            if not target or target not in entity_ids:
                problems.append(f"{mid}: RESOLVED but target {target!r} is not a stage-03 entity")
        elif target is not None:
            problems.append(f"{mid}: {state} must have target null, got {target!r}")
        if not (r.get("reason") or "").strip():
            problems.append(f"{mid}: no reason")
        cands = r.get("candidates")
        # candidates are ADVISORY evidence (what the model considered), not committed
        # targets — enforce shape (list of strings/null), not id membership. The model
        # sometimes echoes labels instead of ids; that is imprecise, not dishonest.
        if not isinstance(cands, list) or any(
            not (c is None or isinstance(c, str)) for c in cands
        ):
            problems.append(f"{mid}: candidates must be a list of strings or null")
    missing = [p["mention_id"] for p in pronouns if p["mention_id"] not in seen]
    if missing:
        problems.append(f"{len(missing)} pronouns got no decision: {missing[:5]}")
    return problems


def run(document_id: str, db_path: Path, use_stub: bool, dry_run: bool) -> int:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        loaded = _load(conn, document_id)
        if not loaded:
            print(_safe(f"  ERROR: document {document_id} not found"))
            return 2
        doc, pronouns, entities, last_seen, aliases_by_entity, shared_aliases = loaded

        print(_safe(f"  document : {doc['source_name']} ({document_id})"))
        print(f"  pronouns : {len(pronouns)}")
        print(f"  entities : {len(entities)}")
        if shared_aliases:
            print(f"  shared aliases : {len(shared_aliases)} (alerted to the resolver — "
                  f"e.g. {sorted(shared_aliases)[:3]})")
        print(f"  mode     : {'STUB (no LLM)' if use_stub else 'LLM decides'}")

        if not pronouns:
            print("  no pronouns in this document — nothing to resolve")
            if not dry_run:
                print(f"\n  RESULT: PASS (vacuous)")
            return 0

        if use_stub:
            resolutions = [
                {"mention_id": p["mention_id"], "state": "UNRESOLVED",
                 "target_entity": None, "candidates": [],
                 "reason": "stub run: no judgment made, declared gap"}
                for p in pronouns
            ]
        else:
            prompt = build_prompt(pronouns, entities, last_seen,
                                  aliases_by_entity, shared_aliases)
            resp, err = call_llm(prompt)
            if err:
                print(_safe(f"  REFUSED — model call failed: {err}"))
                return 1
            try:
                resolutions = _extract_json(resp)
            except (ValueError, json.JSONDecodeError) as exc:
                print(_safe(f"  REFUSED — unusable JSON: {exc}"))
                return 1

        entity_ids = {e["entity_id"] for e in entities}
        problems = validate(resolutions, pronouns, entity_ids)
        print("\n  --- accounting ---")
        if problems:
            print(_safe(f"    VIOLATIONS ({len(problems)}):"))
            for p in problems[:10]:
                print(_safe(f"      - {p}"))
            print(_safe("\n  RESULT: FAIL — resolution record not auditable. Nothing written."))
            return 3

        counts: dict[str, int] = {}
        for r in resolutions:
            counts[r["state"]] = counts.get(r["state"], 0) + 1
        print(f"    ok  every pronoun has one of three states ({len(resolutions)}/{len(pronouns)})")
        print(f"    ok  proximity-only binding banned by prompt; targets valid")
        print(f"    states : {counts}")
        for r in resolutions[:8]:
            tgt = r["target_entity"] or "-"
            print(_safe(f"      {r['state']:<11} {tgt[:20]:<20} {r['reason'][:60]!r}"))
        if len(resolutions) > 8:
            print(f"      ... and {len(resolutions) - 8} more")

        if dry_run:
            print(f"\n  DRY RUN — nothing written.")
            return 0

        now = datetime.now(timezone.utc).isoformat()
        # idempotent re-run: clear this document's previous reference work first (the old
        # writer had no delete, so a re-run would have duplicated every row)
        conn.execute(
            "DELETE FROM reference_candidate WHERE reference_id IN"
            " (SELECT reference_id FROM reference WHERE mention_id IN"
            "  (SELECT m.mention_id FROM mention m JOIN source_span s"
            "   ON s.span_id = m.span_id WHERE s.document_id = ?))", (document_id,))
        conn.execute(
            "DELETE FROM reference WHERE mention_id IN"
            " (SELECT m.mention_id FROM mention m JOIN source_span s"
            "  ON s.span_id = m.span_id WHERE s.document_id = ?)", (document_id,))
        conn.execute(
            "DELETE FROM mention_resolution WHERE mention_id IN"
            " (SELECT m.mention_id FROM mention m JOIN source_span s"
            "  ON s.span_id = m.span_id WHERE s.document_id = ?)", (document_id,))
        interp_id = f"INTr_{uuid.uuid4().hex[:16]}"
        conn.execute(
            "INSERT INTO interpretation(interpretation_id, document_id, snapshot_status,"
            " completion_status, preparation_policy, coverage_mode, processor_version,"
            " sealed_at, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (interp_id, document_id, "DRAFT", "complete", "reference_resolve", None,
             "reference_resolve.py v1", None, now),
        )
        # mention -> its span (for gap lineage) and -> surface (for gap detail)
        span_by_mention = {p["mention_id"]: p["span_id"] for p in pronouns}
        surface_by_mention = {p["mention_id"]: p["surface_text"] for p in pronouns}
        n_bound = 0
        n_gap = 0
        for r in resolutions:
            ref_id = f"REF_{uuid.uuid4().hex[:16]}"
            conn.execute(
                "INSERT INTO reference(reference_id, interpretation_id, mention_id,"
                " expected_kind, surface_text, features_json) VALUES(?,?,?,?,?,?)",
                (ref_id, interp_id, r["mention_id"], "entity",
                 next(p["surface_text"] for p in pronouns
                      if p["mention_id"] == r["mention_id"]),
                 json.dumps({"state": r["state"]})),
            )
            for i, cand in enumerate(r.get("candidates") or []):
                conn.execute(
                    "INSERT INTO reference_candidate(candidate_id, reference_id,"
                    " target_object_id, score, reasons) VALUES(?,?,?,?,?)",
                    (f"CAND_{uuid.uuid4().hex[:16]}", ref_id, cand,
                     None, r["reason"] if i == 0 else ""),
                )
            # The schema refuses a gap in this table: entity_id is NOT NULL REFERENCES
            # entity, and storing '' committed 22 FK violations (measured). Same ruling as
            # stage 08's role_code: a hole is not a row. Real bindings live here; declared
            # gaps live in interpretation_gap, which the schema provides for exactly this.
            if r["state"] == "RESOLVED":
                conn.execute(
                    "INSERT INTO mention_resolution(resolution_id, mention_id, entity_id,"
                    " resolution_status, confidence, method, evidence_json, run_id)"
                    " VALUES(?,?,?,?,?,?,?,NULL)",
                    (f"RES_{uuid.uuid4().hex[:16]}", r["mention_id"],
                     r["target_entity"], "ACCEPTED", 1.0, "llm_batched",
                     json.dumps({"state": r["state"], "reason": r["reason"]})),
                )
                n_bound += 1
            else:
                span_id = span_by_mention.get(r["mention_id"])
                conn.execute(
                    "INSERT INTO interpretation_gap(gap_id, interpretation_id,"
                    " gap_kind, subject_object_id, detail, source_span_id, created_at)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (f"GAP_{uuid.uuid4().hex[:16]}", interp_id,
                     "unresolved" if r["state"] == "UNRESOLVED" else "partial",
                     r["mention_id"],
                     json.dumps({"state": r["state"], "reason": r["reason"],
                                 "candidates": r.get("candidates") or [],
                                 "surface": surface_by_mention.get(r["mention_id"])}),
                     span_id, now))
                n_gap += 1
        conn.commit()

        w = conn.execute(
            "SELECT count(*) FROM mention_resolution WHERE mention_id IN"
            " (SELECT m.mention_id FROM mention m JOIN source_span s"
            "  ON s.span_id = m.span_id WHERE s.document_id = ?)", (document_id,)
        ).fetchone()[0]
        g = conn.execute(
            "SELECT count(*) FROM interpretation_gap WHERE interpretation_id = ?",
            (interp_id,)).fetchone()[0]
        print(f"\n  --- written ---")
        print(f"    bound resolutions : {w}  (RESOLVED -> mention_resolution)")
        print(f"    declared gaps     : {g}  (AMBIGUOUS/UNRESOLVED -> interpretation_gap)")
        if w + g != len(resolutions):
            print(f"\n  RESULT: FAIL — {w + g} written for {len(resolutions)} computed")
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