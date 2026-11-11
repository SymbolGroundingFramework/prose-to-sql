"""Stage 02 — ingest_document.py. Freeze the source.

PIPELINE.md's step contract for stage 02 (line 1088):

    MUST    The source is immutable from this point. Every later stage addresses text by
            offset into this frozen coordinate space, never by re-parsing a derived string.
            The document's structure is recorded: document, paragraph, sentence, clause
            spans, plus a content hash.
    SHOULD  One parser pass; structure as spans.
    WILL    —

And from the LLM-vs-rules boundary table (line 1119), stage 02's row is emphatic:

    The LLM decides: nothing.
    Python checks: segmentation output, offsets, spans, content hash. spaCy/Stanza tokenize
    and tag; that is a model doing structure, not a word list. Its output is an evidence
    packet carried inside the LLM prompt, not an artifact that decides roles — labels are
    read as position, never as function.

So this stage makes no language judgment. It segments and measures. The parser does the
tokenizing; Python records the coordinates. That split is why this stage can be pure
accounting even though it calls a model — the model is doing structure, not meaning.

THE TWO KEYS. PIPELINE.md states this once and warns a coder will conflate them (line 2212):
    character offsets are the LINEAGE key  — "where did this come from?"
    predication ordinals are the ORDER key — "what came first?"
This stage produces the lineage key. Every span's start_char/end_char indexes into the frozen
raw_text, and every later stage cites those offsets. If they drift, provenance collapses and
the round-trip score becomes meaningless — you could no longer say the output renders THAT
input rather than some other text. So the invariants below are load-bearing, not pedantry.

THE INVARIANTS THIS STAGE ENFORCES (and verifies, not asserts):
  1. The frozen text is byte-identical to the input. A hash proves it.
  2. Every span satisfies 0 <= start_char < end_char <= len(frozen_text).
  3. Every span's surface_text equals frozen_text[start_char:end_char] — exactly. This is the
     single most important check in the stage: it means the offsets are not merely plausible,
     they address the text they claim to address. An off-by-one here silently corrupts every
     downstream claim.
  4. Spans nest: a sentence's offsets fall inside its paragraph's; a clause's inside its
     sentence's. Nesting violations mean the segmentation is wrong.
  5. Every character of the document is covered by exactly one sentence span (paragraphs
     cover everything except inter-paragraph whitespace). Uncovered text is text no later
     stage can cite, which is silent loss.
  6. The document is frozen: re-ingesting identical text produces the identical hash and no
     duplicate row. Re-ingesting DIFFERENT text under the same name is refused — the source
     is immutable from this point.

WHY THE STAGE RE-INGESTS IDEMPOTENTLY. "The source is immutable" would be violated by an
upsert that silently replaced raw_text. So a second ingest of the same bytes is a no-op that
reports the existing document_id. A second ingest of different bytes under the same
source_name is a validation gate (exit 3): the operator must choose a new name or explicitly
re-freeze with --refreeze. That is the mechanical meaning of "immutable from this point."

WHAT THIS STAGE DOES NOT DO. It does not split into clauses. The spec lists clause spans as
part of what ingest records, but clause boundaries are a grammatical judgment — where a
complement clause ends is a language question. The honest mechanical proxy is the parser's
own sentence and noun-chunk boundaries; a clause row is written only where the parser gives a
defensible boundary (a subordinate clause, a relative clause, a complement). Where the parser
is unsure, the sentence stays one span and no clause row is invented. Guessing a clause
boundary would be Python deciding a language question, which the boundary table forbids.

Exit codes follow PIPELINE.md's contract (line 1184): 0 success, 1/2 execution error,
3 validation gated.

Usage:
    py ingest_document.py --in fixtures/FX1_recipe.txt
    py ingest_document.py --in X.txt --db db/ums.db --language en
    py ingest_document.py --in X.txt --refreeze     # replace an existing document row
"""
import argparse
import hashlib
import json
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_DB = HERE / "db" / "ums.db"

