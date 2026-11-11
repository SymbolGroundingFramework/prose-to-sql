"""Stage 10 — rehydrate.py. Ledger -> prose. Reads the LEDGER ONLY — never the source.

PIPELINE.md step contract (line 1099):

    MUST    Reads the ledger only — never the source text (L9). Produces prose expressing
            every claim, in the target language's grammar. LOSES NO CLAIM.
    SHOULD  One batched LLM call from facts-only records. Receives the anchor key and
            modifier ordinals so it can rebuild fused phrases from atomic claims. Python
            checks accounting. A CE-IR rendering may accompany a claim as a reading aid;
            never an input to reproduce.

The lane rule (line 1200): the database is the ONLY interface between the lanes — nothing
else crosses, and the rehydrator does not receive the source text. That is what makes the
round-trip score mean anything: if this stage could see document.raw_text it would be
reading the answer instead of reconstructing it. THIS SCRIPT NEVER QUERIES document.raw_text.

Boundary (line 1130): the LLM decides ALL of it — every word, tense, agreement, articles,
word order. Python checks coverage only: every predication rendered, exactly once; the
prompt boundary excludes the source.

The facts records carry, per sentence (document order via sentence_ordinal — the order key
that survives; G-ORDER's within-sentence order is the model's arranging judgment, which is
its call to make):
  claim id, predicate + surface, verb dims (echoed: tense/aspect/voice/mood/person/number),
  polarity with the source's OWN negation surface ('did not' -> echoed, L8),
  modality + modal surface, assertion_status (reported/denied -> render as reported speech;
  commanded -> render as directive), every spoke: role + participant surface + prep surface
  verbatim (the source's own strings are DATA to echo, not to re-derive), canonical ids,
  and the declared gaps (interpretation_gap: role unknowns and unresolved pronouns) so the
  model knows which holes exist and does not paper over them (L6).

Known limitation riding G-STANCE: stance (author_judgment) has no ledger column, and lane
rule 2 forbids reading stage-06 artifacts here — so evaluation claims like 'very
interesting' render without their marker until the owner settles stance's home. Flagged in
every report.

Exit codes: 0 success; 1 execution error (model/JSON); 3 coverage gated (a claim was lost —
the instrument working).

Usage:
    py rehydrate.py --document DOC_xxx
"""
import argparse
import json
import re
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


def _safe(text: str) -> str:
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(enc, "replace").decode(enc, "replace")


def _slug(name: str) -> str:
    return name.split("_")[0].replace(".normalized", "").replace(".txt", "")


