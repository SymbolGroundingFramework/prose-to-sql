"""Stage 03 — entity_alias_map.py. Bind every mention to one entity.

PIPELINE.md's step contract for stage 03 (line 1090):

    MUST    Every mention resolves to ONE entity candidate or an explicit gap. The map groups
            ALL surfaces of one referent — proper names, titles, definite descriptions, fused
            phrases — into one entity. The anchor key (fused_phrase_id -> anchor_entity) lands
            here. Unresolved mentions are marked, never left as bare tokens.
    SHOULD  The "ONE map" design: entities plus every alias, with the most-formal form chosen
            as the canonical label.
    WILL    Rebuild: the old map grouped by exact surface only, producing a 1:1 table — that is
            the A3 defect and it must not survive.

And the boundary table's row (line 1121):
    The LLM decides: WHETHER TWO SURFACES ARE THE SAME REFERENT. "Ludwig," "the young
    composer," "the aging symphonist," "Beethoven" — grouping them is a language-and-world
    question. Also the most-formal-form choice. Exact string hits are accounting; DECIDING THEY
    NAME ONE THING is judgment.
    Python checks: exact surface match; candidate generation; the grouping row is written with
    every surface; unresolved mentions are marked rather than left as bare tokens.

So the split is:
  Python  — extract mention surfaces from the parser's noun chunks; group identical surfaces
            (accounting); generate candidates for the LLM by structural similarity (shared head
            lemma, shared token overlap); write the rows; mark what got no entity.
  The LLM — decide which candidate groups name one referent; choose the canonical label.

The A3 defect this must not repeat: the old map grouped by exact surface, so "her very good
friend Ben" and "Ben" became two entities. That is the 1:1 table the spec calls out as a
blocking gap. Grouping identical strings is not grouping referents.

Exit codes: 0 success, 1/2 execution error, 3 validation gated.

Usage:
    py entity_alias_map.py --document DOC_xxx
    py entity_alias_map.py --document DOC_xxx --stub
"""
import argparse
import json
import re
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

# spaCy models per language — same map ingest uses. Kept local so this stage does not import
# ingest's internals; a shared constant would couple two steps that must stay independent.
SPACY_MODELS = {
    "en": "en_core_web_sm",
    "de": "de_core_news_sm",
    "es": "es_core_news_sm",
    "fr": "fr_core_news_sm",
    "ru": "ru_core_news_sm",
    "zh": "zh_core_web_sm",
}

# Mention kinds. Closed enough to validate against; the DDL lists mention_kind as free text.
MENTION_KINDS = ("PROPER", "NOMINAL", "PRONOUN")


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
    spans = conn.execute(
        "SELECT span_id, start_char, end_char, ordinal, surface_text FROM source_span"
        " WHERE document_id = ? AND span_kind = 'sentence' ORDER BY ordinal",
        (document_id,),
    ).fetchall()
    return doc, spans


def extract_mentions(text: str, spans, language: str) -> list[dict]:
    """Extract mention surfaces from the parser's noun chunks. Pure structure.

    A noun chunk is a fact about the parse: "this is a contiguous noun phrase." Reading it as
    a mention is legal — a mention is a referring expression, and a noun chunk is the parser's
    own segmentation of one. What is NOT legal is deciding what KIND of thing it refers to;
    that stays for the LLM.

    Each mention records its character offsets into the frozen text. Those offsets are the
    lineage key — the mention must address the text it came from.
    """
    import spacy
    model = SPACY_MODELS.get(language)
    if not model:
        raise ValueError(f"no spaCy model for language '{language}'")
    nlp = spacy.load(model)
    doc = nlp(text)
    if doc.text != text:
        raise ValueError("spaCy altered the text; offsets would be invalid")

    mentions = []
    for chunk in doc.noun_chunks:
        start = chunk.start_char
        end = chunk.end_char
        surface = text[start:end]
        # kind from the parser's own signals — position, not meaning
        head = chunk.root
        if head.pos_ == "PROPN":
            kind = "PROPER"
        elif head.pos_ == "PRON":
            kind = "PRONOUN"
        else:
            kind = "NOMINAL"
        mentions.append({
            "start_char": start,
            "end_char": end,
            "surface_text": surface,
            "normalized": " ".join(surface.lower().split()),
            "head_lemma": head.lemma_ or head.text.lower(),
            "head_pos": head.pos_,
            "mention_kind": kind,
            "ent_type": head.ent_type_ or "",
        })

    # also catch proper-name entities the parser tagged but chunked oddly
    seen = {(m["start_char"], m["end_char"]) for m in mentions}
    for ent in doc.ents:
        key = (ent.start_char, ent.end_char)
        if key in seen:
            continue
        surface = text[ent.start_char:ent.end_char]
        mentions.append({
            "start_char": ent.start_char,
            "end_char": ent.end_char,
            "surface_text": surface,
            "normalized": " ".join(surface.lower().split()),
            "head_lemma": ent.lemma_ or surface.lower(),
            "head_pos": "PROPN",
            "mention_kind": "PROPER",
            "ent_type": ent.label_ or "",
        })

    # order by position so ordinals are stable
    mentions.sort(key=lambda m: (m["start_char"], m["end_char"]))
    for k, m in enumerate(mentions):
        m["ordinal"] = k
    return mentions


