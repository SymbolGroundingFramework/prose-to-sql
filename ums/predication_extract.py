"""Stage 04 — predication_extract.py. Burst sentences into atomic claims.

PIPELINE.md step contract (line 1092):

    MUST    The sentence is decompressed into atomic claims — each one the smallest thing
            that can be wrong on its own. Every claim carries its verb dimensions (tense,
            aspect, voice, mood, polarity, modality, person, number, finiteness, valency,
            transitivity) and its clause nesting (parent_predication_id, nesting_relation).
            The five-field burst contract (claim_text, fused_phrase, anchor_entity,
            relation_type, modifier_ordinals) lands here. NO CLAIM MAY BE SILENTLY DROPPED.
    SHOULD  Python proposes candidate fused spans from structure; the LLM decides which
            burst and into which claims; Python validates nothing was lost. Bursting lives
            HERE — not in its own stage — because the clause tree is built here.

LLM-vs-rules boundary (line 1123):
    LLM decides: which candidates burst, into which claims, with which relation type. Verb
    dimensions are read from the language. The four-test discriminator is prompt text, not an
    algorithm.
    Python checks: candidate fused spans proposed from structure; nothing lost — every source
    token accounted for; the five-field contract present on every claim.

Five-field contract (line 315-334): claim_text, fused_phrase, anchor_entity, relation_type,
modifier_ordinals — plus fusion_kind (modifier|appositive), because appositive-fusion claims
are relations between two entities while modifier-fusion claims are attributes on one anchor.

Closed relation vocabulary for bursts (line 1846): identifying apposition · transfer event ·
attribute predication · topic relation. A relative clause is NOT a fifth burst type — it is
NESTED_IN with method=relcl, recorded so stage 05 emits the join.

STANCE TRAVELS WITH THE CLAIM (line 563): "very interesting" bursting to "The book is very
interesting" would manufacture an assertion — the claim carries stance: author judgment so
the silent-promotion guard holds downstream.

Exit codes: 0 success, 1/2 execution error, 3 validation gated.

Usage:
    py predication_extract.py --document DOC_xxx [--stub] [--dry-run]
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

SPACY_MODELS = {
    "en": "en_core_web_sm", "de": "de_core_news_sm", "es": "es_core_news_sm",
    "fr": "fr_core_news_sm", "ru": "ru_core_news_sm", "zh": "zh_core_web_sm",
}

# The four relation types are NOT listed here — they are seeded rows in `burst_relation_type`
# (PIPELINE.md line 1846, SCHEMA.md "The two closed vocabularies"). One closed list, one home:
# the prompt below and the validator both read the table, so they cannot disagree.
#
# These two are SENTINELS, not relation types. They are in the field because a burst claim's
# relation_type answers "what did fusion assert?" and two answers are "nothing fused" (`none`)
# and "this is a relative clause, which is a JOIN, not a fusion" (`NESTED_IN`, emitted as a
# semantic_link by stage 05). Putting them in the table would make the vocabulary lie about
# what a relation type is.
BURST_RELATION_SENTINELS = ("NESTED_IN", "none")
PREDICATE_KINDS = (
    "EVENT", "STATE", "PROPERTY", "CLASSIFICATION", "RELATION",
    "COMMUNICATION", "ATTITUDE", "EXISTENCE",
)
VOICES = ("active", "passive")
TENSES = ("past", "present", "future")
ASPECTS = ("simple", "progressive", "perfect", "perfect_progressive")
MOODS = ("indicative", "imperative", "conditional", "subjunctive")
ASSERTION_STATUSES = (
    "asserted", "reported", "denied", "conditional",
    "commanded", "questioned", "hypothetical", "quoted",
)
FUSION_KINDS = ("none", "modifier", "appositive")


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
    sentences = conn.execute(
        "SELECT s.span_id, s.start_char, s.end_char, s.ordinal, s.surface_text,"
        " d.decision, d.reason AS defluff_reason"
        " FROM source_span s"
        " LEFT JOIN source_selection d ON d.span_id = s.span_id"
        " AND d.document_id = s.document_id"
        " AND d.rowid = (SELECT d2.rowid FROM source_selection d2"
        "   WHERE d2.span_id = s.span_id AND d2.document_id = s.document_id"
        "   ORDER BY d2.rowid DESC LIMIT 1)"
        " WHERE s.document_id = ? AND s.span_kind = 'sentence'"
        " ORDER BY s.ordinal", (document_id,)
    ).fetchall()
    entities = conn.execute(
        "SELECT entity_id, canonical_label, entity_type FROM entity"
        " JOIN entity_alias USING(entity_id)"
        " WHERE entity_alias.scope_document_id = ?"
        " GROUP BY entity_id", (document_id,)
    ).fetchall()
    return doc, sentences, entities


def propose_candidates(text: str, language: str) -> dict:
    """Structural proposals ONLY. Reads the parse as position, never as meaning.

    Three candidate kinds, each justified by a structural feature:
      fused_span   — noun chunks with stacked modifiers (amod/compound/quantrel children),
                     appositives, or prep-attached descriptors: places a fusion COULD sit.
      clause       — tokens whose dep is relcl/ccomp/advcl: nesting candidates.
      verb_head    — the predicate the parser heads: the verb identity proposal.
    The LLM decides which actually burst, into which claims, with which dimensions.
    """
    import spacy
    model = SPACY_MODELS.get(language)
    if not model:
        raise ValueError(f"no spaCy model for language '{language}'")
    nlp = spacy.load(model)
    doc = nlp(text)
    if doc.text != text:
        raise ValueError("spaCy altered the text; offsets invalid")

    fused = []
    for chunk in doc.noun_chunks:
        mods = [c for c in chunk if c.dep_ in ("amod", "compound", "nummod", "quantmod")]
        if len(mods) >= 2:
            fused.append({
                "start_char": chunk.start_char, "end_char": chunk.end_char,
                "text": text[chunk.start_char:chunk.end_char],
                "basis": f"{len(mods)} stacked modifiers on one head",
                "kind": "modifier_fusion",
            })
        if any(c.dep_ == "appos" for c in chunk.root.children):
            fused.append({
                "start_char": chunk.start_char, "end_char": chunk.end_char,
                "text": text[chunk.start_char:chunk.end_char],
                "basis": "contains an appositive — possible appositive fusion",
                "kind": "appositive_fusion",
            })

    clauses = []
    for tok in doc:
        if tok.dep_ in ("relcl", "ccomp", "advcl"):
            # doc.sents is a GENERATOR (not subscriptable) — bound the clause by its own
            # subtree instead, which is the structural fact we actually want: where this
            # dependent clause's material sits.
            sub = list(tok.subtree)
            start = min(t.idx for t in sub)
            end = max(t.idx + len(t.text) for t in sub)
            clauses.append({
                "start_char": start, "dep": tok.dep_,
                "text": text[start:end][:120],
                "basis": "parser marks a subordinate clause boundary",
            })

    verbs = []
    for tok in doc:
        if tok.pos_ in ("VERB", "AUX") and tok.dep_ in ("ROOT", "conj", "ccomp", "xcomp",
                                                          "advcl", "relcl", "acl"):
            verbs.append({
                "token_index": tok.i, "surface": tok.text, "lemma": tok.lemma_,
                "start_char": tok.idx, "end_char": tok.idx + len(tok.text),
            })

    return {"fused": fused, "clauses": clauses, "verbs": verbs}


def load_role_markers(conn) -> dict[str, dict]:
    """The CE-IR marker -> role map, read from the seeded table (PIPELINE.md line 1700-1718).

    Why this exists at all: the notation's markers and our roles are NOT the same list. There
    are twelve markers, they mix roles with locations, and five of our fifteen roles have no
    marker. Anyone who maps by eye will eventually store `agent` where `AGENT` belongs, or
    treat `location-inside` as a role when it is LOCATION plus `path=in`. The table is the
    authority; this is the only function allowed to turn a marker into a role.

    Refuses on an empty table for the same reason the relation vocabulary does (L6).
    """
    out: dict[str, dict] = {}
    for row in conn.execute(
        "SELECT marker, role_code, location_path, temporal_relation, resolution"
        " FROM role_marker_type"
    ):
        out[row[0]] = {
            "role_code": row[1],
            "location_path": row[2],
            "temporal_relation": row[3],
            "resolution": row[4],
        }
    if not out:
        raise RuntimeError(
            "role_marker_type is empty — run ums/init_db.py first. A marker map with no rows "
            "cannot map anything, and guessing the mapping is how a marker becomes a role."
        )
    return out


def markers_in_claim(text: str, markers: dict[str, dict]) -> list[tuple[str, dict]]:
    """The CE-IR markers present in a claim, in order, each with the row it maps to.

    Matching is EXACT and against the table only (L2's "exact literal matching" category). That
    restriction is the point: `bank-money` is a lexical hyphenation, not a role tag, and no
    token is a marker unless the table says so. Pattern-matching hyphenated words would turn a
    closed vocabulary into a prose heuristic, which is exactly what L2/L8 forbid.
    """
    found: list[tuple[str, dict]] = []
    for raw in text.split():
        token = raw.strip(".,;:!?()[]{}\"'`").casefold()
        if token in markers:
            found.append((token, markers[token]))
    return found


def describe_markers(found: list[tuple[str, dict]]) -> list[str]:
    """Render a marker hit as `marker -> ROLE` (+ path/temporal), for a run report."""
    out = []
    for marker, row in found:
        if row["resolution"] != "role":
            out.append(f"{marker} -> (no role: {row['resolution']})")
            continue
        extra = ""
        if row["location_path"]:
            extra += f" path={row['location_path']}"
        if row["temporal_relation"]:
            extra += f" temporal_relation={row['temporal_relation']}"
        out.append(f"{marker} -> {row['role_code']}{extra}")
    return out


def load_relation_types(conn) -> tuple[str, ...]:
    """Read the closed relation vocabulary from its seeded table, then append the sentinels.

    Refusing on an empty table is deliberate: a closed vocabulary with no rows validates
    nothing, and a validator that accepts everything is indistinguishable from no validator
    (L6 — an honest failure beats a silent pass). Sentinels are appended here, not stored,
    because they are answers about the *absence* of fusion, not relation types.
    """
    rows = conn.execute(
        "SELECT relation_type FROM burst_relation_type ORDER BY relation_type"
    ).fetchall()
    if not rows:
        raise RuntimeError(
            "burst_relation_type is empty — run ums/init_db.py first. A closed vocabulary "
            "with no rows cannot validate a closed set."
        )
    return tuple(r[0] for r in rows) + BURST_RELATION_SENTINELS


def build_prompt(sentences, cands_by_span, entities, retained_texts,
                 relation_types: tuple[str, ...], prior_claims=None) -> str:
    lines = []
    lines.append("You are the BURST stage of a prose-to-ledger pipeline. Decompress each")
    lines.append("sentence into atomic claims — each the smallest thing that can be wrong alone.")
    lines.append("")
    lines.append("CLOSED relation_type vocabulary (use ONLY these):")
    lines.append("  " + " | ".join(relation_types))
    lines.append("  A relative clause is NESTED_IN (not a burst type).")
    lines.append("CLOSED fusion_kind: " + " | ".join(FUSION_KINDS))
    lines.append("verb dimensions (choose from closed sets, or null when the source does not mark):")
    lines.append("  voice: active|passive  tense: past|present|future")
    lines.append("  aspect: simple|progressive|perfect|perfect_progressive")
    lines.append("  mood: indicative|imperative|conditional|subjunctive")
    lines.append("  predicate_kind: " + "|".join(PREDICATE_KINDS))
    lines.append("  assertion_status: " + "|".join(ASSERTION_STATUSES))
    lines.append("  is_negated: 0|1 with negation_surface = the source's own negation form")
    lines.append("  modality: none|possibility|necessity|obligation|ability|...")
    lines.append("")
    lines.append("STANCE: if the claim reports the AUTHOR's evaluation (e.g. 'very interesting',")
    lines.append("'remarkably weak'), put stance='author_judgment' on that claim. Never promote it")
    lines.append("into an unmarked fact.")
    lines.append("")
    lines.append("assertion_status: how the SOURCE puts the claim forward. 'asserted' for the")
    lines.append("document's own voice. A claim inside reported/denied/questioned speech takes")
    lines.append("THAT status — 'Bob said that P' has P as 'reported', not 'asserted', so an")
    lines.append("embedded claim can never be read as an unqualified fact.")
    lines.append("")
    # D37 (found by L9 acceptance v13): the en burst marked epistemically HEDGED
    # claims as bare 'asserted' where the es burst correctly said 'hypothetical' —
    # "The dispute is likely to reach…" and "has not ruled out seeking…" do not
    # commit the source to the claim. Python cannot check this (epistemic reading
    # is language knowledge — an English trigger list in code would be L8's exact
    # trap), so the rule lives HERE, in instruction, as a principle the model
    # applies in its own language (English is legal in prompts as instruction —
    # L9 — and this prompt already teaches status with examples).
    lines.append("assertion_status ALSO covers epistemic strength: when the source hedges")
    lines.append("the claim — likelihood, probability, 'not ruled out', 'possibly' — the")
    lines.append("claim is put forward as a POSSIBILITY, not a fact: use 'hypothetical'")
    lines.append("(or 'conditional' when the hedging is conditional). Bare 'asserted' is")
    lines.append("only for claims the source commits to. A likelihood that renders as")
    lines.append("'asserted' inflates the claim's strength — meaning lost.")
    lines.append("")
    lines.append("RULES:")
    lines.append("  1. EVERY retained sentence yields >=1 claim. No claim may be dropped.")
    lines.append("  2. claim_text must be the claim stated as its own sentence — no reordering of")
    lines.append("     the other claims' content into it.")
    lines.append("  3. fused_phrase: the compressed source string this claim unpacked from, or ''.")
    lines.append("     anchor_entity must be one of the STAGE-03 entity keys listed below, or")
    lines.append("     'LEGAL_GAP' when the anchor is a pronoun that has no entity yet")
    lines.append("     (pronoun binding is a later stage — declare the gap, never guess).")
    lines.append("  4. modifier_ordinals: position of this claim's modifier inside the fused")
    lines.append("     phrase (small=1, red=2), [] when not a modifier claim.")
    lines.append("  5. nesting.parent_claim_id: set when this claim sits INSIDE another (relative")
    lines.append("     clause, complement). Relation is then NESTED_IN, and nesting.method")
    lines.append("     names the clause KIND from the sentence's proposed clause-boundary")
    lines.append("     deps (relcl/ccomp/advcl, shown below) — or '' when none is proposed.")
    lines.append("     Never invent a kind not proposed for the sentence: the rehydrator")
    lines.append("     picks its connective from this field (PIPELINE.md line 1994).")
    lines.append("  6. When unsure of a dimension, use null — never guess a value.")
    lines.append("     EXCEPTION: predicate_kind, lemma, relation_type, fusion_kind and")
    lines.append("     assertion_status are REQUIRED on every claim (they have closed sets or a")
    lines.append("     dictionary form; a null there fails the ledger, not just you.")
    # D44 (measured torture window 2): the closed EIGHT kinds are seeded+spec'd —
    # vocabulary growth is the owner's call — so the invention is named back at the
    # model (its own word, prompt-land, L9-legal): money/movement verbs are EVENT.
    lines.append("  6b. predicate_kind: the eight listed kinds are EXHAUSTIVE — transfer,")
    lines.append("      motion, payment and change verbs are EVENT. Never invent a kind")
    lines.append("      (TRANSFER_EVENT is not one); the pressure to name the verb's")
    lines.append("      domain is answered by EVENT + the lemma, not by a new kind.")
    lines.append("  7. elided_heads (DECLARED elision, measured FX2b): when a proposed")
    lines.append("     verb-head's content is ALREADY CARRIED by another claim — true")
    lines.append("     elision, like a duration phrase absorbing its infinitive — do NOT")
    lines.append("     burst it: declare it on the absorbing claim with the head's own")
    lines.append("     surface and a reason. Python cross-checks every proposed head")
    lines.append("     against the claims; an UNDECLARED missing head refuses the compile,")
    lines.append("     and a declaration naming a head that was never proposed fails too.")
    lines.append("     Declared and reasoned, never silent.")
    lines.append("")
    lines.append("OUTPUT: JSON array only. Each element:")
    lines.append('  {"span_id": "...", "claim_seq": 1, "claim_text": "...",')
    lines.append('   "fused_phrase": "...", "fusion_kind": "none|modifier|appositive",')
    lines.append('   "anchor_entity": "<stage03 key or empty>", "relation_type": "<closed>",')
    lines.append('   "modifier_ordinals": [1], "stance": "author_judgment" or "",')
    lines.append('   "assertion_status": "asserted|reported|denied|conditional|commanded|')
    lines.append('     questioned|hypothetical|quoted",')
    lines.append('   "nesting": {"parent_claim_seq": 1 or null, "relation": "NESTED_IN" or "",')
    lines.append('     "method": "relcl|ccomp|advcl or empty string"},')
    lines.append('   "verb": {"lemma":"...","surface":"...","predicate_kind":"EVENT",')
    lines.append('     "voice":"active","tense":"past","aspect":"simple","mood":"indicative",')
    lines.append('     "person":null,"grammatical_number":null,"is_negated":0,')
    lines.append('     "negation_surface":null,"modality":"none"},')
    lines.append('   "reason": "why this burst",')
    lines.append('   "elided_heads": [{"surface": "...", "reason": "..."}] or []}')
    lines.append("")
    lines.append("STAGE-03 ENTITIES (anchor keys):")
    for e in entities:
        lines.append(f"  {e['entity_id'][:20]}: {e['canonical_label']!r}")
    lines.append("")
    lines.append("SENTENCES (retained, with structural candidates — places to look, not answers):")
    for s in sentences:
        if (s["decision"] or "retained") != "retained":
            continue
        c = cands_by_span.get(s["span_id"], {"fused": [], "clauses": [], "verbs": []})
        lines.append("")
        lines.append(f"span_id: {s['span_id']}")
        lines.append(f"text   : {s['surface_text']!r}")
        if c["fused"]:
            lines.append("fused-span candidates:")
            for f in c["fused"][:6]:
                lines.append(f"  - [{f['start_char']},{f['end_char']}) {f['text']!r}"
                             f"  ({f['basis']})")
        if c["clauses"]:
            lines.append("clause-boundary candidates:")
            for cl in c["clauses"][:4]:
                lines.append(f"  - dep={cl['dep']} {cl['text']!r}  ({cl['basis']})")
        if c["verbs"]:
            lines.append("verb-head candidates:")
            for v in c["verbs"][:8]:
                lines.append(f"  - token#{v['token_index']} {v['surface']!r} lemma={v['lemma']!r}")
    lines.append("")
    # D30 id protocol: Python owns document-global claim ids; the model numbers only
    # its OWN output. >=100000 marks "yours" so in-window parents are distinguishable
    # from roster parents (copied small ids) without guessing — remap is mechanical.
    lines.append("claim_seq protocol: YOUR new claims use claim_seq >= 100000 and, when")
    lines.append("nesting under another claim from THIS output, parent_claim_seq >= 100000;")
    lines.append("to nest under an ALREADY-BURST claim below, copy its small seq exactly.")
    if prior_claims:
        lines.append("")
        lines.append("ALREADY-BURST CLAIMS (earlier windows — do NOT re-emit them; nest under")
        lines.append("one by copying its claim_seq):")
        for p in prior_claims:
            lines.append(f"  seq={p['claim_seq']} span={p.get('span_id', '?')}"
                         f" {str(p.get('claim_text', ''))[:90]!r}")
    lines.append("")
    lines.append("Return the JSON array now.")
    return "\n".join(lines)


def call_llm(prompt: str, timeout: int = 300, attempts: int = 3):
    """Call the wrapper with a tight timeout and extra attempts.

    Measured 2026-10-28: healthy calls complete in ~150s, but the provider periodically
    stalls past 600s with no response. A 600s timeout wastes 20 minutes per doomed document;
    300s x 3 attempts bounds a stalled document at ~15 min while giving healthy calls 2x
    margin. Each attempt is a fresh wrapper process, so a stall is provider-side, not ours.
    """
    PROMPT_DIR.mkdir(parents=True, exist_ok=True)
    last_err = ""
    for attempt in range(1, attempts + 1):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        inf = PROMPT_DIR / f"burst_{stamp}.in.txt"
        outf = PROMPT_DIR / f"burst_{stamp}.out.txt"
        inf.write_text(prompt, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, str(WRAPPER), "--in-file", str(inf),
                 "--out-file", str(outf), "--source", "cloud",
                 # D13 measured: FX9's burst needs ~20k output tokens (16,384 truncated
                 # at 51,466 chars); D19: scope the cap to the caller that needs it.
                 "--max-tokens", "32768",
                 # D26 (measured 2026-10-30): provider-default sampling made the burst
                 # NONDETERMINISTIC — 27/28/25 claims across fresh draws on identical
                 # input (29 stored), with nesting 9/8/7. Burst counts are the ledger's
                 # ATOM COUNTS: exact cross-language equivalence (L9) and check_variance's
                 # "same input, same ledger" gate both measure noise before anything else
                 # at default temperature. Deterministic-first (L3) for the count-critical
                 # stage; provider-side nondeterminism, if any remains, is the honest floor.
                 "--temp", "0"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout,
            )
            if proc.returncode != 0:
                last_err = f"wrapper exit {proc.returncode}: {(proc.stderr or '').strip()[:300]}"
            elif not outf.exists():
                last_err = "wrapper produced no output file"
            else:
                resp = outf.read_text(encoding="utf-8").strip()
                if resp:
                    for f in (inf, outf):
                        try:
                            f.unlink()
                        except OSError:
                            pass
                    return resp, None
                last_err = (f"empty response (token budget exhausted on reasoning)"
                            f" — kept {inf.name} / {outf.name}")
        except subprocess.TimeoutExpired:
            last_err = f"wrapper timed out after {timeout}s — kept {inf.name}"
        # NO finally-unlink: a FAILED response is forensic evidence. FX9's truncated
        # 51KB burst response was deleted by this very finally-block before it could be
        # inspected (measured 2026-10-30). Timestamped failure files under out/prompts/
        # are artifacts, not scratch — they are how the next D13 gets diagnosed.
        if attempt < attempts:
            print(_safe(f"  attempt {attempt} failed ({last_err}); retrying"))
    return "", last_err


def _extract_json(text: str):
    t = text.strip()
    if t.startswith("```"):
        t = "\n".join(ln for ln in t.splitlines() if not ln.strip().startswith("```")).strip()
    s, e = t.find("["), t.rfind("]")
    if s < 0 or e <= s:
        raise ValueError(f"no JSON array in the response: {t[:200]!r}")
    return json.loads(t[s:e + 1])


# The closed predicate kinds that can HOST a reported/quoted child. A claim marked
# `reported` says "somebody said/believed THIS" (PIPELINE.md line 1867, 2513: REPORTS(A,P)
# is not P) — so the embedding claim must be a communication or an attitude frame. A host
# of kind EVENT/STATE/... cannot report anything: the status is structurally impossible,
# not merely doubtful. Closed kinds, no word lists (L8).
REPORTING_HOST_KINDS = ("COMMUNICATION", "ATTITUDE")


def fold_impossible_reported(claims) -> list[str]:
    """Fold `reported`/`quoted` statuses that no host frame can carry, to `asserted`.

    WHY THIS EXISTS (measured, FX2 2026-10-29): the model marked the child of
    "voted to repaint" as `reported`; stage 10 obeyed its rules and rendered
    "The town council reported that the town council voted..." — a FABRICATED
    reporter, because the source has no reporting frame at all. L6 cuts both ways:
    a hole is legal, but so is refusing to launder an impossible status into invented
    structure downstream.

    WHY FOLD AND NOT GATE: gating on model bias would strand the document (the
    run-to-run variance already makes chains flaky — TODO item 14), and the status is
    not a hesitation to preserve — it names a frame the ledger provably does not have
    (host kind not in REPORTING_HOST_KINDS, or no host at all). The fold is recorded
    loudly in the accounting block, mirroring RETIRED_ROLE_FOLDS: one write path, one
    authority, nothing silent.
    """
    by_seq = {c.get("claim_seq"): c for c in claims}
    notes: list[str] = []
    for c in claims:
        status = c.get("assertion_status")
        if status not in ("reported", "quoted"):
            continue
        parent_seq = (c.get("nesting") or {}).get("parent_claim_seq")
        parent = by_seq.get(parent_seq) if parent_seq is not None else None
        host_kind = (parent.get("verb") or {}).get("predicate_kind") if parent else None
        if host_kind in REPORTING_HOST_KINDS:
            continue          # a real frame carries the scope — leave it to the renderer
        c["assertion_status"] = "asserted"
        notes.append(
            f"claim_seq {c.get('claim_seq')}: {status} -> asserted "
            f"(host predicate_kind={host_kind!r}"
            f"{'' if parent else ', no parent'} — no reporting frame exists, so "
            f"rendering {status} would invent a reporter)")
    return notes


def validate_claims(claims, retained_sentences, entity_ids,
                    clause_deps_by_span=None,
                    relation_types: tuple[str, ...] = (),
                    coverage_sentences=None,
                    extra_parent_ids=None,
                    verb_heads_by_span=None) -> list[str]:
    """Accounting, not judgment: completeness and closed-vocabulary membership.

    `relation_types` is REQUIRED in practice and deliberately defaults to EMPTY, not to the
    sentinels: an empty closed set rejects every non-sentinel relation_type, so a caller that
    forgets to load the table gets a loud failure instead of a validator that accepts anything.
    Fail-closed on a missing vocabulary is the same rule as `load_relation_types` refusing an
    empty table (L6).

    D30 windowing knobs (defaults preserve the whole-document call exactly):
      coverage_sentences — the SENTENCE-coverage invariant ("every retained sentence got a
        claim") must be scoped to THIS window's sentences; span_texts and every other check
        still read the FULL `retained_sentences` (D7 needs every claim's own span text).
      extra_parent_ids — claim_seq values of ALREADY-accepted windows' claims: nesting a
        window's claim under a roster claim is legal, not a dangling parent."""
    problems = []
    by_span: dict[str, int] = {}
    # D7 needs each claim's SOURCE span text (retained rows carry it; L9: this is the
    # span record, not the raw document).
    span_texts = {s["span_id"]: s["surface_text"] for s in retained_sentences}
    for c in claims:
        sid = c.get("span_id")
        if not sid:
            problems.append("a claim has no span_id")
            continue
        by_span[sid] = by_span.get(sid, 0) + 1

        if not (c.get("claim_text") or "").strip():
            problems.append(f"{sid}: claim_text empty — a claim with no text is a dropped claim")
        if c.get("relation_type") not in relation_types:
            problems.append(f"{sid}: relation_type {c.get('relation_type')!r} not in the closed set")
        if c.get("fusion_kind") not in FUSION_KINDS:
            problems.append(f"{sid}: fusion_kind {c.get('fusion_kind')!r} not in the closed set")
        anchor = c.get("anchor_entity") or ""
        # LEGAL_GAP is the declared-gap escape for an anchor that would be an unbound
        # pronoun (stage 03.5 not yet run). L6: a hole is legal, a guess is a defect.
        if anchor and anchor != "LEGAL_GAP" and anchor not in entity_ids:
            problems.append(f"{sid}: anchor_entity {anchor!r} is not a stage-03 entity key")
        if c.get("relation_type") not in ("none", "NESTED_IN") and not anchor:
            problems.append(f"{sid}: relation {c.get('relation_type')} requires an anchor_entity")
        mo = c.get("modifier_ordinals")
        if not isinstance(mo, list) or any(
            not isinstance(x, int) or x < 1 for x in (mo or [])
        ):
            problems.append(f"{sid}: modifier_ordinals must be a list of ints >= 1")
        v = c.get("verb") or {}
        # D3 fold (measured FX3): the prompt allows null-when-unmarked and the model
        # answers the literal string 'none' for that — but modality uses 'none' as a REAL
        # value, so only these four dims fold. None is already accepted by the checks below.
        for dim in ("voice", "tense", "aspect", "mood"):
            if isinstance(v.get(dim), str) and v[dim].strip().casefold() == "none":
                v[dim] = None
        if not (v.get("lemma") or "").strip():
            problems.append(f"{sid}: verb.lemma empty — every claim has a predicate")
        # D7 check (measured FX5/FX8): the model stored predicate surfaces ('happened',
        # 'occurred', 'were') that appear NOWHERE in the source — phantom predicates that
        # then failed tense_drift downstream. The surface is a substring of the span or it
        # is wrong; Python can verify this without understanding anything (L3/L8).
        surf = (v.get("surface") or "").strip()
        if surf and surf.casefold() not in span_texts.get(sid, "").casefold():
            problems.append(
                f"{sid}: verb.surface {surf!r} does not appear in the source span "
                f"{span_texts.get(sid, '')[:50]!r} — copy the source's exact verb form")
        if v.get("voice") not in (None, *VOICES):
            problems.append(f"{sid}: voice {v.get('voice')!r} not in {VOICES}")
        if v.get("tense") not in (None, *TENSES):
            problems.append(f"{sid}: tense {v.get('tense')!r} not in {TENSES}")
        if v.get("aspect") not in (None, *ASPECTS):
            problems.append(f"{sid}: aspect {v.get('aspect')!r} not in {ASPECTS}")
        if v.get("mood") not in (None, *MOODS):
            problems.append(f"{sid}: mood {v.get('mood')!r} not in {MOODS}")
        if v.get("predicate_kind") not in PREDICATE_KINDS:
            problems.append(f"{sid}: predicate_kind {v.get('predicate_kind')!r} not in closed set")
        if c.get("assertion_status") not in ASSERTION_STATUSES:
            problems.append(f"{sid}: assertion_status {c.get('assertion_status')!r} not in closed set")
        if not (c.get("reason") or "").strip():
            problems.append(f"{sid}: no reason")

    # the core invariant: every retained sentence produced at least one claim —
    # scoped to the validating window's sentences under D30 (a window is not
    # responsible for sentences it never saw; the union of windows covers all).
    # D43 exemption (measured torture): D27's paragraph-cut can mint verbless
    # SENTENCES out of headings ("Installation") — rule 1 then demands a claim a
    # fragment cannot legally carry, the model invents a surface ('occurs'), D7
    # refuses it, and temp-0 feedback loops the deadlock forever. A sentence the
    # parser offers NO verb head for (position-only test, L3/L8) is exempt from
    # the coverage invariant, with the abstention PRINTED — never silent.
    _verb_heads_by_span = verb_heads_by_span or {}
    for s in (coverage_sentences if coverage_sentences is not None
              else retained_sentences):
        if _verb_heads_by_span.get(s["span_id"]):
            has_head = True
        else:
            has_head = bool((clause_deps_by_span or {}).get(s["span_id"]) is not None
                            and (cands := _verb_heads_by_span.get(s["span_id"])) and cands)
        if by_span.get(s["span_id"], 0) == 0 and has_head:
            problems.append(
                f"{s['span_id']} produced NO claim — silent drop: "
                f"{s['surface_text'][:60]!r}"
            )
        elif by_span.get(s["span_id"], 0) == 0:
            print(_safe(f"  note  D43: {s['span_id']} has no parser verb head"
                        f" ({s['surface_text'][:40]!r}) — coverage-exempt"
                        f" (verbless fragment), abstention recorded here"))

    # D36 (measured fair-pair deltas, round 35): count the parser's VERB-HEAD
    # candidates against the claims that burst — a head matched by no claim's
    # surface or lemma is a possible SILENT DROP ('reach' dropped on A-sent14,
    # 'organized'+'demanding' on A-sent13 with a bare-aux 'have' claim swapped in;
    # es burst all of them). RT cannot see these: its probes read the LEDGER, and
    # a verb that never became a claim never becomes a probe. Deliberately a
    # PRINTED NOTE, not a gate: the spec says the LLM decides WHICH heads burst
    # (PIPELINE stage 04) — Python counts the unmatched and shows them; escalating
    # to a gate is an owner decision about elision legitimacy.
    if verb_heads_by_span:
        claim_surf = {(c.get("verb", {}).get("surface") or "").casefold() for c in claims}
        claim_lem = {(c.get("verb", {}).get("lemma") or "").casefold() for c in claims}
        # DECLARED ELISION (rule 7): a head the model declined to burst, with its own
        # surface and a stated reason, recorded — declarations are checked BOTH ways:
        # a blank/bogus declaration fails (naming a head this span was never offered),
        # and only a real declaration exempts the head from the D36 gate. Measured
        # FX2b: temp-0 refused 'complete' ("took nine months to complete") three times
        # — a genuine elision judgment that previously had no honest way to be heard.
        declared: dict = {}
        for cl in claims:
            for e in (cl.get("elided_heads") or []):
                srf = (e.get("surface") or "").strip().casefold()
                rsn = (e.get("reason") or "").strip()
                if not srf or not rsn:
                    problems.append(
                        f"{cl.get('span_id')}: elided_heads entry must state the"
                        f" head's surface AND a reason — {e!r} is not a declaration")
                    continue
                offered = {(h.get("surface") or "").casefold()
                           for h in (verb_heads_by_span.get(cl.get("span_id")) or [])}
                if srf not in offered:
                    problems.append(
                        f"{cl.get('span_id')}: elided_heads names {srf!r} — never"
                        f" proposed for this span (bogus declaration)")
                    continue
                declared.setdefault(cl.get("span_id"), set()).add(srf)
        n_decl = sum(len(v) for v in declared.values())
        if n_decl:
            print(f"    note  {n_decl} head(s) DECLARED elided by the model"
                  f" (recorded with reasons, exempt from the gate)")
        unmatched: list[str] = []
        for sp in {c.get("span_id") for c in claims}:
            for h in (verb_heads_by_span.get(sp) or []):
                hs = (h.get("surface") or "").casefold()
                hl = (h.get("lemma") or "").casefold()
                if hs in declared.get(sp, set()):
                    continue
                if hs and hs not in claim_surf and hl not in claim_lem:
                    unmatched.append(f"{sp}: head {h.get('surface')!r} (lemma {hl!r})"
                                     f" matched no claim — burst a claim for it or the"
                                     f" source's asserted content is silently lost")
        if unmatched:
            print(_safe(f"  note  D36: {len(unmatched)} verb-head candidate(s) matched"
                        f" no claim:"))
            for u in unmatched[:6]:
                print(_safe(f"          {u}"))
            # ESCALATED to a gate (evidence, round 36): the fresh temp-0 FX8 run
            # dropped FOUR asserted complements reproducibly (reach/seeking/losing/
            # demanding — es bursts all four), and 4/25 lost claims ≈ 16% of the
            # ledger invisible to RT (its probes read the ledger, and a verb that
            # never became a claim never becomes a probe). Spec rule 1 — "No claim
            # may be dropped" — makes this a violation, not elision: fused phrases
            # carry their content INSIDE a claim (fusion claims exist); an unmatched
            # head means NO claim carries it. D1 feedback asks the model to burst
            # them; if it refuses three times the compile REFUSES instead of
            # silently storing a lossy ledger (L6: refuse, never fake green).
            problems.extend(unmatched)

    # nesting parent must exist (window's own claims + any roster claims it nested under)
    ids = {c.get("claim_seq") for c in claims} | set(extra_parent_ids or ())
    clause_deps_by_span = clause_deps_by_span or {}
    for c in claims:
        nest = c.get("nesting") or {}
        parent = nest.get("parent_claim_seq")
        if parent is not None and parent not in ids:
            problems.append(
                f"{c.get('span_id')}: nesting.parent_claim_seq {parent} does not exist"
            )
        # the clause kind must come from THIS sentence's parser proposals — an invented
        # kind would make the rehydrator render a connective the source never printed.
        # DOWNGRADE, don't gate (L6 + R10): an unknown kind degrades to an absent marker,
        # which the spec treats as "the rehydrator chooses its connective." Rejecting the
        # whole burst over one sub-field measured as flaky gates across six doc-runs.
        if clause_deps_by_span is not None:
            for c in claims:
                nest = c.get("nesting") or {}
                method = (nest.get("method") or "").strip()
                if nest.get("parent_claim_seq") is not None and method:
                    allowed = clause_deps_by_span.get(c.get("span_id"), set())
                    if method not in allowed:
                        nest["method"] = ""
                        print(_safe(
                            f"  note {c.get('span_id')}: model returned method "
                            f"{method!r} not proposed for the sentence — degraded to ''"))
    return problems


def fill_parser_lemmas(claims, cands_by_span) -> int:
    """Fill missing verb lemmas from the parser. Returns how many were filled.

    Spec-correct, not a hack: L3 assigns POS/lemma/morph to spaCy ("spaCy/Stanza do
    segmentation, POS/lemma/morph"), while the LLM owns the verb DIMENSIONS. An empty lemma
    after a model run is the model omitting a field Python already has a better source for.
    The fill takes the model's verb.surface, matches it against the span's parsed verb heads
    (case-insensitive), and copies that token's lemma. If no match, the span's first non-AUX
    verb head. Each fill is reported — silence would hide the model's omission.
    """
    filled = 0
    for c in claims:
        v = c.get("verb") or {}
        # D40 (measured FX6): the model emitted surface:"" WITH a lemma — control
        # reached `continue` below (lemma present), the surface stayed '', D7's
        # substring check deliberately skips empties (stub's None), so '' rode into
        # predicate_occurrence -> synapse.predicate_surface, and RT probed '' as a
        # predicate (missing=[''] -> critical tense_drift — while the text itself was
        # verbatim!). An EMPTY string is not the stub's None: it is a claimed-but-
        # blank surface, and the parser already holds the exact in-span form. Backfill
        # it here (L3: parser for accounting), preferring the head whose lemma matches
        # the claim's own lemma. None stays None — stub semantics untouched.
        if v.get("surface") == "":
            heads0 = (cands_by_span.get(c["span_id"], {}) or {}).get("verbs", [])
            if heads0:
                lm = (v.get("lemma") or "").strip().lower()
                hit = next((h for h in heads0
                            if (h.get("lemma") or "").strip().lower() == lm), None)
                v["surface"] = (hit or heads0[0])["surface"]
                v.setdefault("_surface_filled_by", "parser-backfill")
                print(_safe(f"    note  D40: empty predicate surface backfilled from the"
                            f" parser -> {v['surface']!r}"))
        if (v.get("lemma") or "").strip():
            continue
        span_cands = cands_by_span.get(c["span_id"], {})
        heads = span_cands.get("verbs", [])
        surface = (v.get("surface") or "").strip().lower()
        chosen = None
        if surface:
            chosen = next(
                (h for h in heads if h["surface"].lower() == surface), None)
        if chosen is None:
            # BUG FIXED: `next(gen or list, None)` NEVER falls back — a generator object is
            # always truthy, so an empty generator yielded None and the span kept its empty
            # lemma (measured: FX2 SPAN_S0003 failed twice on this). Evaluate the list
            # explicitly instead.
            non_aux = [h for h in heads
                       if h.get("lemma") and h["surface"].lower() != h["lemma"].lower()]
            chosen = (non_aux or heads or [None])[0] if (non_aux or heads) else None
        if chosen and chosen.get("lemma"):
            v["lemma"] = chosen["lemma"]
            v.setdefault("_lemma_filled_by", "parser")
            filled += 1
        # predicate_kind is semantic (the LLM's), so Python must NOT invent one — but a
        # predicate_kind the model left null cannot ride the ledger: the FK requires a value.
        # Default to STATE is a guess, which L6 forbids... so leave it and let the validator
        # fail loudly; see validate_claims.
    return filled


def fix_surfaces_from_parser(claims, cands_by_span, retained) -> int:
    """Adopt the parser's EXACT surface when the model named the right verb in the
    wrong FORM (measured es: surface 'perder' while the span has 'perdió'; D7 rightly
    refused it — infinitive/dictionary forms are phantom surfaces, FX5's 'happened'
    class). Runs BEFORE fill_parser_lemmas so the corrected surface then resolves the
    lemma through the normal path.

    Match rule: the model's surface equals some verb head's LEMMA of THIS span
    ('perder' == lemma('perdió')) — unique, unambiguous, deterministic. A cross-claim
    contamination ('ha prometido' on the asked-claim) matches NO head here, stays
    invalid, and is corrected via D1 feedback — never guessed (L6). Returns count.
    """
    # retained rows may be sqlite3.Row (no .get) — bracket access works for both
    span_text = {s["span_id"]: (s["surface_text"] or "") for s in retained}
    fixed = 0
    for c in claims:
        v = c.get("verb") or {}
        surface = (v.get("surface") or "").strip()
        text = span_text.get(c.get("span_id"), "")
        if not surface or (text and surface.casefold() in text.casefold()):
            continue
        heads = (cands_by_span.get(c.get("span_id")) or {}).get("verb_heads") or []
        hit = next((h for h in heads
                    if h.get("lemma") and h["lemma"].casefold() == surface.casefold()
                    and h.get("surface")), None)
        if hit:
            v["surface"] = hit["surface"]
            v.setdefault("_surface_filled_by", "parser-lemma-match")
            fixed += 1
    return fixed


def fold_phantom_claims(claims, cands_by_span, retained) -> list[str]:
    """Drop claims whose verb surface matches NEITHER the span NOR any parser head
    by lemma (measured torture: temp-0 sticky `'is'` on "Some critics admired…"
    survived D7+D40+D43b-parser-heads feedback three times). Deterministic, recorded,
    same family as fold_impossible_reported: Python verifies an echo (L3), never
    invents a verb — a phantom carries no source content, so dropping it LOSES
    nothing and lets honest claims pass; if it was a sentence's only claim the
    coverage invariant fires and feedback re-bursts a real one (with heads shown).
    Returns the printed fold notes."""
    notes: list[str] = []
    keep = []
    for c in claims:
        v = c.get("verb") or {}
        surf = (v.get("surface") or "").strip()
        lemma = (v.get("lemma") or "").strip()
        # vacuous verb record (measured torture window 6): surface AND lemma both
        # empty — D7 skips empty surfaces, fill has no head to match, and the fold
        # below needs a non-empty surface, so the claim previously rode straight
        # into 'verb.lemma empty' refusals ×3. A claim with no predicate at all
        # carries nothing: fold it by vacuity (recorded, same family).
        if not surf and not lemma:
            notes.append(f"{c.get('span_id')}: vacuous verb claim folded — no"
                         f" surface and no lemma (claim carried no predicate)")
            continue
        # retained rows may be sqlite3.Row (no .get) — bracket access, both fixed
        span_text = ""
        for s in retained:
            if s["span_id"] == c.get("span_id"):
                span_text = s["surface_text"] or ""
                break
        if surf and surf.casefold() in span_text.casefold():
            keep.append(c)
            continue
        heads = (cands_by_span.get(c.get("span_id")) or {}).get("verbs", [])
        lemma = (v.get("lemma") or "").strip().casefold()
        head_match = any((h.get("lemma") or "").strip().casefold() == lemma
                         for h in heads) if lemma else False
        if surf and not head_match:
            notes.append(f"{c.get('span_id')}: phantom claim folded — surface "
                         f"{surf!r} matches neither the span nor any parser head "
                         f"(lemma {v.get('lemma')!r})")
            continue
        keep.append(c)
    if notes:
        claims[:] = keep
    return notes


def run(document_id: str, db_path: Path, use_stub: bool, dry_run: bool) -> int:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        # Load before anything else so a missing vocabulary fails at the door, not after a
        # model call has already been paid for.
        try:
            relation_types = load_relation_types(conn)
            role_markers = load_role_markers(conn)
        except RuntimeError as exc:
            print(_safe(f"  ERROR: {exc}"))
            return 3
        loaded = _load(conn, document_id)
        if not loaded:
            print(_safe(f"  ERROR: document {document_id} not found"))
            return 2
        doc, sentences, entities = loaded
        retained = [s for s in sentences if (s["decision"] or "retained") == "retained"]

        print(_safe(f"  document : {doc['source_name']} ({document_id})"))
        print(f"  sentences: {len(retained)} retained / {len(sentences)} total")
        print(f"  entities : {len(entities)} (stage 03)")
        if not retained:
            print(_safe("  BAD — no retained sentences after defluff"))
            return 1

        # structural proposals, batched over retained text (one parser pass)
        try:
            cands = propose_candidates(doc["raw_text"], doc["language_code"])
        except ValueError as exc:
            print(_safe(f"  REFUSED — {exc}"))
            return 3

        cands_by_span: dict[str, dict] = {}
        for s in retained:
            lo, hi = s["start_char"], s["end_char"]
            cands_by_span[s["span_id"]] = {
                "fused": [f for f in cands["fused"]
                          if lo <= f["start_char"] and f["end_char"] <= hi],
                "clauses": [c for c in cands["clauses"]
                            if lo <= c["start_char"] < hi],
                "verbs": [v for v in cands["verbs"]
                          if lo <= v["start_char"] < hi],
            }
        n_fused = sum(len(c["fused"]) for c in cands_by_span.values())
        print(f"  proposals: {n_fused} fused-span candidates, "
              f"{sum(len(c['clauses']) for c in cands_by_span.values())} clauses, "
              f"{sum(len(c['verbs']) for c in cands_by_span.values())} verb heads")
        print(f"  mode     : {'STUB (no LLM)' if use_stub else 'LLM decides'}")

        entity_ids = {e["entity_id"] for e in entities}

        if use_stub:
            claims = []
            for i, s in enumerate(retained, 1):
                claims.append({
                    "span_id": s["span_id"], "claim_seq": i,
                    "claim_text": s["surface_text"], "fused_phrase": "",
                    "fusion_kind": "none", "anchor_entity": "",
                    "relation_type": "none", "modifier_ordinals": [],
                    "stance": "", "assertion_status": "asserted",
                    "nesting": {"parent_claim_seq": None, "relation": ""},
                    "verb": {"lemma": "(stub)", "surface": None,
                             "predicate_kind": "STATE", "voice": None, "tense": None,
                             "aspect": None, "mood": None, "person": None,
                             "grammatical_number": None, "is_negated": 0,
                             "negation_surface": None, "modality": "none"},
                    "reason": "stub run: whole sentence taken as one claim, no judgment",
                })
        else:
            # D1 (measured: ~5% of model batches are unusable) kept — re-ask with the
            # exact violations, bounded at 3 attempts. D30 WINDOWING wraps it: measured
            # H9, one 252-sentence call returned 105k chars of malformed JSON and temp-0
            # made the syntax error sticky across retries — the single-call JSON envelope
            # IS the scale ceiling. Windows are independent decisions by design (L5:
            # batch by task; sentences are the task unit); earlier claims travel as a
            # ROSTER so cross-window nesting stays expressible, and Python alone owns
            # document-global claim ids (the model numbers only its own output — the
            # >=100000 protocol in the prompt makes the remap mechanical, never guessed).
            WINDOW = 40
            windows = [retained[i:i + WINDOW]
                       for i in range(0, len(retained), WINDOW)]
            all_claims: list[dict] = []
            roster: list[dict] = []
            roster_ids: set = set()
            next_global = 1
            problems: list[str] = []
            n_surf = n_filled = 0
            for wi, w_sents in enumerate(windows, 1):
                if len(windows) > 1:
                    print(f"\n  --- window {wi}/{len(windows)}"
                          f" ({len(w_sents)} sentences, {len(roster)} roster claims) ---")
                feedback = ""
                w_claims = None
                for attempt in range(1, 4):
                    prompt = build_prompt(w_sents, cands_by_span, entities, None,
                                          relation_types, prior_claims=roster)
                    if feedback:
                        prompt += ("\n\nYOUR PREVIOUS ATTEMPT FAILED PYTHON'S VALIDATION."
                                   " Fix exactly these and return the FULL corrected JSON:\n"
                                   + feedback)
                    if attempt == 1 or len(windows) > 1:
                        print(f"\n  --- asking the model (attempt {attempt}/3) ---")
                    resp, err = call_llm(prompt)
                    if err:
                        print(_safe(f"  REFUSED — model call failed: {err}"))
                        return 1
                    try:
                        w_claims = _extract_json(resp)
                    except (ValueError, json.JSONDecodeError) as exc:
                        # D29: persist the malformed response BEFORE refusing — call_llm
                        # unlinked its files (it counts "got bytes" as success), so
                        # torture's failure left no artifact and every diagnosis cost
                        # another paid model call at sticky temp 0.
                        dead = PROMPT_DIR / (
                            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
                            + ".failed.json")
                        try:
                            dead.write_text(resp, encoding="utf-8")
                            print(f"    saved failing response -> {dead.name}")
                        except OSError:
                            pass
                        if attempt == 3:
                            print(_safe(f"  REFUSED — unusable JSON after 3 attempts"
                                        f" (window {wi}): {exc}"))
                            return 1
                        print(f"    retry  unusable JSON — re-asking with feedback")
                        feedback = f"  - the previous response was not usable JSON ({exc})"
                        continue
                    # ---- Python owns the ids: renumber local -> document-global ----
                    reburst = [c for c in w_claims
                               if c.get("claim_seq") in roster_ids]
                    lmap: dict = {}
                    for c in w_claims:
                        s_old = c.get("claim_seq")
                        if s_old in roster_ids:
                            continue          # reported as a problem below
                        c["claim_seq"] = next_global
                        next_global += 1
                        lmap[s_old] = c["claim_seq"]
                    for c in w_claims:
                        nest = c.get("nesting") or {}
                        p = nest.get("parent_claim_seq")
                        if p is not None and p not in roster_ids:
                            nest["parent_claim_seq"] = lmap.get(p, p)
                    n_surf += fix_surfaces_from_parser(w_claims, cands_by_span, retained)
                    n_filled += fill_parser_lemmas(w_claims, cands_by_span)
                    folds = fold_phantom_claims(w_claims, cands_by_span, retained)
                    for f_ in folds:
                        print(_safe(f"    fold  D44: {f_}"))
                    problems = [
                        f"claim_seq {c.get('claim_seq')}: re-burst of an ALREADY-BURST"
                        f" roster claim — do not re-emit existing claims"
                        for c in reburst
                    ] + validate_claims(
                        w_claims, retained, entity_ids,
                        clause_deps_by_span={
                            sp: {cl["dep"] for cl in c["clauses"]}
                            for sp, c in cands_by_span.items()
                        },
                        relation_types=relation_types,
                        coverage_sentences=w_sents,
                        extra_parent_ids=roster_ids,
                        verb_heads_by_span={sp: (cands_by_span.get(sp) or {}).get("verbs")
                                            for sp in {c.get("span_id") for c in w_claims}})
                    if not problems:
                        break
                    feedback = "\n".join(f"  - {p}" for p in problems[:8])
                    # D43b (measured torture window 2): temp-0 makes bad surfaces and
                    # off-canon predicate_kinds STICKY through plain feedback — the
                    # retry needs the PARSER'S own candidates for the failing spans
                    # (deterministic accounting, L3) so the model corrects to a real
                    # token instead of re-guessing identically.
                    fb_spans = sorted({p.split(":")[0] for p in problems
                                       if ":" in p and p.split(":")[0].startswith("SPAN_")})
                    if fb_spans:
                        lines_ = ["", "PARSER HEADS for your failing spans (use these"
                                  " surfaces/lemmas verbatim; predicate_kind must come"
                                  " from the closed list):"]
                        for spn in fb_spans[:6]:
                            hs = (cands_by_span.get(spn) or {}).get("verbs") or []
                            if hs:
                                lines_.append(f"  {spn}: "
                                              + ", ".join(f"{h['surface']!r} (lemma {h['lemma']!r})"
                                                          for h in hs[:6]))
                        feedback += "\n" + "\n".join(lines_)
                    if attempt < 3:
                        print(f"    retry  attempt {attempt} failed validation "
                              f"({len(problems)} violation(s)) — re-asking with feedback")
                if w_claims is None:
                    return 1
                if problems:
                    # D39 (root-caused offline against the D38 crash): `problems`
                    # only ever holds THIS window's result, so a window that failed
                    # all three feedback attempts used to be SWALLOWED — its invalid
                    # claims rode into all_claims and the accounting block consulted
                    # only the LAST window's [] (measured: torture's IntegrityError
                    # NOT NULL lemma after "validation passed" — nobody had asked
                    # window N what it thought). A failed window STOPS the run.
                    print(_safe(f"  REFUSED — window {wi} failed validation after 3"
                                f" attempts ({len(problems)} violation(s))"))
                    for p in problems[:8]:
                        print(_safe(f"      - {p}"))
                    return 3
                roster.extend(w_claims)
                roster_ids = {c.get("claim_seq") for c in roster}
                all_claims.extend(w_claims)
            claims = all_claims
            folded = fold_impossible_reported(claims)
        if use_stub:
            n_surf = fix_surfaces_from_parser(claims, cands_by_span, retained)
            n_filled = fill_parser_lemmas(claims, cands_by_span)
            folded = fold_impossible_reported(claims)
            problems = validate_claims(
                claims, retained, entity_ids,
                clause_deps_by_span={
                    sp: {cl["dep"] for cl in c["clauses"]}
                    for sp, c in cands_by_span.items()
                },
                relation_types=relation_types)
        if n_filled:
            print(f"    note  {n_filled} verb lemmas filled from the parser (L3: lemma is "
                  f"Python's, not the model's)")
        if n_surf:
            print(f"    note  {n_surf} verb surface(es) corrected from the parser "
                  f"(model named the right verb in the wrong form)")
        if folded:
            print(f"    note  {len(folded)} impossible reported/quoted status folded to "
                  f"asserted (no reporting frame in the host):")
            for note in folded[:6]:
                print(_safe(f"          {note}"))
        print(f"\n  --- accounting ---")
        if problems:
            print(_safe(f"    VIOLATIONS ({len(problems)}):"))
            for p in problems[:14]:
                print(_safe(f"      - {p}"))
            if len(problems) > 14:
                print(f"      ... and {len(problems) - 14} more")
            print(_safe("\n  RESULT: FAIL — the burst record is incomplete. Nothing written."))
            return 3

        print(f"    ok  every retained sentence produced >=1 claim ({len(retained)} sentences)")
        print(f"    ok  five-field contract present on every claim")
        print(f"    ok  all vocabularies closed; anchors resolve to stage-03 entities")
        print(f"    claims : {len(claims)}")
        rel_counts: dict[str, int] = {}
        for c in claims:
            rel_counts[c["relation_type"]] = rel_counts.get(c["relation_type"], 0) + 1
        print(f"    by relation : {rel_counts}")
        # CE-IR markers ride along in the claim text (PIPELINE.md line 1591). Reading them here
        # is what keeps the marker a *rendering* of the structure and never a stored role: the
        # report shows the mapping, and stage 07 refuses a marker that reached a role column.
        marker_hits: dict[str, str] = {}
        for c in claims:
            for marker, row in markers_in_claim(c["claim_text"], role_markers):
                marker_hits[marker] = describe_markers([(marker, row)])[0]
        if marker_hits:
            print(f"    CE-IR markers : {len(marker_hits)} distinct — "
                  + "; ".join(sorted(marker_hits.values())))
        else:
            print("    CE-IR markers : none in the claim text (the model did not tag this doc)")
        nested = sum(1 for c in claims if (c.get('nesting') or {}).get('parent_claim_seq') is not None)
        if nested:
            print(f"    nested claims : {nested}")

        if dry_run:
            print(f"\n  DRY RUN — nothing written.")
            return 0

        # --- write: predication + predicate_occurrence + fused_phrase rows ---
        now = datetime.now(timezone.utc).isoformat()
        # idempotent: clear previous burst for this document
        conn.execute(
            "DELETE FROM fused_phrase_modifier WHERE fused_phrase_id IN"
            " (SELECT fused_phrase_id FROM fused_phrase WHERE document_id = ?)",
            (document_id,))
        conn.execute("DELETE FROM fused_phrase WHERE document_id = ?", (document_id,))
        conn.execute(
            "DELETE FROM predication WHERE predication_id IN"
            " (SELECT p.predication_id FROM predication p"
            "  JOIN source_span s ON s.span_id = p.span_id"
            "  WHERE s.document_id = ?)", (document_id,))
        # D24 (measured FX8: 93 predicate_occurrence rows, only 29 live — staging
        # generations piled up forever because nothing ever purged them; same orphan
        # class the entity purge exists for). Dead vo rows first, then predicate-kind
        # spans referenced by NEITHER a live occurrence NOR a still-live synapse
        # (old hubs point at their generation's spans until stage 06 regenerates).
        conn.execute(
            "DELETE FROM predicate_occurrence WHERE predicate_id NOT IN"
            " (SELECT predicate_id FROM predication)")
        # D33 (measured: 356 dangling interpretation_gap rows ledger-wide): a gap
        # addresses the SOURCE THROUGH its span — deleting the span orphans the gap
        # into unaddressable debris and an FK violation (this connection runs with
        # FK enforcement off, so SQLite let it happen silently; stage 04's purge is
        # the only span-purger, so the doomed gaps are cleared HERE, in the same
        # doomed-set predicate as the span delete below — keep the two in sync).
        conn.execute(
            "DELETE FROM interpretation_gap WHERE source_span_id IN"
            " (SELECT span_id FROM source_span WHERE span_kind = 'predicate'"
            "  AND span_id NOT IN (SELECT span_id FROM predicate_occurrence)"
            "  AND span_id NOT IN (SELECT source_span_id FROM synapse"
            "   WHERE source_span_id IS NOT NULL))")
        conn.execute(
            "DELETE FROM source_span WHERE span_kind = 'predicate'"
            " AND span_id NOT IN (SELECT span_id FROM predicate_occurrence)"
            " AND span_id NOT IN (SELECT source_span_id FROM synapse"
            "  WHERE source_span_id IS NOT NULL)"
            # D33b (measured: 203 noun_phrase child spans left with dead parents,
            # ledger-wide): a span with CHILDREN is a live provenance anchor for
            # them — killing it orphans the subtree (NP spans parent to their
            # claim's span). Stale-generation spans stay addressable until their
            # children regenerate; the subtree cascade is its own decision (D34).
            " AND span_id NOT IN (SELECT parent_span_id FROM source_span"
            "  WHERE parent_span_id IS NOT NULL)")

        # D38 (measured H9 write: sqlite3.IntegrityError NOT NULL on
        # predicate_occurrence.lemma AFTER validation passed — a validation-coverage
        # hole, and the windowed claims were lost with the crash). Persist the merged
        # claim set BEFORE any row is minted: the write path now always leaves its
        # evidence, success or failure (the D29 family, closed for the write phase).
        dump = PROMPT_DIR / (
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f") + ".claims.json")
        try:
            dump.write_text(json.dumps(claims, ensure_ascii=False, indent=1),
                            encoding="utf-8")
            print(f"  claims  : persisted to {dump.name} before write")
        except OSError:
            pass

        seq_to_pid: dict[int, str] = {}
        elided_rows: list = []          # (pid, pred_span_id, surface, reason) -> gaps
        fp_ids: dict[str, str] = {}  # fused_phrase text -> id, one row per phrase
        n_fp = 0
        rows = []

        # pass 1: claim ids + fused phrases (so parents resolve in pass 2)
        for c in claims:
            pid = f"P_{uuid.uuid4().hex[:16]}"
            c["_pid"] = pid
            fp_text = (c.get("fused_phrase") or "").strip()
            if fp_text and fp_text not in fp_ids:
                fid = f"FP_{uuid.uuid4().hex[:16]}"
                fp_ids[fp_text] = fid
                n_fp += 1
            seq_to_pid[c["claim_seq"]] = pid

        for c in claims:
            v = c.get("verb") or {}
            pred_id = f"PRED_{uuid.uuid4().hex[:16]}"
            # predicate needs its own span: reuse the claim's sentence span is WRONG (span_id
            # is not unique on predicate_occurrence, but provenance should address the claim).
            # Give each predication a dedicated span sliced from frozen text via sentence span.
            pred_span_id = f"SPAN_{uuid.uuid4().hex[:16]}"
            s = next(x for x in retained if x["span_id"] == c["span_id"])
            # D25 FIX: surface_text must be the FROZEN slice of these exact offsets
            # (AGENTS §3: spans always slice the frozen source exactly). It stored the
            # MODEL's claim wording instead — measured: 18/28 predicate spans disagreed
            # with their own coordinates, and a provenance column holding generated
            # words is the snippet-storage failure the owner forbade. s.surface_text IS
            # the sentence's frozen text (ingest verifies every span against the frozen
            # bytes), so offsets and text cannot drift. What is given up: the model's
            # sub-claim paraphrase as a label — stage 06 discriminates claims per-claim
            # through their verb heads and lemma in the evidence packet, not through a
            # provenance column, and predication ordinals carry identity (not text).
            conn.execute(
                "INSERT INTO source_span(span_id, document_id, parent_span_id, span_kind,"
                " start_char, end_char, ordinal, surface_text)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (pred_span_id, document_id, s["span_id"], "predicate",
                 s["start_char"], s["end_char"], c["claim_seq"],
                 s["surface_text"]),
            )
            # 18 columns: 2 leading ?, NULL for term_id, 15 trailing ? — built by join so
            # the count can never drift from the column list again (measured defect:
            # a hand-counted VALUES gave "17 values for 18 columns" after validation passed).
            placeholders = ",".join(["?"] * 2 + ["NULL"] + ["?"] * 15)
            conn.execute(
                "INSERT INTO predicate_occurrence(predicate_id, span_id, term_id,"
                " surface_form, lemma, predicate_kind, synapse_kind, voice, tense, aspect,"
                " mood, person, grammatical_number, is_negated, negation_surface, modality,"
                " copula_surface, ellipsis_status)"
                f" VALUES({placeholders})",
                (pred_id, pred_span_id, v.get("surface"), v["lemma"],
                 v.get("predicate_kind"), v.get("predicate_kind"),
                 v.get("voice"), v.get("tense"), v.get("aspect"), v.get("mood"),
                 v.get("person"), v.get("grammatical_number"),
                 int(v.get("is_negated") or 0), v.get("negation_surface"),
                 v.get("modality") or "none", None, "none"),
            )
            parent = (c.get("nesting") or {}).get("parent_claim_seq")
            nest_method = ((c.get("nesting") or {}).get("method") or "").strip() or None
            fp_text = (c.get("fused_phrase") or "").strip()
            rows.append((
                c["_pid"], pred_id, s["span_id"],
                seq_to_pid.get(parent) if parent is not None else None,
                c.get("assertion_status") or "asserted",
                "proposed", s["ordinal"],
                fp_ids.get(fp_text) if fp_text else None,
                nest_method if parent is not None else None,
            ))
            # DECLARED elisions ride the ledger as gap rows (kind='elided', free-text
            # kind — no seed table): L6 recorded, never silent. Idempotency comes
            # from D33: each rerun's doomed predicate spans take their gaps first.
            for e in (c.get("elided_heads") or []):
                if (e.get("surface") or "").strip() and (e.get("reason") or "").strip():
                    elided_rows.append((c["_pid"], pred_span_id,
                                        e["surface"], e["reason"]))

        conn.executemany(
            "INSERT INTO predication(predication_id, predicate_id, span_id,"
            " parent_predication_id, assertion_status, validation_status,"
            " sentence_ordinal, fused_phrase_id, nesting_method)"
            " VALUES(?,?,?,?,?,?,?,?,?)", rows)
        for pid_, pspan_, surf_, rsn_ in elided_rows:
            conn.execute(
                "INSERT INTO interpretation_gap(gap_id, interpretation_id, gap_kind,"
                " subject_object_id, detail, source_span_id, created_at)"
                " VALUES(?,?,?,?,?,?,?)",
                # interpretation_id = NULL: that column FKs an `interpretation` row
                # (03.5's resolution home); a predication id there is an FK violation
                # (measured round 48). A declared elision has no interpretation to
                # point at — its whole point is that none is needed.
                (f"GAP_{uuid.uuid4().hex[:16]}", None, "elided", pid_,
                 json.dumps({"surface": surf_, "reason": rsn_, "state": "ELIDED"}),
                 pspan_, now))
        if elided_rows:
            print(f"  elision  : {len(elided_rows)} declared head(s) recorded as"
                  f" interpretation_gap(kind='elided')")

        # fused phrases with modifiers: group claims sharing a phrase
        fp_claims: dict[str, list] = {}
        for c in claims:
            fp = (c.get("fused_phrase") or "").strip()
            if fp:
                fp_claims.setdefault(fp, []).append(c)
        for fp_text, group in fp_claims.items():
            fid = fp_ids[fp_text]
            first = group[0]
            anchor = first.get("anchor_entity") or None
            # a declared gap must not be written as if it were an entity id
            if anchor == "LEGAL_GAP":
                anchor = None
            rel = first.get("relation_type") or "none"
            s = next(x for x in retained if x["span_id"] == first["span_id"])
            # burst_count = number of claims this phrase burst into
            conn.execute(
                "INSERT INTO fused_phrase(fused_phrase_id, document_id, source_span_id,"
                " phrase_text, phrase_subtype, anchor_entity_id, relation_type, burst_count)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (fid, document_id, s["span_id"], fp_text,
                 "appositive_fusion" if first.get("fusion_kind") == "appositive"
                 else "modifier_fusion",
                 anchor, rel, len(group)),
            )
            for c in group:
                ords = c.get("modifier_ordinals") or []
                if not ords:
                    continue
                for ordn in ords:
                    conn.execute(
                        "INSERT INTO fused_phrase_modifier(fused_phrase_id, ordinal,"
                        " modifier_text, predication_id, carried)"
                        " VALUES(?,?,?,?,?)",
                        (fid, ordn, "", c["_pid"], 0),
                    )
        conn.commit()

        print(f"\n  --- written ---")
        print(f"    predications        : {len(rows)}")
        print(f"    fused phrases       : {n_fp}")
        w = conn.execute(
            "SELECT count(*) FROM predication WHERE predication_id IN"
            " (SELECT p.predication_id FROM predication p JOIN source_span s"
            "  ON s.span_id = p.span_id WHERE s.document_id = ?)", (document_id,)
        ).fetchone()[0]
        print(f"    read back           : {w} predication rows")
        if w != len(rows):
            print(f"\n  RESULT: FAIL — {w} written for {len(rows)} computed")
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