def load_ledger(conn, document_id: str) -> dict:
    """Read facts from the LEDGER. Never touches document.raw_text (L9).

    Returns {name, language, sentences: [{ordinal, claims: [...]}], gaps: [...], total}
    """
    doc = conn.execute(
        "SELECT source_name, language_code FROM document WHERE document_id = ?",
        (document_id,)).fetchone()
    if not doc:
        return None
    # ONE query: the UMS synapse has no predicate_token_index (G-ORDER), so the
    # conditional two-query shape that guarded for it is dead — a single statement with
    # stored_text (the claim's span surface, stage-04's stored text — LEDGER data, L9-legal).
    rows = conn.execute(
        """SELECT p.predication_id, p.sentence_ordinal, p.assertion_status,
                  sy.predicate, sy.predicate_surface, sy.lemma, sy.tense, sy.aspect,
                  sy.voice, sy.mood, sy.person, sy.grammatical_number,
                  sy.polarity, sy.is_negated, sy.negation_surface, sy.modality,
                  sy.canonical_id,
                  sp.surface_text AS stored_text,
                  (SELECT group_concat(sp2.role_code || ':' ||
                       COALESCE(np.surface_text, e.canonical_label, sp2.target_resource_id) ||
                       CASE WHEN np.prep IS NOT NULL AND np.prep <> ''
                            THEN ' (prep:' || np.prep || ')' ELSE '' END, ' | ')
                   FROM synapse_participant sp2
                   LEFT JOIN noun_phrase np ON sp2.target_kind = 'noun_phrase'
                       AND sp2.target_resource_id = np.noun_phrase_id
                   LEFT JOIN entity e ON sp2.target_kind = 'entity'
                       AND sp2.target_resource_id = e.entity_id
                   WHERE sp2.synapse_id = sy.synapse_id
                   ORDER BY sp2.ordinal) AS spokes
           FROM predication p
           JOIN source_span s ON s.span_id = p.span_id
           JOIN synapse sy ON sy.predication_id = p.predication_id
           JOIN source_span sp ON sp.span_id = sy.source_span_id
           WHERE s.document_id = ?
           ORDER BY p.sentence_ordinal, p.predication_id""",
        (document_id,)).fetchall()

    gaps = conn.execute(
        """SELECT g.subject_object_id, g.gap_kind, g.detail
           FROM interpretation_gap g
           JOIN source_span s ON s.span_id = g.source_span_id
           WHERE s.document_id = ?""", (document_id,)).fetchall()

    by_sent: dict[int, list] = {}
    for r in rows:
        by_sent.setdefault(r["sentence_ordinal"], []).append(r)

    sentences = []
    for ordn in sorted(by_sent):
        claims = []
        for r in by_sent[ordn]:
            claims.append({
                "claim_id": r["predication_id"],
                "predicate": r["predicate"],
                "surface": r["predicate_surface"],
                # the claim's stored span text — stage 04's own record of what the claim
                # SAYS. Without it a claim whose spokes are all gaps gives the model
                # nothing but a lemma, and measured on FX2b it silently dropped 'a
                # pedestrian walkway' while still listing the claim id (coverage passed,
                # content vanished). Echoing stored text is source-faithful reconstruction
                # from ledger data — the same right the negation/prep surfaces have.
                "stored_text": r["stored_text"],
                "dims": (f"tense={r['tense']} aspect={r['aspect']} voice={r['voice']} "
                         f"mood={r['mood']} person={r['person']} "
                         f"number={r['grammatical_number']}"),
                "polarity": r["polarity"],
                "negation_surface": r["negation_surface"],
                "modality": r["modality"],
                "assertion_status": r["assertion_status"],
                "canonical_id": r["canonical_id"],
                "spokes": r["spokes"] or "",
            })
        sentences.append({"ordinal": ordn, "claims": claims})

    gap_rows = []
    for g in gaps:
        try:
            detail = json.loads(g["detail"] or "{}")
        except json.JSONDecodeError:
            detail = {}
        gap_rows.append({
            "subject": g["subject_object_id"], "kind": g["gap_kind"],
            "detail": detail,
        })
    return {"name": doc["source_name"], "language": doc["language_code"],
            "sentences": sentences, "gaps": gap_rows, "total": len(rows)}


def _has_token_index(conn) -> bool:
    cols = [r[1] for r in conn.execute("PRAGMA table_info(synapse)")]
    return "predicate_token_index" in cols