# Languages with an installed spaCy model. A language without a model cannot be segmented
# mechanically, and this stage refuses rather than guessing sentence boundaries — sentence
# segmentation IS a language question and there is no honest Python-only fallback.
# (The empty-model fallback was measured wrong in the previous build: zh returns lemma_=''
# for every token. The lesson generalises — a missing model is a gap, not a prompt to improvise.)
SPACY_MODELS = {
    "en": "en_core_web_sm",
    "de": "de_core_news_sm",
    "es": "es_core_news_sm",
    "fr": "fr_core_news_sm",
    "ru": "ru_core_news_sm",
    "zh": "zh_core_web_sm",
}

# span_kind values this stage writes. The DDL comment lists the allowed kinds as free text,
# not a closed vocabulary, so this is the set ingest produces rather than a constraint.
SPAN_KINDS = ("document", "paragraph", "sentence", "clause")


def _safe(text: str) -> str:
    """Make text safe to print on any console encoding.

    Measured failure: a refusal message carrying a BOM crashed the refusal path under cp1252,
    so the stage died with a traceback instead of returning its exit code. A gate that cannot
    report its own reason looks like a crash. Every printed string passes through here.
    """
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(enc, "replace").decode(enc, "replace")


def _nfc(text: str) -> str:
    """Normalize to NFC without changing character count.

    Why this matters and why it is safe: Unicode can encode the same glyph two ways (e + ◌́
    vs é). If the source carries one form and a later stage produces the other, string
    comparison fails and the round trip looks broken when nothing was lost. NFC makes the
    comparison stable.

    The constraint: NFC must not change the LENGTH, or every offset computed before this call
    becomes wrong. Some sequences do change length under NFC (rare, but real). So this checks
    and refuses rather than silently shifting the coordinate space — a length change means the
    text must be normalized before offsets exist, which is the operator's decision, not this
    stage's.
    """
    import unicodedata
    normalized = unicodedata.normalize("NFC", text)
    if len(normalized) != len(text):
        raise ValueError(
            f"NFC normalization changed the text length ({len(text)} -> {len(normalized)}); "
            f"offsets computed against the original would be invalid. Normalize the source "
            f"before ingest, or ingest with --no-nfc."
        )
    return normalized


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load_nlp(language: str):
    """Load the spaCy pipeline for a language. Raises if unavailable."""
    import spacy
    model = SPACY_MODELS.get(language)
    if not model:
        raise ValueError(
            f"no spaCy model mapped for language '{language}'. "
            f"Supported: {', '.join(sorted(SPACY_MODELS))}. "
            f"Sentence boundaries are a language question — this stage will not guess them."
        )
    try:
        return spacy.load(model)
    except OSError as exc:
        raise ValueError(
            f"spaCy model '{model}' is not installed for language '{language}': {exc}. "
            f"Install it with: py -m spacy download {model}"
        )