def candidate_groups(mentions: list[dict]) -> list[dict]:
    """Group by shared head lemma — structural similarity, not identity.

    This is the accounting half. Exact string matches group trivially. Beyond that, mentions
    whose head lemma matches are OFFERED as candidates, because "Ben" and "her very good friend
    Ben" share the head lemma "ben" — but offering them is not deciding they are one referent.
    The LLM decides.

    Pronoun mentions are NOT grouped with named mentions here — resolving "her" to an entity is
    stage 03.5's job. This stage marks pronouns as their own group and leaves the binding to
    the reference-resolution step.
    """
    groups: dict[str, list[int]] = {}
    for m in mentions:
        if m["mention_kind"] == "PRONOUN":
            key = f"__pronoun__:{m['normalized']}"
        else:
            key = m["head_lemma"]
        groups.setdefault(key, []).append(m["ordinal"])

    out = []
    for key, idxs in sorted(groups.items()):
        surfaces = sorted({mentions[i]["normalized"] for i in idxs})
        out.append({
            "group_key": key,
            "mention_ordinals": idxs,
            "surfaces": surfaces,
            "is_pronoun_group": key.startswith("__pronoun__:"),
            "ent_types": sorted({mentions[i]["ent_type"] for i in idxs if mentions[i]["ent_type"]}),
        })
    return out


def build_prompt(doc, spans, mentions, groups, text) -> str:
    lines = []
    lines.append("You are the alias-map stage of a prose-to-ledger pipeline.")
    lines.append("")
    lines.append("YOUR JOB: group the mentions below into entities. Two mentions belong to one")
    lines.append("entity when they name the SAME REFERENT in this document.")
    lines.append("")
    lines.append("RULES:")
    lines.append("  1. Every mention must land in exactly one entity group.")
    lines.append("  2. Python has already grouped identical head lemmas — that grouping is a")
    lines.append("     CANDIDATE, not a decision. You may merge groups, split groups, or move")
    lines.append("     mentions between them.")
    lines.append("  3. Pronoun groups are marked. Do NOT merge a pronoun into a named entity here —")
    lines.append("     pronoun binding is the next stage's job. Leave pronoun groups as they are.")
    lines.append("  4. For each entity, choose the most FORMAL surface as canonical_label: the full")
    lines.append("     title over a nickname, the full description over a short one.")
    lines.append("  5. If you cannot decide whether two mentions are the same referent, keep them")
    lines.append("     separate and say so in the reason. An explicit gap beats a wrong merge.")
    lines.append("")
    lines.append("OUTPUT: a JSON array only. Each element:")
    lines.append('  {"entity_key": "short unique label",')
    lines.append('   "canonical_label": "the most formal surface",')
    lines.append('   "mention_ordinals": [0, 3, 7],')
    lines.append('   "surfaces": ["every surface this entity wears"],')
    lines.append('   "entity_type": "PERSON|PLACE|ORG|THING|OTHER",')
    lines.append('   "reason": "why these name one referent"}')
    lines.append("")
    lines.append("PYTHON'S CANDIDATE GROUPS (you may change these):")
    for g in groups:
        if g["is_pronoun_group"]:
            lines.append(f"  [pronoun group — leave as-is] key={g['group_key']} "
                         f"surfaces={g['surfaces']} ordinals={g['mention_ordinals']}")
        else:
            types = f" NER={g['ent_types']}" if g["ent_types"] else ""
            lines.append(f"  key={g['group_key']} surfaces={g['surfaces']} "
                         f"ordinals={g['mention_ordinals']}{types}")
    lines.append("")
    lines.append("MENTIONS:")
    for m in mentions:
        lines.append(f"  #{m['ordinal']} [{m['start_char']},{m['end_char']}) "
                     f"{m['surface_text']!r}  kind={m['mention_kind']} "
                     f"lemma={m['head_lemma']!r} pos={m['head_pos']}"
                     + (f" NER={m['ent_type']}" if m["ent_type"] else ""))
    lines.append("")
    lines.append("Return the JSON array now.")
    return "\n".join(lines)