def build_prompt(ledger: dict, target_lang: str | None = None) -> str:
    lines = []
    lines.append("You are the REHYDRATION stage of a prose-to-ledger pipeline.")
    lines.append("You receive ONLY the ledger's facts and you must write the prose back.")
    lines.append("")
    lines.append("RULES:")
    lines.append("  1. EVERY claim must appear in the output — exactly once. No claim may be")
    lines.append("     dropped, merged away, or invented beyond these records.")
    lines.append("  2. ECHO the record's own strings: negation_surface ('did not'), prep")
    lines.append("     surfaces ('in', 'by'), participant surfaces, tense/voice/mood as the")
    lines.append("     grammar requires. Never substitute your own wording for a stored")
    lines.append("     surface — those strings are the source's, kept verbatim for you.")
    # H10/D8 (measured FX1: surface=0.263 with meaning/struct/order all ~1.0 — the
    # ONLY drag was render fumbles on imperative chains: "Cream Cream until light"
    # for "Cream the butter and sugar" (object dropped, verb doubled), "Melt the
    # MELTED chocolate" (another claim's surface bled in), "between the two round
    # pans" for "between the prepared pans". Probes passed because entity labels
    # existed somewhere in the text — the defects live BETWEEN probes. Principle,
    # not a phrase list (L8): surfaces belong to the claim that carries them.
    lines.append("  2a. Each claim keeps ITS OWN structure: render the claim's verb WITH its")
    lines.append("      own object (never drop the object, never double the verb), and never")
    lines.append("      borrow a participant phrase from a DIFFERENT claim — every echoed")
    lines.append("      surface belongs to the claim you are rendering it inside.")
    # H10/D8 (measured FX9, the last H4 residual): QUOTED/dreamed/attributed
    # fragments vanished WHOLE from renders despite two rounds of echo-feedback —
    # 'content of their character' and the rel-clause 'the sources call simply
    # Napoleon' were absent from the output, not reworded. The model treats quoted
    # material as summarizable; the rule must say it is not (instruction-land, L8:
    # a principle, not an English phrase list).
    lines.append("  2b. Material the source QUOTES or attributes — speech, dreams, writings,")
    lines.append("      claims named sources — must appear VERBATIM inside its claim: never")
    lines.append("      summarize it, truncate it, or drop a fragment of it, however short.")
    lines.append("      A quoted fragment you leave out is a claim you deleted.")
    lines.append("  3. assertion_status drives the framing: 'reported'/'denied'/'questioned'")
    lines.append("     claims are rendered INSIDE the reporting frame, never as bare fact.")
    lines.append("     'commanded' renders as a directive (imperative), not a fact.")
    # 3b (measured FX6, D8's "bolt-on reported clauses" — persisted across draws,
    # so systematic, not variance): the render FABRICATED reporters the source never
    # contains ("...compelling, AND REPORTED THAT the argument is..." for "The council
    # found the argument compelling"). An invented reporting verb is structure the
    # ledger does not hold — L6 fabrication, the same class as FX5's ghost 'happened'.
    lines.append("  3b. NEVER introduce a reporting verb the source does not contain — no")
    lines.append("      added 'and reported that', 'and said that', or similar. Frame with")
    lines.append("      the source's OWN reporting words or render without a frame;")
    lines.append("      invented reporters fabricate structure the ledger does not hold.")
    lines.append("  4. polarity=negative renders with its stored negation_surface.")
    lines.append("     modality != none renders its force ('might', 'must').")
    lines.append("  5. voice=passive stays passive — do not swap agent and patient.")
    if target_lang:
        # L9 translate lane: same ledger facts, different realization language. English
        # stays as INSTRUCTION only — never as the meaning model or a pivot (L9).
        lines.append(f"  6. TRANSLATE: write the prose in {target_lang} — the TARGET language,")
        lines.append("     not the ledger's. Every claim, same coverage rules; natural")
        lines.append("     target-language grammar (word order, articles, agreement,")
        lines.append("     connectives). English appears only in these instructions and the")
        lines.append("     fact records below — never as the output.")
    else:
        lines.append("  6. Write in the ledger's language (english). Arrange claims within a")
        lines.append("     sentence group into natural prose; claims in one group belong to one")
        lines.append("     source sentence.")
    lines.append("  7. Where a gap is listed, the ledger does not know that participant. Do")
    lines.append("     NOT invent one. Either render without it or render the pronoun as-is")
    lines.append("     if a gap row supplies it — a declared hole beats a fabricated fill.")
    lines.append("  8. Each claim carries stored_text: what stage 04 recorded the claim SAYS.")
    lines.append("     That is ledger data and it is your ground content — render every claim")
    lines.append("     using ALL of its stored_text's content (participants and all), then let")
    lines.append("     the spokes/status adjust grammar. A claim whose spokes are all gaps must")
    lines.append("     STILL render its stored_text — dropping it is silent loss.")
    lines.append("")
    lines.append("  9. PARAGRAPHS are YOUR judgment; the ledger stores none (owner ruling: no")
    lines.append("     paragraph structure is stored — you decide breaks). Keep ONE entry per")
    lines.append("     sentence group as listed, in ledger order, and set")
    lines.append('     "para_break": true on an entry when that group STARTS a new paragraph')
    lines.append("     (first entry: always true). Place breaks where ANY reader would")
    lines.append("     intuitively expect one — obvious, not clever: a shift of topic, time,")
    lines.append("     place or speaker; setup moving to consequence; a new subject taking")
    lines.append("     over. One idea group in, one paragraph out. CALIBRATION: source prose")
    lines.append("     of this length reads in paragraphs of ~3-6 sentence groups — expect")
    lines.append("     para_break=true roughly every 3rd-5th group; a block of 10+ sentences")
    lines.append("     means you under-broke (measured defect). INSIDE each entry fuse the")
    lines.append("     group's claims into natural prose — never one sentence per claim — and")
    lines.append("     nest a child claim INSIDE its host's frame ('others argue that P' as")
    lines.append("     ONE sentence, never 'others argue' plus a separate 'P was reported').")
    lines.append("")
    out_lang = target_lang or ledger.get("language") or "en"
    lines.append("OUTPUT: JSON only:")
    lines.append(f'  {{"language": "{out_lang}",')
    lines.append('   "sentences": [{"sentence_group": <ordinal>,')
    lines.append('     "para_break": true|false,   // true = this group starts a paragraph')
    lines.append('     "claim_refs": [<the claim #numbers in this group, once each>],')
    lines.append('     "text": "<the group\'s rendered prose>"}]}')
    lines.append("  Reference claims ONLY by their #number as listed below — never retype")
    lines.append("  the P_ ids (a one-character transcription slip fails the whole run).")
    lines.append("")
    lines.append("LEDGER RECORDS (facts only — the source text was never given to you):")
    claim_no = 0
    for s in ledger["sentences"]:
        lines.append("")
        lines.append(f"Sentence group {s['ordinal']}:")
        for c in s["claims"]:
            claim_no += 1
            lines.append(f"  claim #{claim_no} = {c['claim_id']}")
            lines.append(f"    stored   : {c.get('stored_text')!r}")
            lines.append(f"    predicate: {c['predicate']} (surface {c['surface']!r})")
            lines.append(f"    dims     : {c['dims']} modality={c['modality']}")
            lines.append(f"    polarity : {c['polarity']}"
                         + (f" negation={c['negation_surface']!r}"
                            if c["negation_surface"] else ""))
            lines.append(f"    status   : {c['assertion_status']}")
            lines.append(f"    id       : {c['canonical_id']}")
            if c["spokes"]:
                for spoke in str(c["spokes"]).split(" | "):
                    lines.append(f"    spoke    : {spoke}")
    if ledger["gaps"]:
        lines.append("")
        lines.append("DECLARED GAPS (do not fill these with inventions):")
        for g in ledger["gaps"]:
            lines.append(f"  {g['kind']} on {g['subject']}: "
                         f"{json.dumps(g['detail'], ensure_ascii=False)[:200]}")
    lines.append("")
    lines.append("Return the JSON now.")
    return "\n".join(lines)