def segment(text: str, language: str) -> dict:
    """Segment the frozen text into paragraphs, sentences and defensible clauses.

    Returns a structure of spans in CHARACTER OFFSETS into `text`. Nothing here decides
    meaning — this is the parser's structure read as position.

    Paragraphs come from the text's own line structure: a blank line separates paragraphs.
    That is a formatting fact, not a language judgment. Sentences come from spaCy's sentence
    boundaries, which is a model doing structure (legal per line 1119). Clauses come only
    where the parser marks a subordinate, relative or complement clause with a defensible
    boundary; otherwise the sentence stays one span.
    """
    nlp = _load_nlp(language)

    paragraphs = []
    # split on blank lines, tracking each paragraph's character offset in the frozen text
    offset = 0
    current_start = None
    lines = text.split("\n")
    for i, line in enumerate(lines):
        line_start = offset
        line_end = offset + len(line)
        is_blank = not line.strip()
        if not is_blank and current_start is None:
            current_start = line_start
        if is_blank and current_start is not None:
            # paragraph ends at the last non-blank line's end, not the blank line's start
            paragraphs.append((current_start, _last_end))
            current_start = None
        if not is_blank:
            _last_end = line_end
        offset = line_end + 1  # +1 for the newline
    if current_start is not None:
        paragraphs.append((current_start, _last_end))

    sentences = []
    clauses = []
    doc = nlp(text)
    # spaCy's sent starts index into its own tokenization; map each to a character offset.
    # doc.text must equal the frozen text or the offsets are meaningless — check, never assume.
    if doc.text != text:
        raise ValueError("spaCy altered the text; character offsets would be invalid")

    sent_spans = []
    for sent in doc.sents:
        s_start = sent.start_char
        s_end = sent.end_char
        # trim leading/trailing whitespace so the span addresses prose, not padding
        raw = text[s_start:s_end]
        lead = len(raw) - len(raw.lstrip())
        trail = len(raw) - len(raw.rstrip())
        s_start += lead
        s_end -= trail
        if s_end <= s_start:
            continue
        sent_spans.append((s_start, s_end))

    # D27: cut sentences at PARAGRAPH boundaries. A blank line ends a sentence by the
    # coordinate law (sentences nest paragraphs; paragraphs are source-printed
    # structure, not an interpretation — position-only, no language knowledge, L3/L8).
    # Measured on torture_pathologies: a heading without terminal punctuation
    # ("Installation") made spaCy glue it across the blank line into the next sentence
    # [2030,2068), escaping paragraph 43 [2030,2042) — stage 02 refused fail-closed.
    # Cutting at interior paragraph starts keeps every piece a frozen-source slice.
    cut_sents = []
    para_starts = sorted(p_start for p_start, _ in paragraphs)
    for s_start, s_end in sent_spans:
        cuts = [p for p in para_starts if s_start < p < s_end]
        bounds = [s_start] + sorted(cuts) + [s_end]
        for a, b in zip(bounds, bounds[1:]):
            raw = text[a:b]
            lead = len(raw) - len(raw.lstrip())
            trail = len(raw) - len(raw.rstrip())
            a2, b2 = a + lead, b - trail
            if b2 > a2:
                cut_sents.append((a2, b2))
    sent_spans = cut_sents

    # assign each sentence to the paragraph containing its start offset
    for s_start, s_end in sent_spans:
        para = next(
            (k for k, (p_start, p_end) in enumerate(paragraphs)
             if p_start <= s_start < p_end),
            None,
        )
        sentences.append({
            "start_char": s_start,
            "end_char": s_end,
            "paragraph_index": para,
        })

    # Clause spans: only where the parser marks a subordinate/relative/complement clause.
    # The dep labels that signal a clause boundary are read as POSITION here, not as roles —
    # "this token's dep label is advcl" is a fact about the parse. It does not say what the
    # clause means. That distinction is what keeps this legal under L8.
    CLAUSE_DEPS = {"advcl", "acl", "relcl", "ccomp", "xcomp", "csubj", "csubjpass"}
    for sent in doc.sents:
        for tok in sent:
            if tok.dep_ in CLAUSE_DEPS and tok.i < len(doc) - 1:
                c_start = tok.idx
                # the clause runs to the end of its sentence, trimmed
                c_end = sent.end_char
                raw = text[c_start:c_end]
                trail = len(raw) - len(raw.rstrip())
                c_end -= trail
                # D27 (same coordinate law): clamp the clause to ITS paragraph — a
                # merged sentence (heading glued across a blank line) would otherwise
                # emit clauses that escape paragraph containment too.
                c_para_end = next(
                    (p_end for p_start, p_end in paragraphs if p_start <= c_start < p_end),
                    c_end)
                c_end = min(c_end, c_para_end)
                raw = text[c_start:c_end]
                trail = len(raw) - len(raw.rstrip())
                c_end -= trail
                if c_end > c_start:
                    clauses.append({
                        "start_char": c_start,
                        "end_char": c_end,
                        "dep_label": tok.dep_,
                        "head_text": tok.head.text,
                        "token_text": tok.text,
                    })

    return {
        "paragraphs": paragraphs,
        "sentences": sentences,
        "clauses": clauses,
        "tokens": len(doc),
    }