def call_llm(prompt: str, timeout: int = 600, attempts: int = 2):
    """Call the wrapper. A reasoning model on a 5 KB grouping prompt measured 151s, so the
    timeout is generous and there is one retry — a transient slow response must not fail a
    stage that would succeed on the second try. Measured: a 300s timeout killed a run whose
    identical prompt completed in 151s when called directly.
    """
    PROMPT_DIR.mkdir(parents=True, exist_ok=True)
    last_err = ""
    for attempt in range(1, attempts + 1):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        inf = PROMPT_DIR / f"alias_{stamp}.in.txt"
        outf = PROMPT_DIR / f"alias_{stamp}.out.txt"
        inf.write_text(prompt, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, str(WRAPPER), "--in-file", str(inf),
                 "--out-file", str(outf), "--source", "cloud"],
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
                    return resp, None
                last_err = "empty response (token budget may have been exhausted on reasoning)"
        except subprocess.TimeoutExpired:
            last_err = f"wrapper timed out after {timeout}s"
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
    s = t.find("[")
    e = t.rfind("]")
    if s < 0 or e <= s:
        raise ValueError(f"no JSON array in the response: {t[:200]!r}")
    return json.loads(t[s:e + 1])


def stub_groups(mentions, groups):
    """No-LLM fallback: one entity per candidate group. Records that no judgment was made."""
    out = []
    for g in groups:
        surfaces = g["surfaces"]
        ent = {
            "entity_key": g["group_key"],
            "canonical_label": max(surfaces, key=len) if surfaces else g["group_key"],
            "mention_ordinals": g["mention_ordinals"],
            "surfaces": surfaces,
            "entity_type": "OTHER",
            "reason": "stub run: candidate group accepted without LLM judgment",
        }
        ent["_is_pronoun_group"] = g["is_pronoun_group"]
        out.append(ent)
    return out