def call_llm(prompt: str, timeout: int = 300, attempts: int = 3):
    PROMPT_DIR.mkdir(parents=True, exist_ok=True)
    last_err = ""
    for attempt in range(1, attempts + 1):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        inf = PROMPT_DIR / f"rehy_{stamp}.in.txt"
        outf = PROMPT_DIR / f"rehy_{stamp}.out.txt"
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
    s = t.find("{")
    e = t.rfind("}")
    if s < 0 or e <= s:
        raise ValueError(f"no JSON object: {t[:150]!r}")
    return json.loads(t[s:e + 1])


def _toks(s: str) -> list[str]:
    # Curly quotes are FOLDED AWAY, not converted to apostrophes: `'` is a token
    # character in [\w']+ so converting would make ‘the → 'the ≠ the (measured fail).
    return re.findall(r"[\w']+", s.replace("’", "").replace("‘", "").lower())


def surface_present(text: str, surface: str) -> bool:
    """Token-sequence presence — THE shared echo check (one home: this module;
    round_trip.py imports it, so the stage and its judge can never disagree).

    WHY tokens, not substring: PIPELINE L644 documents the substring FP — a surface
    relocated across a sentence break or split by a newline fails `s in text` while
    being verbatim present. Tokens with curly-quote folding absorb whitespace/newline/
    quote variance; a rewording still fails (word substitution is a real finding).

    Clitic fallback (measured torture: predicate_surface "'s" on the possessive
    chain "Bob's friend John's sister Sue…"): an apostrophe-bearing probe is SUBWORD —
    token-seq can never match it ('bob's' is one token). Such probes fall back to
    substring presence, which is exactly what a clitic is (inside another token).
    Narrow: apostrophe-bearing surfaces only; ordinary tokens keep token-sequence
    strictness.
    """
    st = _toks(surface)
    if not st:
        return False
    hay = _toks(text)
    n = len(st)
    if any(hay[i:i + n] == st for i in range(len(hay) - n + 1)):
        return True
    if "'" in surface or "’" in surface:
        return surface.replace("’", "'").casefold() in text.replace("’", "'").casefold()
    return False


