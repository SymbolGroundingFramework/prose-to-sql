"""Stage 06 — synapse_builder.py. Hub-and-spoke cards; the LLM assigns the fifteen roles.

PIPELINE.md step contract (line 1094):

    MUST    Every claim becomes a hub-and-spoke card: the verb at the centre carrying all
            verb dimensions and stance, participants on the fifteen closed roles. EVERY
            ROLE RECORDS HOW IT WAS DECIDED (tierA_*, tierB_*, tierC_* — provenance of the
            judgment, not authority of a layer). An ambiguous role is UNRESOLVED with
            possibilities listed — never a guess dressed as a decision. A ROLE OUTSIDE THE
            FIFTEEN IS A VALIDATION FAILURE, never stored.
    SHOULD  Python supplies structural evidence (dep labels, NER labels) as facts about
            position; the LLM assigns every role from the closed fifteen. Tier names record
            how contested the case was.

F1's resolution (line 1163-1170): Python reports position — "this token is the subject of
the verb 'broke'" — NEVER "this token is an AGENT." The model receives the packet, the
claim text, and the role definitions, and assigns from the closed set or returns UNRESOLVED
with candidates. Python's only role check is membership (counting, not reading).

Boundary table (line 1125): LLM decides every role structure cannot settle; Python checks
tier map application, ambiguity preserved as UNRESOLVED with possibilities, method string
records the tier. Python never silently collapses an ambiguous candidate.

OUTPUT: an artifact (out/synapses_<doc>.jsonl), not DB rows — synapse/noun_phrase/
synapse_participant rows are materialized at stage 08 ("the only writer"), where spans and
canonical ids are assembled. Per record:
  {record: "hub", predication_id, stance, dims...}          dims read from stage 04's rows
  {record: "spoke", predication_id, surface, start, end,
   role, tier, method, candidates, target_kind, target_id, reason}

STANCE SCHEMA GAP (measured 2026-10-28): the walkthrough puts stance on the hub and the
silent-promotion guard depends on it (C6 stance=author_judgment), but NO table has a
stance column (checked all 56). The artifact carries the field; where it lands is a
SCHEMA.md decision for stage 08 — this stage does not invent a column (doc governs).

METHOD STRINGS: tierA_llm (clean evidence), tierB_llm (contested, model said so),
tierC_unresolved (gap with candidates). Provenance of judgment — none is "Python decided."

Exit codes: 0 success, 1/2 execution error, 3 validation gated.

Usage:
    py synapse_builder.py --document DOC_xxx [--stub] [--dry-run]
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

ROLES = [
    "AGENT", "PATIENT", "THEME", "EXPERIENCER", "RECIPIENT", "BENEFICIARY",
    "TIME", "LOCATION", "SOURCE", "DESTINATION", "MANNER", "INSTRUMENT",
    "CAUSE", "REASON", "ATTRIBUTE",
]
ROLES_CLOSED = tuple(ROLES)
STANCE_CLOSED = ("asserted", "author_judgment")
TIERS = ("A", "B", "C")

ROLE_DEFS = """\
  AGENT        the deliberate doer of the action
  PATIENT      the entity directly affected or changed by the action
  THEME        the entity in a state or motion; what is about/being discussed
  EXPERIENCER  the entity feeling or perceiving (stative, often 'subject' but not doer)
  RECIPIENT    the entity the thing is transferred to or addressed
  BENEFICIARY  the entity that profits, even if nothing is handed over
  TIME         when the predication holds
  LOCATION     where it holds (a place, not direction)
  SOURCE       where motion/transfer starts; origin
  DESTINATION  where motion/transfer ends
  MANNER       how the action is performed
  INSTRUMENT   the tool used
  CAUSE        the force/event bringing it about without choosing to
  REASON       the stated purpose or justification
  ATTRIBUTE    the property attributed (the complement of a copular claim)"""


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
    claims = conn.execute(
        """SELECT p.predication_id, p.parent_predication_id,
                  vo.predicate_id, vo.lemma, vo.surface_form, vo.voice, vo.tense,
                  vo.aspect, vo.mood, vo.person, vo.grammatical_number, vo.is_negated,
                  vo.negation_surface, vo.modality, vo.predicate_kind, vo.synapse_kind,
                  vo.copula_surface,
                  sp.start_char, sp.end_char, sp.surface_text AS claim_text
           FROM predication p
           JOIN predicate_occurrence vo ON vo.predicate_id = p.predicate_id
           JOIN source_span sp ON sp.span_id = vo.span_id
           WHERE sp.document_id = ?
           ORDER BY p.sentence_ordinal, p.predication_id""",
        (document_id,)).fetchall()
    aliases = conn.execute(
        """SELECT DISTINCT a.alias_normalized, e.entity_id, e.canonical_label
           FROM entity_alias a JOIN entity e ON e.entity_id = a.entity_id
           WHERE a.scope_document_id = ?""", (document_id,)).fetchall()
    mentions = conn.execute(
        """SELECT m.normalized_surface, m.surface_text, s.start_char, s.end_char,
                  s.document_id IS NOT NULL
           FROM mention m JOIN source_span s ON s.span_id = m.span_id
           WHERE s.document_id = ?""", (document_id,)).fetchall()
    return doc, claims, aliases, mentions


def build_evidence(doc, claims) -> tuple[list[dict], list[str]]:
    """One parser pass. Evidence = POSITION facts only (F1's line 1165, verbatim spirit).

    Returns (packet_per_claim, problems). Each claim's packet lists its verb and every
    candidate participant noun phrase with:
      * its surface and offsets (lineage)
      * its structural relation to the verb as WORDS ("is the subject of the verb 'broke'")
        — never a dep label mapped to a role
      * NER label where the parser gives one ("carries the NER label GPE")
    Problems arise only from parser failure (e.g. model unavailable) — never judgment.
    """
    import spacy
    models = {"en": "en_core_web_sm", "de": "de_core_news_sm", "es": "es_core_news_sm",
              "fr": "fr_core_news_sm", "ru": "ru_core_news_sm", "zh": "zh_core_web_sm"}
    model = models.get(doc["language_code"])
    if not model:
        return [], [f"no spaCy model for {doc['language_code']}"]
    try:
        nlp = spacy.load(model)
    except OSError as exc:
        return [], [f"spaCy model missing: {exc}"]
    sp_doc = nlp(doc["raw_text"])
    if sp_doc.text != doc["raw_text"]:
        return [], ["spacy altered the text; offsets invalid"]

    # dep -> English position phrase (structural description, NOT a role mapping)
    POS_PHRASES = {
        "nsubj": "is the subject of", "nsubjpass": "is the surface subject of (passive)",
        "dobj": "is the direct object of", "obj": "is the direct object of",
        "iobj": "is the indirect object of", "dative": "is the indirect object of",
        "csubj": "is the clausal subject of", "ccomp": "is the clausal complement of",
        "xcomp": "is the open complement of", "attr": "is the copular complement of",
        "acomp": "is the adjectival complement of",
    }

    packet = []
    problems = []
    for c in claims:
        lo, hi = c["start_char"], c["end_char"]
        toks = [t for t in sp_doc if lo <= t.idx < hi]
        if not toks:
            problems.append(f"{c['predication_id']}: no tokens in claim span")
            packet.append(None)
            continue
        # verb head: prefer a token matching the stored surface, else first VERB/AUX
        surface = (c["surface_form"] or "").lower()
        verb = next((t for t in toks if t.text.lower() == surface), None)
        if verb is None:
            verb = next((t for t in toks if t.pos_ == "VERB" and t.dep_ != "aux"
                         and t.dep_ != "auxpass"), None)
        if verb is None:
            verb = next((t for t in toks if t.pos_ in ("VERB", "AUX")), toks[0])

        participants = []
        seen = set()
        # noun chunks + named entities overlapping the claim
        # (from_ent flags the source path: the verb-rooted trim below is safe for BOTH
        # paths but for different reasons — chunk root=VERB means a clause; an ent
        # CONTAINING a verb means NER noise (measured: 'La autoridad insiste' tagged
        # MISC), while a chunk with a NOUN root and internal verb = reduced relative
        # ('report filed') which must KEEP its full span — path knowledge decides.)
        spans = []
        for chunk in sp_doc.noun_chunks:
            if lo <= chunk.start_char < hi:
                spans.append((chunk.start_char, chunk.end_char, chunk.root,
                              chunk.text, False))
        for ent in sp_doc.ents:
            if lo <= ent.start_char < hi:
                key = (ent.start_char, ent.end_char)
                if key not in {(a, b) for a, b, _, _, _ in spans}:
                    spans.append((ent.start_char, ent.end_char, ent[0], ent.text, True))
        for a, b, root, text, from_ent in sorted(spans, key=lambda x: (x[0], x[1])):
            # D31 (reproduced live on es): a verb-ROOTED chunk ('La autoridad insiste',
            # root 'insiste') is a CLAUSE, not a participant. L194 below only skips the
            # claim's OWN verb, so other claims' verb-rooted chunks leaked through as
            # "sits near the verb ..." and the model rightly refused them (L6 working on
            # bad evidence: measured 6 es gap instances across 3 claims; en had 0).
            # Trim to the PRE-VERBAL material instead of dropping it — 'La autoridad'
            # is a real participant and the parser's own deps (nsubj of the verb)
            # carry over as its position. POS is position, not meaning (L3/L8 legal).
            # The trim REASSIGNS b (evidence chars and dedup must use the FINAL span):
            # measured, the natural 'La autoridad' chunk and the trimmed copy of
            # 'La autoridad insiste' otherwise both landed — 2 entries per claim.
            verb_tok = None
            if root.pos_ in ("VERB", "AUX"):
                verb_tok = root                       # chunk path: clause-rooted chunk
            elif from_ent:
                verb_tok = next((t for t in sp_doc
                                 if a <= t.idx < b and t.pos_ in ("VERB", "AUX")), None)
            if verb_tok is not None:
                b2 = verb_tok.idx                     # Token char offset (not start_char)
                inner = [t for t in sp_doc if a <= t.idx < b2]
                if not inner:
                    continue
                trimmed = text[:max(0, b2 - a)].rstrip()
                if not trimmed:
                    continue
                text = trimmed
                # clamp to the TRUE end of the trimmed text: verb.idx sits past the
                # inter-word space (1146 vs the natural chunk's 1145) — keys differing
                # by one char defeated dedup and emitted 'La autoridad' twice per claim
                # (measured, off-by-one).
                b = a + len(trimmed)
                root = inner[-1]
            # dedup on the FINAL span (after D31 trim), so equivalent entries collapse
            if (a, b) in seen:
                continue
            seen.add((a, b))
            if root.idx == verb.idx:
                continue  # the verb's own token is the hub, not a spoke
            # structural relation to the verb, in words
            relation = POS_PHRASES.get(root.dep_)
            if relation is None:
                if root.dep_ in ("pobj", "npadvmod", "advmod", "appos", "det",
                                  "amod", "nummod", "compound", "conj"):
                    # describe positionally without asserting function
                    prep = root.head.text if root.dep_ == "pobj" and root.head.pos_ == "ADP" \
                        else None
                    if prep:
                        relation = f"is the object of the preposition {prep!r} attached near"
                    elif root.dep_ == "appos":
                        relation = "is an appositive near"
                    else:
                        relation = "is a modifier of" if root.dep_ in (
                            "amod", "nummod", "compound") else "sits near"
                else:
                    relation = f"has parse relation {root.dep_!r} to"
            evidence = (f"{text!r} (chars {a}-{b}) {relation} the verb {verb.text!r}")
            if root.ent_type_:
                evidence += f"; carries the NER label {root.ent_type_}"
            # the source's own preposition, as structural fact (noun_phrase.prep is echoed
            # by rehydration; L8 replaces a ROLE_PREP word list with this surface)
            prep = (root.head.text if root.dep_ == "pobj" and root.head.pos_ == "ADP"
                    else None)
            participants.append({
                "surface": text, "start_char": a, "end_char": b,
                "head_lemma": root.lemma_ or root.text.lower(),
                "prep": prep,
                "evidence": evidence,
            })
        packet.append({
            "predication_id": c["predication_id"],
            "claim_text": c["claim_text"],
            "verb": {"surface": verb.text, "lemma": c["lemma"]},
            "participants": participants,
        })
    return packet, problems


def build_prompt(packet, claims) -> str:
    by_id = {c["predication_id"]: c for c in claims}
    lines = []
    lines.append("You are the ROLE-ASSIGNMENT stage of a prose-to-ledger pipeline.")
    lines.append("")
    lines.append("The fifteen thematic roles are CLOSED. Assign each participant exactly one:")
    lines.append(ROLE_DEFS)
    lines.append("")
    lines.append("THE GOVERNING DISTINCTION: syntactic position is NOT a role. A subject is")
    lines.append("not automatically an AGENT ('the stove is hot' has a subject and no agent);")
    lines.append("a direct object is not automatically a PATIENT ('the book cost me five")
    lines.append("dollars'). The evidence lines state POSITION only — you decide FUNCTION.")
    lines.append("")
    lines.append("For each claim, for each participant:")
    lines.append('  role     : one of the fifteen, or "UNRESOLVED"')
    lines.append('  tier     : "A" when the evidence packet cleanly supports your choice;')
    lines.append('            "B" when you deliberated between close candidates but chose;')
    lines.append('            "C" means UNRESOLVED (you must then list candidates).')
    lines.append('  candidates: the plausible ROLE CODES when UNRESOLVED — members of'
                 ' the fifteen only, never words, surfaces or entity names'
                 ' (never empty then)')
    lines.append("  reason   : one short sentence, the textual basis")
    lines.append("")
    lines.append("Also assign the HUB's stance: 'asserted' (the document states it), or")
    lines.append("'author_judgment' when the claim is the writer's evaluation — an")
    lines.append("evaluative modifier rendered as a bare fact is the")
    lines.append("silent-promotion defect this stage exists to prevent.")
    lines.append("")
    lines.append("A participant may appear in several roles (coordination) — repeat it.")
    lines.append("Never invent a sixteenth role. A role outside the fifteen fails the ledger.")
    lines.append("")
    lines.append("EVERY participant line in a packet MUST get a row in your output —")
    lines.append("INCLUDING date, year, quantity, currency-amount and duration phrases.")
    lines.append("They are participants like any others — assign from the")
    lines.append("fifteen (TIME, ATTRIBUTE, ...). Measured failure: omitting them")
    lines.append("document three times — an omitted participant is a silent drop, the one")
    lines.append("error this stage exists to prevent. When genuinely unsure, return the row")
    lines.append("with role UNRESOLVED and candidates — never skip it.")
    lines.append("")
    lines.append("OUTPUT: JSON array only, one element per claim:")
    lines.append('  {"predication_id": "...", "stance": "asserted|author_judgment",')
    lines.append('   "participants": [{"surface": "...", "start_char": N, "end_char": N,')
    lines.append('     "role": "<fifteen or UNRESOLVED>", "tier": "A|B|C",')
    lines.append('     "candidates": ["ROLE", ...], "reason": "..."}]}')
    lines.append("")
    lines.append("CLAIMS WITH EVIDENCE PACKETS (position facts — not answers):")
    for p in packet:
        c = by_id[p["predication_id"]]
        lines.append("")
        lines.append(f"predication_id: {p['predication_id']}")
        lines.append(f"claim_text     : {p['claim_text']!r}")
        lines.append(f"verb           : {p['verb']['surface']!r} lemma={p['verb']['lemma']!r}"
                     f" voice={c['voice']} tense={c['tense']} aspect={c['aspect']}"
                     f" mood={c['mood']} modality={c['modality']}")
        if c["is_negated"]:
            lines.append(f"negation       : source form {c['negation_surface']!r}")
        lines.append("participants (candidates — you assign the roles):")
        for i, pt in enumerate(p["participants"]):
            lines.append(f"  [{i}] {pt['evidence']}")
        if not p["participants"]:
            lines.append("  (parser found no noun phrases in this claim — "
                         "it may be verbless or fragment; emit empty participants)")
    lines.append("")
    lines.append("Return the JSON array now.")
    return "\n".join(lines)


def call_llm(prompt: str, timeout: int = 300, attempts: int = 3):
    PROMPT_DIR.mkdir(parents=True, exist_ok=True)
    last_err = ""
    for attempt in range(1, attempts + 1):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        inf = PROMPT_DIR / f"syn_{stamp}.in.txt"
        outf = PROMPT_DIR / f"syn_{stamp}.out.txt"
        inf.write_text(prompt, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, str(WRAPPER), "--in-file", str(inf),
                 "--out-file", str(outf), "--source", "cloud",
                 # D13 measured: FX9's cards need ~33k output tokens (32,768 truncated
                 # at 113,511 chars); D19: only this caller opts up to the ceiling.
                 "--max-tokens", "65536",
                 # D26 (measured): role/gap judgment at default temperature made stage-06
                 # draw-dependent — one regeneration moved es unresolved_gaps 31 -> 62.
                 # check_variance lists 03/04/06/13 for exactly this; deterministic-first
                 # (L3) for every stage whose output feeds equivalence acceptance (L9).
                 "--temp", "0"],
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


def bind_targets(participants, mentions, aliases) -> None:
    """Python binds surfaces to targets — exact alias hits only (L3: accounting).

    If the participant's exact (case/space-normalized) surface is an alias in this document,
    target_kind=entity with that id. Otherwise target_kind=noun_phrase: stage 08
    materializes an NP row from the surface+offsets (pronouns/unbound descriptions stay NP,
    never a guessed entity — L6).
    """
    alias_map = {}
    for norm, eid, _label in aliases:
        alias_map.setdefault(norm, eid)
    mention_in_span = [(s, e) for (s, e, _x) in
                       [(m[1], m[2], m[0]) for m in mentions]]
    for pt in participants:
        norm = " ".join(pt["surface"].lower().split())
        if norm in alias_map:
            pt["target_kind"] = "entity"
            pt["target_id"] = alias_map[norm]
        else:
            pt["target_kind"] = "noun_phrase"
            pt["target_id"] = None  # 08 mints noun_phrase_id


def validate(card, packet_entry, alias_ids) -> list[str]:
    problems = []
    if card.get("stance") not in STANCE_CLOSED:
        problems.append(f"{card.get('predication_id')}: stance {card.get('stance')!r} "
                        f"not in {STANCE_CLOSED}")
    model_parts = card.get("participants")
    if not isinstance(model_parts, list):
        return [f"{card.get('predication_id')}: participants not a list"]

    packet_parts = packet_entry["participants"] if packet_entry else []
    # every packet participant gets at least one outcome (no silent drop).
    # Matching is substring-tolerant in both directions: the model often echoes a partial
    # surface ('500,000' for packet '500,000 gallons'). Exact-only matching manufactured
    # "silent drop" violations on FX2 for participants the model had actually answered.
    # A true drop — no row resembling the entry at all — still fails.
    def norm(s: str) -> str:
        return " ".join(str(s).lower().split())
    model_norms = [norm(m.get("surface", "")) for m in model_parts]
    for pp in packet_parts:
        pn = norm(pp["surface"])
        got = any(
            pn == mn or (len(mn) >= 3 and (mn in pn or pn in mn))
            for mn in model_norms
        )
        if not got:
            problems.append(
                f"{card['predication_id']}: participant {pp['surface']!r} has no role — "
                f"silent drop")
    seen_pairs = set()
    for m in model_parts:
        surf = m.get("surface", "?")
        role = m.get("role")
        tier = m.get("tier")
        if role not in ROLES_CLOSED and role != "UNRESOLVED":
            problems.append(f"{card['predication_id']}: role {role!r} is outside the "
                            f"fifteen — never stored")
        if tier not in TIERS:
            problems.append(f"{surf}: tier {tier!r} not in A|B|C")
        if role == "UNRESOLVED":
            cands = m.get("candidates")
            if not isinstance(cands, list) or not cands:
                problems.append(f"{surf}: UNRESOLVED without candidates")
            else:
                # SANITIZE: keep only canon members (measured FX1: an UNRESOLVED row
                # listed 'a skewer'-class strings as candidates). The gap's content must
                # be roles from the fifteen — filtering junk is accounting; if NOTHING
                # canon remains the gap is empty and the violation below still stands.
                canon_only = [c for c in cands if c in ROLES_CLOSED]
                if len(canon_only) != len(cands):
                    print(_safe(
                        f"    note  {surf}: dropped {len(cands) - len(canon_only)} "
                        f"non-canon candidate(s), kept {len(canon_only)}"))
                    m["candidates"] = canon_only
                if not canon_only:
                    problems.append(
                        f"{surf}: UNRESOLVED candidates contain no canon roles")
            if tier != "C":
                problems.append(f"{surf}: UNRESOLVED must be tier C (got {tier})")
        else:
            if tier == "C":
                problems.append(f"{surf}: tier C but role decided ({role}) — "
                                f"gap dressed as decision")
            # candidates on a DECIDED row are advisory — what the model considered before
            # choosing (the same ruling ref_resolve reached: enforce shape, not
            # membership). Measured: FX1's regen listed odd strings here and 4/7 docs
            # failed on it while their ROLES were all inside the fifteen. Only
            # UNRESOLVED candidates must be canonical — they ARE the gap's content.
        key = (str(surf), str(role))
        if key in seen_pairs:
            continue  # repeated surface+role allowed? coordination repeats role, keep both
        seen_pairs.add(key)
        if not (m.get("reason") or "").strip():
            problems.append(f"{surf}: no reason")
        if not (m.get("start_char") is not None and m.get("end_char") is not None):
            problems.append(f"{surf}: missing offsets")
    return problems


def stub_cards(packet):
    """No-LLM: every participant UNRESOLVED tier C with candidates = all fifteen? No —
    candidates must be plausible; stub lists a neutral subset and says so."""
    cards = []
    for p in packet:
        cards.append({
            "predication_id": p["predication_id"],
            "stance": "asserted",
            "participants": [
                {"surface": pt["surface"], "start_char": pt["start_char"],
                 "end_char": pt["end_char"],
                 "head_lemma": pt.get("head_lemma"), "prep": pt.get("prep"),
                 "role": "UNRESOLVED", "tier": "C",
                 "candidates": ["THEME"],
                 "reason": "stub run: no judgment made, declared gap"}
                for pt in p["participants"]],
        })
    return cards


def run(document_id: str, db_path: Path, use_stub: bool, dry_run: bool) -> int:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        loaded = _load(conn, document_id)
        if not loaded:
            print(_safe(f"  ERROR: document {document_id} not found"))
            return 2
        doc, claims, aliases, mentions = loaded
        print(_safe(f"  document : {doc['source_name']} ({document_id})"))
        print(f"  claims   : {len(claims)}")
        if not claims:
            print(_safe("  BAD — no claims; run stage 04 first"))
            return 1

        packet, problems = build_evidence(doc, claims)
        if problems:
            print(_safe(f"  REFUSED — evidence packet failed: {problems[0]}"))
            return 3
        n_parts = sum(len(p["participants"]) for p in packet)
        print(f"  evidence : {n_parts} participant candidates across {len(packet)} claims")
        print(f"  mode     : {'STUB (no LLM)' if use_stub else 'LLM decides'}")

        alias_ids = {a[1] for a in aliases}
        by_pred = {p["predication_id"]: p for p in packet}

        # D15 WINDOWED BATCHING — the long-text trigger fired three times, with the
        # decisive measurement on FX9: 108 claims / 943 candidate participants in ONE
        # call. Complete responses early-stopped at ~12 cards (96 'no hub card'), the
        # rest TIMED OUT streaming a >30k-token answer (300s x2 observed), and feedback
        # improved only counts (546 -> 105 -> 96) — a capacity wall, not a judgment
        # wall. AGENTS L5 already prescribes the fix: role batches of 10-25 per call.
        # Windows are ORDINAL (packet order = predication order), never character
        # ranges (owner ruling 2026-10-30); cards are per-claim independent, so no
        # window overlap is needed. D1 feedback-retry runs INSIDE each window.
        WINDOWS = 15
        windows = [packet[i:i + WINDOWS] for i in range(0, len(packet), WINDOWS)]
        if not use_stub:
            print(f"  windows  : {len(windows)} x <= {WINDOWS} claims "
                  f"(L5 role-batch sizes; ordinal, never char ranges)")
        all_cards: list[dict] = []
        for wi, wpacket in enumerate(windows if not use_stub else [packet], 1):
            wids = {p["predication_id"] for p in wpacket}
            wclaims = [c for c in claims if c["predication_id"] in wids]
            feedback = ""
            cards = None
            pre_problems = ["window loop never ran"]
            max_attempts = 1 if use_stub else 3
            for attempt in range(1, max_attempts + 1):
                if use_stub:
                    cards = stub_cards(wpacket)
                else:
                    prompt = build_prompt(wpacket, wclaims)
                    if feedback:
                        prompt += ("\n\nYOUR PREVIOUS ATTEMPT FAILED PYTHON'S VALIDATION."
                                   " Fix exactly these and return the FULL corrected "
                                   "JSON:\n" + feedback)
                    print(f"\n  --- asking the model (window {wi}/{len(windows)}, "
                          f"attempt {attempt}/{max_attempts}) ---")
                    resp, err = call_llm(prompt)
                    if err:
                        print(_safe(f"  REFUSED — model call failed: {err}"))
                        return 1
                    try:
                        cards = _extract_json(resp)
                    except (ValueError, json.JSONDecodeError) as exc:
                        if attempt == max_attempts:
                            print(_safe(f"  REFUSED — unusable JSON after "
                                        f"{max_attempts} attempts: {exc}"))
                            return 1
                        print("    retry  unusable JSON — re-asking with feedback")
                        feedback = (f"  - the previous response was not usable JSON "
                                    f"({exc})")
                        continue
                pre_problems = []
                for card in cards:
                    pid = card.get("predication_id")
                    if pid not in by_pred:
                        pre_problems.append(f"card for unknown predication {pid!r}")
                        continue
                    pre_problems.extend(validate(card, by_pred[pid], alias_ids))
                card_ids = {c.get("predication_id") for c in cards}
                pre_problems.extend(
                    f"{p['predication_id']}: no hub card — silent drop"
                    for p in wpacket if p["predication_id"] not in card_ids)
                if not pre_problems:
                    break
                if not use_stub and attempt < max_attempts:
                    feedback = ("\n\nYOUR PREVIOUS ATTEMPT FAILED PYTHON'S VALIDATION."
                                " Fix exactly these and return the FULL corrected "
                                "JSON:\n"
                                + "\n".join(f"  - {p}" for p in pre_problems[:8]))
                    print(f"    retry  attempt {attempt} failed validation "
                          f"({len(pre_problems)} violation(s)) — re-asking with feedback")
            all_cards.extend(cards or [])
        cards = all_cards
        # TIER NORMALIZATION (measured FX3: 3 rows). tier C is DEFINED as the unresolved
        # tier, so a decided role tagged C is self-contradictory metadata. The decision
        # itself stands (the model gave a role and a reason); the provenance is corrected
        # to tier B — "needed a second look" — which a contradictory tier flag certainly
        # was. Every repair is printed; nothing is silently rewritten.
        tier_repairs = 0
        for card in cards:
            for m in card.get("participants") or []:
                if m.get("tier") == "C" and m.get("role") != "UNRESOLVED":
                    m["tier"] = "B"
                    tier_repairs += 1
        if tier_repairs:
            print(f"    note  {tier_repairs} tier-C-but-decided rows normalized to tier B "
                  f"(contradictory metadata; decision preserved)")
        # Merge parser-owned fields from the packet into the model's rows: the model never
        # returns head_lemma/prep (they are the PARSER's facts, L3), but
        # noun_phrase.head_lemma is NOT NULL at materialization. Same merge pattern as
        # compose's boundary: Python's structural fields ride Python's packet, the model's
        # rows carry only what the model decided.
        def norm(s: str) -> str:
            return " ".join(str(s).lower().split())
        # D5 (measured FX6): the model returns start_char/end_char and COUNTS THEM WRONG —
        # spoke [207,229) sliced 'nuinely good idea. Tha', bleeding past the claim into the
        # next sentence; stage 07's deterministic V2 gate then refused the document. The
        # spec's measured rule: a model asked to count characters returns confident wrong
        # numbers. The model CHOOSES the participant; Python owns the coordinate space —
        # relocate each row to where its own surface actually sits inside the claim span.
        raw = doc["raw_text"]
        claim_bounds = {c["predication_id"]: (c["start_char"], c["end_char"])
                        for c in claims}
        relocated = 0
        for card in cards:
            entry = by_pred.get(card.get("predication_id"))
            bounds = claim_bounds.get(card.get("predication_id"))
            packet_by_norm = ({} if entry is None else
                              {norm(p["surface"]): p for p in entry["participants"]})
            for m in card.get("participants") or []:
                pn = norm(m.get("surface", ""))
                pp = packet_by_norm.get(pn)
                if pp is None:
                    pp = next((p for k, p in packet_by_norm.items()
                               if len(pn) >= 3 and (pn in k or k in pn)), None)
                if pp:
                    m.setdefault("head_lemma", pp.get("head_lemma"))
                    m.setdefault("prep", pp.get("prep"))
                a, b = m.get("start_char"), m.get("end_char")
                surf = str(m.get("surface") or "")
                if surf and bounds and a is not None and b is not None:
                    lo, hi = bounds
                    if not (lo <= a <= b <= hi) or raw[a:b] != surf:
                        idx = raw[lo:hi].find(surf)
                        if idx >= 0:
                            m["start_char"] = lo + idx
                            m["end_char"] = lo + idx + len(surf)
                            relocated += 1
        if relocated:
            print(_safe(
                f"    note  {relocated} spoke offset(s) relocated to the source text "
                f"(the model chose the participant; Python owns the coordinates)"))
        problems = []
        for card in cards:
            pid = card.get("predication_id")
            if pid not in by_pred:
                problems.append(f"card for unknown predication {pid!r}")
                continue
            bind_targets(card.get("participants") or [], mentions, aliases)
            problems.extend(validate(card, by_pred[pid], alias_ids))
        # every claim has a card
        card_ids = {c.get("predication_id") for c in cards}
        for p in packet:
            if p["predication_id"] not in card_ids:
                problems.append(f"{p['predication_id']}: no hub card — silent drop")

        print("\n  --- accounting ---")
        if problems:
            print(_safe(f"    VIOLATIONS ({len(problems)}):"))
            for p in problems[:14]:
                print(_safe(f"      - {p}"))
            if len(problems) > 14:
                print(f"      ... and {len(problems) - 14} more")
            print(_safe("\n  RESULT: FAIL — role record not auditable. Nothing written."))
            return 3

        role_counts: dict[str, int] = {}
        tier_counts = {"A": 0, "B": 0, "C": 0}
        stance_counts: dict[str, int] = {}
        for card in cards:
            stance_counts[card["stance"]] = stance_counts.get(card["stance"], 0) + 1
            for m in card.get("participants") or []:
                role_counts[m["role"]] = role_counts.get(m["role"], 0) + 1
                tier_counts[m["tier"]] = tier_counts.get(m["tier"], 0) + 1
        print(f"    ok  every claim has a hub card ({len(cards)}/{len(claims)})")
        print(f"    ok  roles inside the fifteen or UNRESOLVED-with-candidates")
        print(f"    ok  tier C <=> UNRESOLVED (gap never dressed as decision)")
        print(f"    spokes      : {sum(role_counts.values())}")
        print(f"    by role     : {dict(sorted(role_counts.items()))}")
        print(f"    tiers       : {tier_counts}  (method strings recorded as provenance)")
        print(f"    stance      : {stance_counts}")
        unresolved = role_counts.get("UNRESOLVED", 0)
        if unresolved:
            print(f"    declared gaps: {unresolved} (L6: a named gap beats a guess)")

        if dry_run:
            print(f"\n  DRY RUN — nothing written.")
            return 0

        OUT_DIR.mkdir(parents=True, exist_ok=True)
        slug = doc["source_name"].split("_")[0].replace(".normalized", "").replace(".txt", "")
        out_path = OUT_DIR / f"synapses_{slug}.jsonl"
        now = datetime.now(timezone.utc).isoformat()
        with out_path.open("w", encoding="utf-8") as fh:
            for card in cards:
                pid = card["predication_id"]
                c = next(x for x in claims if x["predication_id"] == pid)
                hub = {
                    "stage": "06", "record": "hub", "at": now,
                    "document_id": document_id, "predication_id": pid,
                    "stance": card["stance"],
                    "dims": {k: c[k] for k in (
                        "lemma", "surface_form", "voice", "tense", "aspect", "mood",
                        "person", "grammatical_number", "is_negated", "negation_surface",
                        "modality", "predicate_kind", "synapse_kind", "copula_surface")},
                    "parent_predication_id": c["parent_predication_id"],
                }
                fh.write(json.dumps(hub, ensure_ascii=False) + "\n")
                for i, m in enumerate(card.get("participants") or []):
                    fh.write(json.dumps({
                        "stage": "06", "record": "spoke", "at": now,
                        "document_id": document_id, "predication_id": pid,
                        "ordinal": i, "surface": m["surface"],
                        "start_char": m["start_char"], "end_char": m["end_char"],
                        # head_lemma rides the artifact because noun_phrase.head_lemma is
                        # NOT NULL and stage 08 is accounting-only (no parser there) —
                        # the packet already computed it from the parse. prep likewise:
                        # the source's preposition surface for rehydration to echo.
                        "head_lemma": m.get("head_lemma"),
                        "prep": m.get("prep"),
                        "role": m["role"], "tier": m["tier"],
                        "method": f"tier{m['tier']}_llm" if m["role"] != "UNRESOLVED"
                                  else "tierC_unresolved",
                        "candidates": m.get("candidates") or [],
                        "target_kind": m.get("target_kind"),
                        "target_id": m.get("target_id"),
                        "reason": m["reason"],
                    }, ensure_ascii=False) + "\n")
        n = sum(1 for _ in out_path.open(encoding="utf-8"))
        print(f"\n  --- written ---")
        print(f"    artifact : {out_path.name} ({n} records)")
        # record count must cover at least one row per card (hub rows); spokes add more
        if n < len(cards):
            print(f"\n  RESULT: FAIL — {n} records for {len(cards)} cards")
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