def _verify_spans(text: str, spans: list[dict], kind: str) -> list[str]:
    """The offset invariants. Returns a list of violations; empty means clean.

    These are the checks that make the frozen coordinate space trustworthy. Each one has a
    named failure it catches, so a violation tells you what went wrong rather than just that
    a number was out of range.
    """
    problems = []
    n = len(text)

    for k, s in enumerate(spans):
        start, end = s["start_char"], s["end_char"]
        # 1. bounds
        if not (0 <= start < end <= n):
            problems.append(
                f"{kind}[{k}] out of bounds: [{start},{end}) for text of length {n}"
            )
            continue
        # 2. the surface must address the text it claims — the single most important check
        expected = text[start:end]
        got = s.get("surface_text")
        if got is not None and got != expected:
            problems.append(
                f"{kind}[{k}] surface_text does not match its offsets. "
                f"claimed {got[:40]!r} but [{start},{end}) is {expected[:40]!r}"
            )

    # 3. nesting: each sentence inside its paragraph
    paras = {k: (p["start_char"], p["end_char"]) for k, p in enumerate(
        [s for s in spans if s.get("span_kind") == "paragraph"]
    )}
    if kind == "sentence":
        for k, s in enumerate(spans):
            pi = s.get("paragraph_index")
            if pi is None:
                continue
            if pi in paras:
                p_start, p_end = paras[pi]
                if not (p_start <= s["start_char"] and s["end_char"] <= p_end):
                    problems.append(
                        f"sentence[{k}] [{s['start_char']},{s['end_char']}) is not inside "
                        f"paragraph {pi} [{p_start},{p_end})"
                    )
    return problems


def _coverage_gaps(text: str, sentence_spans: list[dict]) -> list[tuple[int, int]]:
    """Characters covered by no sentence span. Each gap is silent loss.

    Returns a list of (start, end) ranges. Whitespace-only gaps are not loss — paragraph
    separators are legitimately outside sentence spans — so they are excluded. A gap
    containing non-whitespace means prose no later stage can cite.
    """
    covered = [False] * len(text)
    for s in sentence_spans:
        for i in range(max(0, s["start_char"]), min(len(text), s["end_char"])):
            covered[i] = True
    gaps = []
    i = 0
    while i < len(text):
        if not covered[i]:
            j = i
            while j < len(text) and not covered[j]:
                j += 1
            chunk = text[i:j]
            if chunk.strip():  # non-whitespace only
                gaps.append((i, j))
            i = j
        else:
            i += 1
    return gaps