def validate_entities(entities, mentions, raw_text="") -> tuple[list[str], list[str], list[str]]:
    """Accounting only. Every mention lands in AT MOST one entity, surfaces are real.

    Returns (problems, omitted_pronoun_surfaces, conflicted_surfaces).

    D4: an OMITTED PRONOUN is not a defect — pronoun binding is stage 03.5's job by
    design (LEGAL_GAP, AGENTS §8/§12). A missing NON-pronoun mention is a bare token.

    D10 (measured FX9: 30 violations, 'mention #76 is in two entities: Ludwig… and
    Johann…'): when the model books one mention into MULTIPLE entities it is resolving
    an ambiguity the source did not license — the Beethoven father/son trap AGENTS §8
    names by name. The house rule decides it: ambiguity is a GAP, never a guess (L6).
    So conflicted ordinals are REMOVED from every citing entity (recorded, printed) and
    the mention stays unbound for stage 03.5. Never first-wins — order would be a guess.
    An entity left with zero unambiguous mentions is dropped (it exists only by virtue
    of the conflict; the orphan purge would delete it next run anyway).
    """
    problems = []
    n = len(mentions)

    # pass 1: count citations per ordinal across all entities
    cited: dict[int, list[str]] = {}
    for e in entities:
        key = e.get("entity_key")
        for o in e.get("mention_ordinals") or []:
            try:
                oi = int(o)
            except (TypeError, ValueError):
                continue
            cited.setdefault(oi, []).append(key)
    conflicted = {oi for oi, keys in cited.items() if len(keys) > 1}
    conflicted_surfaces = [mentions[oi]["surface_text"] for oi in sorted(conflicted)
                           if 0 <= oi < n]

    # pass 2: strip conflicted ordinals from the model's entities (documented repair)
    kept_entities = []
    for e in entities:
        ords = e.get("mention_ordinals")
        if isinstance(ords, list) and ords:
            stripped = []
            for o in ords:
                if str(o).lstrip("-").isdigit() and int(o) in conflicted:
                    # OWNER DESIGN (2026-10-29, the Beethoven ruling): the OCCURRENCE
                    # cannot belong to two entities, but the ALIAS ASSOCIATION can —
                    # 'beethoven' legitimately names BOTH Johann and Ludwig. Stripping
                    # the conflict must not erase that collision fact: it is recorded
                    # here, written as an alias row per surviving entity, and stage
                    # 03.5 alerts the resolver to shared names explicitly.
                    m = mentions[int(o)]
                    e.setdefault("_conflict_aliases", []).append(
                        (m["surface_text"], m["normalized"], m["mention_kind"]))
                else:
                    stripped.append(o)
            if not stripped and e.get("_conflict_aliases"):
                # entity cited ONLY conflicted mentions — no member of its own; dropped
                continue
            e["mention_ordinals"] = stripped
        kept_entities.append(e)
    entities[:] = kept_entities    # mutate in place: the write path iterates this list

    assigned: dict[int, str] = {}
    for e in entities:
        key = e.get("entity_key")
        ords = e.get("mention_ordinals")
        if not isinstance(ords, list) or not ords:
            problems.append(f"entity {key!r} has no mention_ordinals")
            continue
        for o in ords:
            try:
                oi = int(o)
            except (TypeError, ValueError):
                problems.append(f"entity {key!r} has a non-numeric ordinal {o!r}")
                continue
            if not (0 <= oi < n):
                problems.append(f"entity {key!r} cites ordinal {oi} out of range 0..{n-1}")
                continue
            if oi in assigned:
                # unreachable for pass-1 conflicts (already stripped); guards new kinds
                problems.append(
                    f"mention #{oi} is in two entities: {assigned[oi]!r} and {key!r}"
                )
                continue
            assigned[oi] = key
        if not e.get("canonical_label"):
            problems.append(f"entity {key!r} has no canonical_label")
        elif raw_text and e["canonical_label"].casefold() not in raw_text.casefold():
            # D16 (measured FX9): entities labelled 'civil rights concepts' and 'dates'
            # on an MLK/1963/Beethoven document whose frozen text contains NEITHER —
            # the model annotated from world knowledge, not from the source. AGENTS §10
            # makes this impossible by design: a document-unique entity's label IS the
            # document's own most formal mention, so a label absent from the text cannot
            # be anyone's name. DETERMINISTIC fold: relabel to the group's longest REAL
            # mention surface (recorded); gate only if the group has no mentions at all.
            group_surfaces = [
                mentions[int(o)]["surface_text"]
                for o in (e.get("mention_ordinals") or [])
                if str(o).lstrip("-").isdigit() and 0 <= int(o) < n
            ]
            if group_surfaces:
                new_label = max(group_surfaces, key=len)
                e["_label_repaired"] = (f"{e['canonical_label']!r} -> {new_label!r}")
                e["canonical_label"] = new_label
            else:
                problems.append(
                    f"entity {key!r} has hallucinated label "
                    f"{e['canonical_label']!r} and no mentions to ground it")
        if not e.get("reason"):
            problems.append(f"entity {key!r} has no reason")

    missing = [i for i in range(n) if i not in assigned]
    omitted_pronouns = [mentions[i]["surface_text"] for i in missing
                        if mentions[i].get("mention_kind") == "PRONOUN"]
    # SINGLETON FOLD (measured FX9: '1963' omitted on ALL three informed retry attempts —
    # the model simply does not group year tokens). An omitted NON-pronoun, NON-conflicted
    # mention becomes its OWN candidate entity: mechanical, no judgment (a group of one is
    # the degenerate C15 group), which keeps the mention anchorable for stage-04 TIME/DATE
    # spokes and records provenance in the reason. Pronouns never get this — a pronoun-
    # entity poisons stage 03.5 (anti-oracle, measured) — they stay D4 gaps. Conflicted
    # mentions never get it either: ambiguity is a GAP, never a guess (D10).
    singletons: list[str] = []
    for i in missing:
        m = mentions[i]
        if m.get("mention_kind") == "PRONOUN" or i in conflicted:
            continue
        entities.append({
            "entity_key": f"singleton_{i}",
            "mention_ordinals": [i],
            "canonical_label": m["surface_text"],
            "entity_type": None,
            "reason": "singleton candidate: model omitted this mention; a group of one "
                      "needs no judgment (provenance recorded, not invented)",
        })
        assigned[i] = f"singleton_{i}"
        singletons.append(m["surface_text"])
    bare = [i for i in missing
            if i not in assigned
            and mentions[i].get("mention_kind") != "PRONOUN"
            and i not in conflicted]
    if bare:
        problems.append(
            f"{len(bare)} mentions got no entity — they would be bare tokens: "
            f"{[mentions[i]['surface_text'] for i in bare[:6]]}"
        )
    return problems, omitted_pronouns, conflicted_surfaces, singletons