def missing_surfaces(ledger: dict, out: dict, extra: list[str] | None = None) -> list[str]:
    """Ledger surfaces absent from the rendered text — the model's rule-2/rule-8
    contract made checkable (L3: Python verifies, never words). Probes = predicate
    surfaces, negation surfaces, every spoke value (the COALESCE the round-trip
    uses) PLUS `extra` = the judge's own probe set (entity labels + NP surfaces,
    lazy-imported from round_trip.ledger_probes — measured gap: FX7/FX2b/FX9 drops
    sat in entity/NP tables only, so the stage's probes missed them and no feedback
    fired; stage and judge must see the SAME surfaces or the retry is theatre).
    Skips ids and gap markers."""
    text = "\n".join((s.get("text") or "") for s in (out.get("sentences") or []))
    probes: list[str] = []
    seen: set = set()

    def add(v: str) -> None:
        v = str(v).strip()
        if v and v not in seen and v not in ("?", "LEGAL_GAP", "None", "none") \
                and not v.startswith(("ENT_", "NP_", "S_", "P_", "FP_", "G_")):
            seen.add(v)
            probes.append(v)

    for grp in ledger["sentences"]:
        for c in grp["claims"]:
            if c.get("surface"):
                add(c["surface"])
            if c.get("negation_surface"):
                add(c["negation_surface"])
            for entry in str(c.get("spokes") or "").split(" | "):
                if ":" not in entry:
                    continue
                val = entry.split(":", 1)[1]
                if " (prep:" in val:
                    val = val.split(" (prep:", 1)[0]
                add(val.strip())
    for v in (extra or []):
        add(v)
    return [p for p in probes if not surface_present(text, p)]


def _source_paragraph(conn, claim_id):
    """Paragraph span containing this claim's sentence — paragraph breaks are
    SOURCE-PRINTED structure (D41/D27: blank lines are coordinate law), so the
    join is accounting, not a rhetorical guess."""
    row = conn.execute(
        "SELECT s.start_char, s.end_char, s.document_id FROM predication p"
        " JOIN source_span s ON s.span_id=p.span_id WHERE p.predication_id=?",
        (claim_id,)).fetchone()
    if row is None:
        return None
    para = conn.execute(
        "SELECT span_id FROM source_span WHERE document_id=? AND span_kind='paragraph'"
        " AND start_char<=? AND end_char>=?"
        " ORDER BY (end_char-start_char) LIMIT 1",
        (row["document_id"], row["start_char"], row["end_char"])).fetchone()
    return para["span_id"] if para else None