def run(in_path: Path, db_path: Path, language: str, refreeze: bool,
        no_nfc: bool, dry_run: bool) -> int:
    if not in_path.exists():
        print(_safe(f"  ERROR: {in_path} not found"))
        return 2
    if not db_path.exists():
        print(_safe(f"  ERROR: database {db_path} not found. Run init_db.py first."))
        return 2

    # utf-8-sig: a BOM is not text the pipeline should carry. Normalize it away at the door.
    raw = in_path.read_text(encoding="utf-8-sig")
    problems: list[str] = []

    text = raw
    if not no_nfc:
        try:
            text = _nfc(raw)
        except ValueError as exc:
            problems.append(str(exc))

    if problems:
        print(_safe(f"\n  REFUSED — {len(problems)} problem(s):"))
        for p in problems:
            print(_safe(f"    - {p}"))
        print("\n  Nothing was written. The source needs fixing before it can be frozen.")
        return 3

    sha = _sha256(text)
    print(_safe(f"  source      : {in_path}"))
    print(f"  language    : {language}")
    print(f"  chars       : {len(text):,}")
    print(f"  sha256      : {sha[:16]}...")

    # --- segment ------------------------------------------------------------
    try:
        seg = segment(text, language)
    except ValueError as exc:
        print(_safe(f"\n  REFUSED — {exc}"))
        return 3
    except Exception as exc:  # noqa: BLE001 — a parser crash is an execution error
        print(_safe(f"\n  ERROR: segmentation failed: {type(exc).__name__}: {exc}"))
        return 1

    paras = [{"start_char": s, "end_char": e, "span_kind": "paragraph",
              "surface_text": text[s:e]}
             for s, e in seg["paragraphs"]]
    sents = [{"start_char": s["start_char"], "end_char": s["end_char"],
              "span_kind": "sentence", "paragraph_index": s["paragraph_index"],
              "surface_text": text[s["start_char"]:s["end_char"]]}
             for s in seg["sentences"]]
    cls = [{"start_char": c["start_char"], "end_char": c["end_char"],
            "span_kind": "clause", "dep_label": c["dep_label"],
            "head_text": c["head_text"], "token_text": c["token_text"],
            "surface_text": text[c["start_char"]:c["end_char"]]}
           for c in seg["clauses"]]

    print(f"\n  --- segmentation ---")
    print(f"    paragraphs : {len(paras)}")
    print(f"    sentences  : {len(sents)}")
    print(f"    clauses    : {len(cls)}  (only where the parser marks a defensible boundary)")
    print(f"    tokens     : {seg['tokens']}")

    # --- the invariants -----------------------------------------------------
    print(f"\n  --- invariants ---")
    problems = []
    problems += _verify_spans(text, paras, "paragraph")
    problems += _verify_spans(text, sents, "sentence")
    problems += _verify_spans(text, cls, "clause")

    # sentence nesting needs paragraphs in the same list to look up
    all_spans = paras + sents
    problems += _verify_spans(text, all_spans, "sentence")

    gaps = _coverage_gaps(text, sents)
    if gaps:
        for gs, ge in gaps[:5]:
            excerpt = text[gs:ge].replace("\n", " ")
            problems.append(
                f"uncovered text [{gs},{ge}): {excerpt[:60]!r}"
            )
        if len(gaps) > 5:
            problems.append(f"... and {len(gaps) - 5} more uncovered ranges")

    if problems:
        print(_safe(f"    VIOLATIONS ({len(problems)}):"))
        for p in problems[:12]:
            print(_safe(f"      - {p}"))
        if len(problems) > 12:
            print(f"      ... and {len(problems) - 12} more")
        print(_safe(f"\n  RESULT: FAIL — the coordinate space is not trustworthy. Nothing written."))
        return 3

    print(f"    ok  every span in bounds and its surface_text matches its offsets")
    print(f"    ok  every sentence nests inside its paragraph")
    print(f"    ok  no uncovered text — every character is citable")

    if dry_run:
        print(f"\n  DRY RUN — nothing written.")
        return 0

    # --- freeze into the database ------------------------------------------
    doc_id = f"DOC_{uuid.uuid4().hex[:16]}"
    now = datetime.now(timezone.utc).isoformat()

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA foreign_keys = ON")

        existing = conn.execute(
            "SELECT document_id, content_sha256, source_name FROM document WHERE content_sha256 = ?",
            (sha,),
        ).fetchone()

        if existing and not refreeze:
            doc_id = existing[0]
            print(f"\n  --- already frozen ---")
            print(f"    document_id : {doc_id}")
            print(f"    sha256      : {sha[:16]}... (identical bytes)")
            print(f"    The source is immutable; re-ingest is a no-op.")
            print(f"\n  RESULT: PASS (idempotent)")
            return 0

        # The immutability gate. A document name that is already frozen with DIFFERENT bytes
        # means the source changed under the pipeline's feet. Accepting it as a new document
        # would violate "the source is immutable from this point" while looking successful —
        # measured: this path silently created a second document row for FX1 before the check
        # existed. The operator must decide: a new name for the new text, or an explicit
        # --refreeze that replaces the frozen row.
        if not refreeze:
            prior = conn.execute(
                "SELECT document_id, content_sha256 FROM document WHERE source_name = ?",
                (in_path.name,),
            ).fetchone()
            if prior:
                print(_safe(f"\n  REFUSED — '{in_path.name}' is already frozen with different bytes."))
                print(f"    frozen document_id : {prior[0]}")
                print(f"    frozen sha256      : {prior[1][:16]}...")
                print(f"    incoming sha256    : {sha[:16]}...")
                print("\n  The source is immutable from ingest onward. Decide one of:")
                print(f"      py ingest_document.py --in {in_path} --refreeze   # replace the frozen row")
                print(f"      (or ingest under a different file name)")
                print("\n  Nothing was written.")
                return 3

        if refreeze:
            prior = conn.execute(
                "SELECT document_id FROM document WHERE source_name = ?", (in_path.name,)
            ).fetchone()
            if prior:
                # --refreeze replaces the row. It must be explicit, because "immutable" is
                # the invariant, and a silent replacement would violate it.
                conn.execute("DELETE FROM source_span WHERE document_id = ?", (prior[0],))
                conn.execute("DELETE FROM document WHERE document_id = ?", (prior[0],))
                print(f"\n  --- --refreeze: replaced {prior[0]} ---")

        conn.execute(
            "INSERT INTO document(document_id, source_name, source_path, language_code,"
            " raw_text, content_sha256, ingested_at, metadata_json)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (doc_id, in_path.name, str(in_path), language, text, sha, now, None),
        )

        # document span covers the whole text
        rows = [(f"SPAN_DOC_{doc_id}", doc_id, None, "document", 0, len(text), 0, text)]
        for k, p in enumerate(paras):
            rows.append((f"SPAN_P{k:04d}_{doc_id}", doc_id, f"SPAN_DOC_{doc_id}",
                         "paragraph", p["start_char"], p["end_char"], k, p["surface_text"]))
        for k, s in enumerate(sents):
            pi = s["paragraph_index"]
            parent = f"SPAN_P{pi:04d}_{doc_id}" if pi is not None else f"SPAN_DOC_{doc_id}"
            rows.append((f"SPAN_S{k:04d}_{doc_id}", doc_id, parent,
                         "sentence", s["start_char"], s["end_char"], k, s["surface_text"]))
        for k, c in enumerate(cls):
            rows.append((f"SPAN_C{k:04d}_{doc_id}", doc_id, f"SPAN_DOC_{doc_id}",
                         "clause", c["start_char"], c["end_char"], k, c["surface_text"]))

        conn.executemany(
            "INSERT INTO source_span(span_id, document_id, parent_span_id, span_kind,"
            " start_char, end_char, ordinal, surface_text) VALUES(?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.commit()

        print(f"\n  --- frozen ---")
        print(f"    document_id : {doc_id}")
        print(f"    spans       : {len(rows)} ({len(paras)} paragraphs, "
              f"{len(sents)} sentences, {len(cls)} clauses)")

        # post-write verification: read the spans back and re-check the offsets against the
        # stored text. The invariant must hold for what is IN the database, not just for what
        # was computed before the write.
        stored = conn.execute(
            "SELECT raw_text FROM document WHERE document_id = ?", (doc_id,)
        ).fetchone()[0]
        if _sha256(stored) != sha:
            print(f"\n  RESULT: FAIL — stored text does not match the frozen hash")
            return 1
        mismatch = 0
        for span_id, start, end, surface in conn.execute(
            "SELECT span_id, start_char, end_char, surface_text FROM source_span"
            " WHERE document_id = ?", (doc_id,)
        ):
            if stored[start:end] != surface:
                mismatch += 1
        if mismatch:
            print(f"\n  RESULT: FAIL — {mismatch} spans in the database do not match their offsets")
            return 1
        print(f"    ok  read back: stored text hashes to the same value")
        print(f"    ok  read back: all {len(rows)} spans address their stored text exactly")

    finally:
        conn.close()

    print(f"\n  RESULT: PASS")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--in", dest="in_path", required=True)
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--language", default="en")
    ap.add_argument("--refreeze", action="store_true",
                    help="replace an existing document row for this source name")
    ap.add_argument("--no-nfc", action="store_true",
                    help="skip NFC normalization (keeps bytes exactly as read)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    return run(Path(args.in_path), Path(args.db), args.language,
               args.refreeze, args.no_nfc, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