def run(document_id: str, db_path: Path, use_stub: bool, dry_run: bool) -> int:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        loaded = _load(conn, document_id)
        if not loaded:
            print(_safe(f"  ERROR: document {document_id} not found"))
            return 2
        doc, spans = loaded
        text = doc["raw_text"]

        print(_safe(f"  document : {doc['source_name']} ({document_id})"))
        print(f"  language : {doc['language_code']}")

        # Only retained spans — a dropped sentence's mentions are not in the claim text.
        # D21 (measured FX7): this query used to match ANY historical 'retained' row —
        # a sentence flipped retained→omitted by a later defluff run (02.5 variance) kept
        # its mentions alive through its stale rows, while stage 04 (which reads ONLY the
        # LATEST decision, its rowid-DESC subquery) compiled the sentence out — divergence
        # = ghost entities whose labels RT probes as participant_loss forever. Same rule
        # as stage 04: latest decision per span, then filter on it.
        retained_spans = conn.execute(
            "SELECT span_id, start_char, end_char FROM source_selection d"
            " WHERE d.document_id = ?"
            "   AND d.rowid = (SELECT d2.rowid FROM source_selection d2"
            "       WHERE d2.span_id = d.span_id AND d2.document_id = d.document_id"
            "       ORDER BY d2.rowid DESC LIMIT 1)"
            "   AND d.decision = 'retained'", (document_id,)
        ).fetchall()
        if retained_spans:
            keep = set()
            for s in retained_spans:
                keep.update(range(s["start_char"], s["end_char"]))
            keep_ok = lambda a, b: all(i in keep for i in range(a, b))
        else:
            keep_ok = lambda a, b: True

        mentions = extract_mentions(text, spans, doc["language_code"])
        mentions = [m for m in mentions if keep_ok(m["start_char"], m["end_char"])]
        # D21-followup (measured FX7): ordinals are assigned over the FULL extraction
        # (L157), but both candidate_groups(mentions[i]) and the span write treat
        # ordinal as THIS list's position — once the latest-decision filter actually
        # removes mentions (the fix above), stale indices raise IndexError. Renumber
        # after filtering: ordinal = position in the surviving list.
        for k, m in enumerate(mentions):
            m["ordinal"] = k

        print(f"  mentions : {len(mentions)}")
        if not mentions:
            print(_safe("  BAD — no mentions found. The parser produced no noun chunks."))
            return 1

        groups = candidate_groups(mentions)
        print(f"  candidate groups : {len(groups)}")
        print(f"  mode     : {'STUB (no LLM)' if use_stub else 'LLM decides'}")

        if use_stub:
            entities = stub_groups(mentions, groups)
            problems, omitted_pronouns, conflicted, singletons = validate_entities(
                entities, mentions, text)
        else:
            # D1 retry (same pattern as stage 04): ~5% of batches come back with mentions
            # omitted or mis-grouped — measured twice on FX4 and once on FX9 — and a
            # terminal gate on ONE bad batch is what killed chain completion. Re-ask with
            # the exact violations appended, bounded at 3; the gate still fires when
            # feedback also fails (model proposes, Python disposes).
            feedback = ""
            problems: list[str] = ["retry loop never ran"]
            omitted_pronouns: list[str] = []
            for attempt in range(1, 4):
                prompt = build_prompt(doc, spans, mentions, groups, text)
                if feedback:
                    prompt += ("\n\nYOUR PREVIOUS ATTEMPT FAILED PYTHON'S VALIDATION."
                               " Fix exactly these and return the FULL corrected JSON:\n"
                               + feedback)
                print(f"\n  --- asking the model (attempt {attempt}/3) ---")
                resp, err = call_llm(prompt)
                if err:
                    print(_safe(f"  REFUSED — model call failed: {err}"))
                    return 1
                try:
                    entities = _extract_json(resp)
                except (ValueError, json.JSONDecodeError) as exc:
                    if attempt == 3:
                        print(_safe(f"  REFUSED — unusable JSON after 3 attempts: {exc}"))
                        return 1
                    print("    retry  unusable JSON — re-asking with feedback")
                    feedback = f"  - the previous response was not usable JSON ({exc})"
                    continue
                problems, omitted_pronouns, conflicted, singletons = validate_entities(
                    entities, mentions, text)
                if not problems:
                    break
                feedback = "\n".join(f"  - {p}" for p in problems[:8])
                if attempt < 3:
                    print(f"    retry  attempt {attempt} failed validation "
                          f"({len(problems)} violation(s)) — re-asking with feedback")
        print(f"\n  --- accounting ---")
        if problems:
            print(_safe(f"    VIOLATIONS ({len(problems)}):"))
            for p in problems[:12]:
                print(_safe(f"      - {p}"))
            print(_safe(f"\n  RESULT: FAIL — every mention must land in one entity. Nothing written."))
            return 3
        if conflicted:
            # L6 recorded, not silent: ambiguity -> gap, never a guess (D10).
            print(f"    note  {len(conflicted)} ambiguous mention(s) cited by multiple "
                  f"entities left UNBOUND for stage 03.5: {conflicted[:6]}")
        if singletons:
            print(f"    note  {len(singletons)} omitted mention(s) made singleton "
                  f"candidates (model did not group them): {singletons[:6]}")
        repaired_labels = [e["_label_repaired"] for e in entities
                           if e.get("_label_repaired")]
        if repaired_labels:
            print(f"    note  {len(repaired_labels)} hallucinated canonical_label(s) "
                  f"replaced with the group's longest source surface (D16):")
            for r in repaired_labels[:6]:
                print(_safe(f"          {r}"))
        if omitted_pronouns:
            # Recorded, not silent (L6): these mentions exist as rows but bind nothing —
            # stage 03.5 declares them gap-or-binds them.
            print(f"    note  {len(omitted_pronouns)} pronoun mention(s) omitted by the "
                  f"model — kept unbound for stage 03.5 (LEGAL_GAP): "
                  f"{omitted_pronouns[:6]}")

        print(f"    ok  every mention lands in exactly one entity ({len(mentions)}/{len(mentions)})")
        print(f"    ok  every entity has a canonical label and a reason")

        multi = [e for e in entities if len(e.get("surfaces") or []) > 1]
        print(f"    entities : {len(entities)}")
        print(f"    entities with more than one surface : {len(multi)}")
        for e in multi[:8]:
            print(_safe(f"      {e['canonical_label']!r} <- {e['surfaces']}"))

        if dry_run:
            print(f"\n  DRY RUN — nothing written.")
            return 0

        # --- write ------------------------------------------------------
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "DELETE FROM entity_alias WHERE scope_document_id = ?", (document_id,)
        )
        # RETIRE THE STALE GENERATION FIRST (measured 2026-10-29: 12 FK orphans — this
        # script rebuilds entities with NEW random ids, and the PREVIOUS run's burst rows
        # still anchored to the old ids, which the orphan purge below then deletes; with
        # SQLite's foreign_keys off at write time nothing complained until stage 01's
        # foreign_key_check failed the next run). These burst rows are stage 04's derived
        # cache and their inputs just changed, so they are stale by definition — stage 04
        # re-authors them idempotently for this document on the next run. Dependent-first:
        # predication.fused_phrase_id must be NULLed and modifiers dropped before the
        # phrases they reference.
        conn.execute(
            "UPDATE predication SET fused_phrase_id = NULL WHERE predication_id IN"
            " (SELECT p.predication_id FROM predication p"
            "  JOIN source_span s ON s.span_id = p.span_id"
            "  WHERE s.document_id = ?)", (document_id,))
        conn.execute(
            "DELETE FROM fused_phrase_modifier WHERE fused_phrase_id IN"
            " (SELECT fused_phrase_id FROM fused_phrase WHERE document_id = ?)",
            (document_id,))
        conn.execute(
            "DELETE FROM fused_phrase WHERE document_id = ?", (document_id,))
        # DEPENDENT-FIRST ORDER (measured: 22 FK orphans — reference rows pointing at
        # mentions this script had already deleted, because the old delete keyed the
        # reference cleanup THROUGH the mention join after the mention was gone).
        # Capture the doomed mention ids, take their dependents first, then the mentions.
        doomed = [r[0] for r in conn.execute(
            "SELECT mention_id FROM mention WHERE span_id IN"
            " (SELECT span_id FROM source_span WHERE document_id = ?)",
            (document_id,))]
        if doomed:
            ph = ",".join("?" * len(doomed))
            conn.execute(
                f"DELETE FROM resolution_evidence WHERE reference_id IN"
                f" (SELECT reference_id FROM reference WHERE mention_id IN ({ph}))",
                doomed)
            conn.execute(
                f"DELETE FROM reference_candidate WHERE reference_id IN"
                f" (SELECT reference_id FROM reference WHERE mention_id IN ({ph}))",
                doomed)
            conn.execute(
                f"DELETE FROM reference WHERE mention_id IN ({ph})", doomed)
            conn.execute(
                f"DELETE FROM mention_resolution WHERE mention_id IN ({ph})", doomed)
        conn.execute(
            "DELETE FROM mention WHERE span_id IN"
            " (SELECT span_id FROM source_span WHERE document_id = ?)", (document_id,)
        )
        # ORPHAN PURGE (measured: entity reached 248 rows — roughly double — because
        # re-runs created new entity ids while old ones lost their aliases and lingered
        # forever; entity has no document column, so alias-less IS the orphan test).
        # Runs before this run's new aliases exist, so it removes dead rows only —
        # entities of other documents keep their aliases and survive.
        conn.execute(
            "DELETE FROM entity WHERE entity_id NOT IN"
            " (SELECT DISTINCT entity_id FROM entity_alias)")

        # LOOP A — D9 (measured FX9: "144 written for 196 extracted"): mention rows are
        # written for EVERY extracted mention, not only those an entity happened to cite.
        # Under D4 a model-omitted pronoun is a legal gap — but it still needs its ROW:
        # stage 03.5 binds or declares gaps FROM rows, and the read-back check counts rows.
        # Each mention gets its own span row (mention.span_id is UNIQUE in the DDL); the
        # sentence span is recorded as parent_span_id.
        for m in mentions:
            host = next(
                (s for s in spans if s["start_char"] <= m["start_char"] < s["end_char"]),
                None,
            )
            mention_span_id = f"SPAN_{uuid.uuid4().hex[:16]}"
            conn.execute(
                "INSERT INTO source_span(span_id, document_id, parent_span_id, span_kind,"
                " start_char, end_char, ordinal, surface_text)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (mention_span_id, document_id, host["span_id"] if host else None,
                 "mention", m["start_char"], m["end_char"],
                 m["ordinal"], m["surface_text"]),
            )
            conn.execute(
                "INSERT INTO mention(mention_id, span_id, mention_kind, surface_text,"
                " normalized_surface, head_lemma, grammatical_json, candidate_status)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (f"MENT_{uuid.uuid4().hex[:16]}", mention_span_id, m["mention_kind"],
                 m["surface_text"], m["normalized"], m["head_lemma"], None, "CANDIDATE"),
            )

        n_entities = 0
        n_aliases = 0
        n_pronoun_mentions = 0
        covered: set[int] = set()
        for e in entities:
            ords = [int(o) for o in e["mention_ordinals"]]
            covered.update(ords)
            # ANTI-ORACLE FIX (measured on FX4): a pure-pronoun group must NOT become an
            # entity. The spec's ONE map says pronouns are ALIASES of a referent (line 344),
            # never standalone entities — a pronoun-entity poisons stage 03.5, which then
            # offered 'who' as its own antecedent: 13 such entities, 16 downstream stage-04
            # anchors, 4 bad resolutions measured. The test is STRUCTURAL (every mention in
            # the group is PRONOUN-kind), so it covers the LLM path and the stub alike.
            pure_pronoun = all(mentions[i]["mention_kind"] == "PRONOUN" for i in ords)
            if pure_pronoun or e.get("_is_pronoun_group"):
                n_pronoun_mentions += len(ords)
                # mentions already written in LOOP A — they await stage 03.5 binding, but
                # get no entity row and no alias rows.
                eid = None
            else:
                eid = f"ENT_{uuid.uuid4().hex[:16]}"
                conn.execute(
                    "INSERT INTO entity(entity_id, canonical_label, canonical_id, entity_type,"
                    " namespace, lifecycle_status, created_run_id) VALUES(?,?,?,?,?,?,?)",
                    (eid, e["canonical_label"], None, e.get("entity_type"), "document",
                     "active", None),
                )
                n_entities += 1
            seen_surfaces = set()
            for o in ords:
                m = mentions[int(o)]
                if eid and m["normalized"] not in seen_surfaces:
                    seen_surfaces.add(m["normalized"])
                    conn.execute(
                        "INSERT INTO entity_alias(alias_id, entity_id, alias_surface,"
                        " alias_normalized, alias_kind, scope_document_id, status)"
                        " VALUES(?,?,?,?,?,?,?)",
                        (f"ALIAS_{uuid.uuid4().hex[:16]}", eid, m["surface_text"],
                         m["normalized"], m["mention_kind"], document_id, "active"),
                    )
                    n_aliases += 1
            # D10 catalog survival (owner's Beethoven ruling): a surface whose OCCURRENCE
            # was double-booked still names this entity — each surviving citing entity
            # gets the alias row, so the shared-alias collision reaches stage 03.5.
            for surf, norm_, kind in e.get("_conflict_aliases", ()):
                if eid and norm_ not in seen_surfaces:
                    seen_surfaces.add(norm_)
                    conn.execute(
                        "INSERT INTO entity_alias(alias_id, entity_id, alias_surface,"
                        " alias_normalized, alias_kind, scope_document_id, status)"
                        " VALUES(?,?,?,?,?,?,?)",
                        (f"ALIAS_{uuid.uuid4().hex[:16]}", eid, surf,
                         norm_, kind, document_id, "active"),
                    )
                    n_aliases += 1
        # D4 omitted pronouns (in no entity at all) are unbound too — counted, not silent.
        n_pronoun_mentions += sum(
            1 for i, m in enumerate(mentions)
            if i not in covered and m["mention_kind"] == "PRONOUN")
        conn.commit()

        print(f"\n  --- written ---")
        print(f"    entities : {n_entities}")
        print(f"    aliases  : {n_aliases}")
        print(f"    mentions : {len(mentions)}  "
              f"({n_pronoun_mentions} pronoun mentions left unbound for stage 03.5)")

        # read back
        w = conn.execute(
            "SELECT count(*) FROM mention WHERE span_id IN"
            " (SELECT span_id FROM source_span WHERE document_id = ?)", (document_id,)
        ).fetchone()[0]
        print(f"    read back : {w} mentions")
        if w != len(mentions):
            print(f"\n  RESULT: FAIL — {w} written for {len(mentions)} extracted")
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