def run(document_id: str, db_path: Path, dry_run: bool,
        target_lang: str | None = None) -> int:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        ledger = load_ledger(conn, document_id)
        if not ledger:
            print(_safe(f"  ERROR: document {document_id} not found"))
            return 2
        slug = _slug(ledger["name"])
        n_claims = ledger["total"]
        print(_safe(f"  document : {ledger['name']} ({document_id})"))
        print(f"  language : {ledger['language']}"
              + (f" -> {target_lang} (translate lane)" if target_lang
                 else " (reconstruct lane)"))
        print(f"  ledger   : {n_claims} claims in {len(ledger['sentences'])} sentence "
              f"groups, {len(ledger['gaps'])} declared gaps")
        print(f"  L9       : document.raw_text was NEVER queried — ledger facts only")
        if n_claims == 0:
            print(_safe("  BAD — empty ledger; run stage 08 first"))
            return 1

        # H4 root-cause fix: renders were DROPPING ledger surfaces the prompt's rule 2
        # already requires verbatim ('By all accounts', 'County Route 12', 'a decision'
        # — measured 8 findings across FX2/2b/7/9). Python checks the contract and
        # re-asks with the missing list (D1 machinery); RT stays the judge.
        base_prompt = build_prompt(ledger, target_lang)
        print(f"  prompt   : {len(base_prompt):,} chars")
        # ONE probe set with the judge (lazy import — round_trip imports this module
        # inside its own run(), so no import cycle): entity labels + NP surfaces that
        # claim spokes alone never show (measured: 5 findings hid exactly there).
        from round_trip import ledger_probes as _judge_probes
        jp = _judge_probes(conn, document_id)
        judge_surfaces = list(jp.get("entities") or []) + list(jp.get("negations") or [])
        feedback = ""
        out = None
        still_missing: list[str] = []
        for attempt in range(1, 4):
            resp, err = call_llm(base_prompt + feedback)
            if err:
                print(_safe(f"  REFUSED — model call failed: {err}"))
                return 1
            try:
                out = _extract_json(resp)
            except (ValueError, json.JSONDecodeError) as exc:
                if attempt == 3:
                    print(_safe(f"  REFUSED — unusable JSON after 3 attempts: {exc}"))
                    return 1
                print("    retry  unusable JSON — re-asking with feedback")
                feedback = (f"\n\nYour previous response was not usable JSON ({exc})."
                            f" Return the FULL corrected JSON.")
                continue
            # Echo-contract checking is RECONSTRUCT-ONLY: in translate mode (L9, A→B)
            # surfaces are legitimately TRANSLATED, not echoed — demanding English
            # surfaces in Spanish output measured 79 phantom drops x3 useless retries
            # (FX8 --to es, 2026-10-30). The judge for translate is ledger equivalence
            # (check_ledger_equiv), not surface presence.
            still_missing = ([] if target_lang else
                             missing_surfaces(ledger, out, judge_surfaces))
            if not still_missing:
                break
            feedback = ("\n\nSURFACES MISSING FROM YOUR PREVIOUS TEXT — rules 2 and 8"
                        " require echoing stored surfaces VERBATIM. Render every claim"
                        " again so each of these appears exactly:\n"
                        + "\n".join(f"  - {m!r}" for m in still_missing[:25]))
            if attempt < 3:
                print(f"    retry  attempt {attempt} dropped {len(still_missing)} "
                      f"ledger surface(s) — re-asking with feedback")
        if still_missing:
            # non-gating: RT is the judge (L6 division) — but never silent (L6)
            print(f"    note  {len(still_missing)} ledger surface(s) still absent after"
                  f" feedback: {still_missing[:5]} — round-trip will judge")

        # --- COVERAGE: every claim exactly once (Python's only check) ---------
        # Claims are referenced by #number in the prompt (the model mis-transcribed a
        # 16-hex id by one character and failed a whole run — measured FX8). Python maps
        # refs back to real ids; an unmapable ref stays visible as an unknown, never silent.
        ref_map: dict[int, str] = {}
        claim_no = 0
        for s in ledger["sentences"]:
            for c in s["claims"]:
                claim_no += 1
                ref_map[claim_no] = c["claim_id"]
        rendered_ids = []
        for s in out.get("sentences") or []:
            refs = s.get("claim_refs")
            if refs is not None:
                for r in refs:
                    mapped = ref_map.get(r) if isinstance(r, int) else None
                    rendered_ids.append(mapped if mapped else f"UNMAPPABLE_REF:{r!r}")
            else:
                rendered_ids.extend(s.get("claim_ids") or [])
        ledger_ids = [c["claim_id"] for s in ledger["sentences"] for c in s["claims"]]
        missing = [c for c in ledger_ids if rendered_ids.count(c) == 0]
        dupes = sorted({c for c in rendered_ids if rendered_ids.count(c) > 1})
        unknown = [c for c in rendered_ids if c not in ledger_ids]

        print(f"\n  --- coverage ---")
        print(f"    claims in ledger      : {len(ledger_ids)}")
        print(f"    claims rendered       : {len(rendered_ids)}")
        print(f"    sentences rendered    : {len(out.get('sentences') or [])}"
              f" / {len(ledger['sentences'])} groups")

        coverage_ok = True
        if missing:
            coverage_ok = False
            print(_safe(f"    MISSING {len(missing)} claims (silent loss): "
                        f"{[m[:20] for m in missing[:6]]}"))
        if dupes:
            coverage_ok = False
            print(_safe(f"    DUPLICATED claims: {[d[:20] for d in dupes[:6]]}"))
        if unknown:
            coverage_ok = False
            print(_safe(f"    INVENTED claim ids (not in the ledger): "
                        f"{[u[:20] for u in unknown[:6]]}"))
        if coverage_ok:
            print(f"    ok  every claim rendered exactly once — no loss, no invention")

        # Paragraph assembly: Python places the blank lines wherever the MODEL judged
        # breaks to be intuitive (para_break flag). Separating the decision (rhetorical,
        # LLM) from the mechanics (joining, Python) keeps coverage 1:1 with groups —
        # measured: asking the model to restructure entries instead made it either
        # enumerate one sentence per claim (0.67) or drop to one-sentence blocks.
        # (D41 supersedes the flag's role below: lineage-first, flag as fallback)
        blocks: list[str] = []
        _para_cache: dict = {}
        _para_seen: set = set()
        _prev_para = [None]
        for s in (out.get("sentences") or []):
            t = (s.get("text") or "").strip()
            if not t:
                continue
            # D41 (measured FX1): the model's para_break flag split a ONE-paragraph
            # recipe into 4 blocks — struct 0.625 was the ENTIRE composite gap
            # (sentences 13=13, order 1.0, surface 0.99). Paragraph breaks are
            # source-printed structure (D27 made blank lines coordinate law at
            # ingest), so on A->A the blank-line placement is Python's join work
            # (L3: mechanics), derived from the claim's own sentence's containing
            # PARAGRAPH span. The model still writes the sentences; only the
            # joining changes. Falls back to the model's flag when lookup fails.
            # D41c (measured FX7: all 4 blocks came back MODEL-FLAG): coverage has
            # TWO id paths (claim_refs #numbers OR claim_ids — the model picks), and
            # the join only read claim_ids, so refs-answering models left cids EMPTY
            # and lineage silently never fired. Resolve through ref_map too.
            cids = [c for c in (
                s.get("claim_ids")
                or [ref_map.get(r) for r in (s.get("claim_refs") or [])])
                if c]
            para = None
            for cid in cids:
                para = _para_cache.get(cid)
                if para is None and cid not in _para_seen:
                    para = _source_paragraph(conn, cid)
                    _para_seen.add(cid)
                    _para_cache[cid] = para
                if para:
                    break
            # D41b (measured FX7: paras src=2 vs out=4): prev_para must update on
            # EVERY lineage-known group (the old code only set it on a lineage
            # BREAK, so one model-flag fallback left it stale and every later
            # comparison broke wrong); every block start prints its provenance so
            # the next mismatch is diagnosed from the log, not re-derived.
            if not blocks:
                newb = True
            elif para is None:
                newb = bool(s.get("para_break"))   # lineage unknown -> model's flag
            else:
                newb = para != _prev_para[0]
            if newb:
                blocks.append(t)
                print(f"    para-join: block {len(blocks)} starts"
                      f" ({'lineage ' + para[-12:] if para else 'MODEL-FLAG'})")
            else:
                blocks[-1] += " " + t
            if para:
                _prev_para[0] = para
        prose = "\n\n".join(blocks) + "\n"
        print(f"\n  output   : {len(prose):,} chars, {len(blocks)} paragraphs")

        if not dry_run:
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            # Translate-lane artifacts are named apart from reconstruct: the A->A output
            # is the regression baseline and must not be overwritten by an A->B run (L9:
            # two lanes, two settings — one shared filename would silently merge them).
            mode = f"translated_{target_lang}" if target_lang else "rehydrated"
            out_path = OUT_DIR / f"10_{mode}_{slug}.txt"
            out_path.write_text(prose, encoding="utf-8")
            report = {
                "stage": "10", "at": datetime.now(timezone.utc).isoformat(),
                "mode": "translate" if target_lang else "reconstruct",
                "source_language": ledger["language"],
                "target_language": target_lang or ledger["language"],
                "document_id": document_id, "ledger_claims": len(ledger_ids),
                "rendered_claims": len(rendered_ids),
                "missing": missing, "duplicates": dupes, "invented": unknown,
                "gaps_declared": len(ledger["gaps"]),
                "coverage_ok": coverage_ok,
                "known_gap": "G-STANCE: stance column absent; evaluation claims "
                             "render unmarked (lane rule forbids reading artifacts)",
            }
            (OUT_DIR / f"10_{mode}_{slug}.report.json").write_text(
                json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"  wrote    : {out_path.name} (+ report json)")
            print()
            print("  --- first 400 chars ---")
            print("  " + prose[:400].replace("\n\n", "\n  ")
                  + ("..." if len(prose) > 400 else ""))

        if not coverage_ok:
            print(_safe(f"\n  RESULT: FAIL — {len(missing) + len(dupes) + len(unknown)} "
                        f"coverage violations. EXIT 3: the round trip lost a claim."))
            return 3
        print(f"\n  RESULT: PASS")
        return 0
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--document", required=True)
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--to", default=None, metavar="LANG",
                    help="target language code for the translate lane (L9), e.g. --to es; "
                         "default = reconstruct (source language)")
    args = ap.parse_args()
    return run(args.document, Path(args.db), args.dry_run, args.to)


if __name__ == "__main__":
    sys.exit(main())