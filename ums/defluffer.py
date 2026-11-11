"""Stage 02.5 — defluffer.py. Drop presentation only; record every decision.

PIPELINE.md's step contract for stage 02.5 (line 1089):

    MUST    Presentation is dropped ONLY under a declared policy, and EVERY decision is
            recorded — kept or dropped, with a reason. Claim text is produced without
            restructuring. Offsets survive: downstream reads this as a SPAN FILTER over the
            frozen source, never as re-parsed text.
    SHOULD  Python proposes; an LLM decides what is presentation vs. claim (L8). Dense
            edited prose should be effectively a no-op that still records "we kept
            everything."
    WILL    —

And the boundary table's row for this stage (line 1120) is the most pointed warning in the
document:

    The LLM decides: WHAT IS PRESENTATION VS CLAIM — "as I was saying," "if I may," "to put it
    another way" are only recognizable as fluff by knowing the language. The declared policy
    (--coverage broad) frames the question; the LLM answers it per sentence.
    Python checks: every decision is recorded with a reason; the count reconciles; offsets
    survive as a span filter. Python checks the BOOKKEEPING of the decision, never makes it.
    Flag: WATCH — see F2.

WHY THIS IS THE TRAP STAGE. "Throat-clearing" sounds like a recognizable set of phrases, so
the obvious implementation is a phrase list. That is exactly what L8 forbids and exactly what
the previous build did — and it fails because the same phrase is fluff in one paragraph and
content in another. "As I was saying" in a transcript is throat-clearing; in a novel it is a
character speaking. No list can tell them apart. So Python does NOT hold a phrase list here.

WHAT PYTHON IS ALLOWED TO DO (F2's resolution, line 1176). Its proposal is STRUCTURAL only:
sentence boundaries and candidate spans where a discourse marker *could* sit. Nothing more.
It does not narrow the answer to a set of choices. The question put to the model is open:
"Does this sentence carry a claim, and if only part of it does, which part?" The model must be
free to mark a sentence as fluff when Python proposed nothing, and to mark a proposed span as
claim. Anything else asks the model to ratify a word list's output rather than read the text.

HOW THE PROPOSAL STAYS STRUCTURAL. Python proposes spans by position only:
  * a sentence that opens with an interruption-shaped boundary (a comma-led opener, a dash-led
    aside) — proposed because the punctuation makes a discourse marker POSSIBLE there, not
    because any word matched
  * a sentence whose first clause is shorter than the rest — a shape that often holds an
    opener, offered as a candidate span without naming any word
  * every sentence, unconditionally — so the model is never restricted to the candidates
The proposal is a set of PLACES to look, never a set of ANSWERS. If the model returns a span
Python did not propose, that is accepted and logged as `proposed_by: llm`.

EVERY DECISION NAMES ITS DECIDER. The spec is explicit: "A defluff row with no decider named
is unauditable, and an unauditable decision is how 'we dropped 40% of the text' goes
unnoticed." So each row carries decision (retained|omitted), reason, and decider. A row
without a decider is a validation failure and the stage refuses.

OFFSETS SURVIVE. The output is not new text. It is a set of source_selection rows that filter
the frozen source's spans. No character offset changes, so lineage is intact by construction —
which is why this stage cannot corrupt the coordinate space even when it drops text.

Exit codes follow PIPELINE.md's contract (line 1184): 0 success, 1/2 execution error,
3 validation gated. Stage 02.5 never produces 4.

Usage:
    py defluffer.py --document DOC_xxx
    py defluffer.py --document DOC_xxx --coverage broad --dry-run
    py defluffer.py --document DOC_xxx --stub      # no LLM; mark every sentence retained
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

# The declared policies. The spec names --coverage broad as the default frame. "selective"
# is the stricter frame: it asks the model to look for presentation more aggressively. The
# policy is DECLARED and recorded on the interpretation row — a defluff without a declared
# policy is unauditable, because "we dropped 40%" means nothing without knowing what was
# being looked for.
COVERAGE_MODES = {
    "broad": (
        "Dense edited prose is almost always all claim. Drop presentation only when a span "
        "carries no assertion at all — throat-clearing, self-interruption, or a pure "
        "restatement of something already said. When in doubt, KEEP. An over-drop is far "
        "worse than an under-drop: a kept filler sentence costs a downstream stage nothing, "
        "while a dropped claim is meaning lost with no way to recover it."
    ),
    "selective": (
        "Look actively for presentation: throat-clearing, hedges that assert nothing, "
        "self-interruption, restatement, and conversational scaffolding. Still never drop a "
        "span that asserts anything about the world, however briefly."
    ),
}

# The open question put to the model. Deliberately NOT "is this fluff?" — that invites a
# yes/no on Python's framing. The spec's own wording is used because it leaves the model free
# to find a claim where Python proposed none.
QUESTION = (
    "Does this sentence carry a claim, and if only part of it does, which part?"
)


def _safe(text: str) -> str:
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(enc, "replace").decode(enc, "replace")


def _load_document(conn: sqlite3.Connection, document_id: str):
    row = conn.execute(
        "SELECT document_id, source_name, language_code, raw_text FROM document"
        " WHERE document_id = ?",
        (document_id,),
    ).fetchone()
    if not row:
        return None
    spans = conn.execute(
        "SELECT span_id, parent_span_id, span_kind, start_char, end_char, ordinal, surface_text"
        " FROM source_span WHERE document_id = ? AND span_kind = 'sentence'"
        " ORDER BY ordinal",
        (document_id,),
    ).fetchall()
    return row, spans


def propose_candidates(sentence_text: str, start_char: int) -> list[dict]:
    """Propose candidate spans by SHAPE only. No word matching, no phrase list.

    Each candidate is a PLACE where a discourse marker could sit, not an answer. The model
    may ignore every one of these and mark a span Python never proposed — that is legal and
    expected (F2).

    The three shapes, each justified structurally:
      1. opening_clause — text up to the first comma or dash. A discourse marker, if present,
         almost always sits before the sentence's main clause, so this is where to look.
         Chosen by PUNCTUATION POSITION, not by matching any word.
      2. parenthetical — text between dashes or parentheses. Asides are structurally set off.
      3. whole_sentence — always offered, so the model is never confined to 1 and 2.
    """
    cands = [{
        "kind": "whole_sentence",
        "start_char": start_char,
        "end_char": start_char + len(sentence_text),
        "text": sentence_text,
        "basis": "every sentence is offered unconditionally",
    }]

    # opening clause: up to the first comma or dash
    for sep in (",", "—", "–", " - "):
        at = sentence_text.find(sep)
        if 0 < at < len(sentence_text) - 1:
            cands.append({
                "kind": "opening_clause",
                "start_char": start_char,
                "end_char": start_char + at,
                "text": sentence_text[:at],
                "basis": f"punctuation boundary at {sep!r} — a marker could sit before it",
            })
            break

    # parenthetical: between matching dashes or parentheses
    for open_ch, close_ch in (("(", ")"), ("—", "—"), ("–", "–")):
        o = sentence_text.find(open_ch)
        c = sentence_text.find(close_ch, o + 1) if o >= 0 else -1
        if 0 <= o < c < len(sentence_text) - 1:
            cands.append({
                "kind": "parenthetical",
                "start_char": start_char + o + len(open_ch),
                "end_char": start_char + c,
                "text": sentence_text[o + len(open_ch):c],
                "basis": "set off by delimiters — an aside by position",
            })
            break

    return cands


def build_prompt(document, spans, coverage: str) -> str:
    """Assemble the batch prompt. Every sentence gets the same open question.

    The model receives the sentence text and its span, plus candidate PLACES to look. It is
    told explicitly that it may mark a span Python did not propose. It is NOT told which words
    to look for — that would be Python deciding the language question.

    WHY THE OFFSETS ARE PRE-FILLED IN THE EXAMPLE. Measured 2026-10-28: the model returned
    start_char=0, end_char=0 for all 13 sentences. It echoed the field NAMES without copying
    the values, because the schema line showed `"start_char": N` — a placeholder — and nothing
    told it those numbers were already known. The validator refused the run, correctly. The
    fix is to show a filled example and state that the sentence's own range is what belongs
    there. A prompt that asks a model to invent numbers it was already given invites exactly
    this failure, and the model cannot be blamed for it.
    """
    lines = []
    lines.append("You are the defluff stage of a prose-to-ledger pipeline.")
    lines.append("")
    lines.append("DEFLUFF POLICY (declared):")
    lines.append("  " + COVERAGE_MODES.get(coverage, COVERAGE_MODES["broad"]))
    lines.append("")
    lines.append("YOUR QUESTION, for each sentence:")
    lines.append("  " + QUESTION)
    lines.append("")
    lines.append("RULES:")
    lines.append("  1. Every sentence must get a decision. No sentence may be skipped.")
    lines.append("  2. decision is 'retained' or 'omitted'.")
    lines.append("  3. start_char and end_char are GIVEN to you below for each sentence. Copy them")
    lines.append("     EXACTLY. If you keep the whole sentence, copy its full range unchanged. If you")
    lines.append("     drop only part, narrow the range to the part being dropped. Never invent a")
    lines.append("     number, and never use 0 unless the sentence actually starts at character 0.")
    lines.append("  4. reason: one short sentence saying why. A real reason, not the word 'fluff'.")
    lines.append("  5. proposed_by: 'python' if you accepted a candidate span, 'llm' if you found")
    lines.append("     presentation where Python proposed nothing. Both are legal.")
    lines.append("  6. You may NOT restructure. Omission only. You may not reorder, merge, or rewrite.")
    lines.append("  7. When in doubt, retain. A dropped claim is unrecoverable.")
    lines.append("")
    lines.append("OUTPUT: a JSON array only. No prose before or after. Shape of one element:")
    lines.append('  {"span_id": "the span_id given below",')
    lines.append('   "decision": "retained" or "omitted",')
    lines.append('   "start_char": <the sentence\'s start_char given below>,')
    lines.append('   "end_char": <the sentence\'s end_char given below>,')
    lines.append('   "reason": "why",')
    lines.append('   "proposed_by": "python" or "llm"}')
    lines.append("")
    lines.append("SENTENCES TO JUDGE:")
    for s in spans:
        cands = propose_candidates(s["surface_text"], s["start_char"])
        lines.append("")
        lines.append(f"span_id  : {s['span_id']}")
        lines.append(f"start_char: {s['start_char']}")
        lines.append(f"end_char  : {s['end_char']}")
        lines.append(f"text      : {s['surface_text']!r}")
        extras = [c for c in cands if c["kind"] != "whole_sentence"]
        if extras:
            lines.append(f"candidates (places a marker COULD sit — not answers):")
            for c in extras:
                lines.append(
                    f"  - {c['kind']} [{c['start_char']},{c['end_char']}) "
                    f"{c['text']!r}  ({c['basis']})"
                )
    lines.append("")
    lines.append("Return the JSON array now.")
    return "\n".join(lines)


def call_llm(prompt: str, timeout: int = 240) -> tuple[str, str | None]:
    """Call the approved wrapper. Returns (response_text, error).

    The wrapper is the ONLY LLM egress point (AGENTS.md), so this stage shells out to it
    rather than importing a client. That keeps key handling in one place.
    """
    PROMPT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    in_file = PROMPT_DIR / f"defluff_{stamp}.in.txt"
    out_file = PROMPT_DIR / f"defluff_{stamp}.out.txt"
    in_file.write_text(prompt, encoding="utf-8")
    try:
        proc = subprocess.run(
            [sys.executable, str(WRAPPER), "--in-file", str(in_file),
             "--out-file", str(out_file), "--source", "cloud",
             # D28 (measured torture rung): the decisions array for 252 sentences needs
             # ~10k output tokens; at the wrapper default the response TRUNCATED mid-array
             # (began '[\n {' but never closed) and _extract_json refused with the
             # misleading "no JSON array found". D13/D19 pattern: scope the cap to the
             # caller that needs it. For docs far past this size the general answer is
             # defluff windowing (stage-06's D15 pattern) — recorded as H9's next rung.
             "--max-tokens", "32768"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout,
        )
        if proc.returncode != 0:
            return "", f"wrapper exit {proc.returncode}: {(proc.stderr or '').strip()[:300]}"
        if not out_file.exists():
            return "", "wrapper produced no output file"
        response = out_file.read_text(encoding="utf-8").strip()
        if not response:
            # Measured in FX1's run 3: an empty 200 OK is a real outcome when the model spends
            # every token on reasoning. A stage that checks the status code and not the content
            # stores nothing and reports success. Fail loudly.
            return "", "empty response (the model may have exhausted its token budget on reasoning)"
        # Success path: the response is in hand — safe to clean up. Every FAILURE branch
        # (above and the timeout below) now KEEPS both files (D28): the truncation that
        # broke the torture rung was invisible because defluff deleted the very response
        # that proved it, forcing a model re-run just to diagnose.
        for f in (in_file, out_file):
            try:
                f.unlink()
            except OSError:
                pass
        return response, None
    except subprocess.TimeoutExpired:
        return "", f"wrapper timed out after {timeout}s"


def _extract_json(text: str):
    """Pull the JSON array out of a model response, tolerating fences and preamble."""
    t = text.strip()
    if t.startswith("```"):
        # strip a fenced block
        lines = t.splitlines()
        lines = [ln for ln in lines if not ln.strip().startswith("```")]
        t = "\n".join(lines).strip()
    start = t.find("[")
    end = t.rfind("]")
    if start < 0 or end < 0 or end <= start:
        raise ValueError(f"no JSON array found in the response: {t[:200]!r}")
    return json.loads(t[start:end + 1])


def validate_decisions(decisions, spans) -> list[str]:
    """The accounting checks. Python never judges the decision — only its bookkeeping.

    Each check maps to a spec requirement:
      * every sentence has a decision        -> "every decision is recorded"
      * every row names its decider          -> "a row with no decider is unauditable"
      * every row has a reason               -> "kept or dropped, with a reason"
      * decisions are in the closed set      -> "retained|omitted"
      * offsets fall inside their sentence   -> "offsets survive"
      * omitted spans are non-empty          -> an empty omission records nothing
    """
    problems = []
    by_span = {s["span_id"]: s for s in spans}

    seen = set()
    for d in decisions:
        sid = d.get("span_id")
        if sid not in by_span:
            problems.append(f"decision for unknown span_id {sid!r}")
            continue
        seen.add(sid)
        decision = d.get("decision")
        if decision not in ("retained", "omitted"):
            problems.append(f"{sid}: decision {decision!r} is not retained|omitted")
        if not d.get("reason") or not str(d.get("reason")).strip():
            problems.append(f"{sid}: no reason recorded")
        if not d.get("proposed_by"):
            problems.append(f"{sid}: no decider recorded (proposed_by missing)")
        s = by_span[sid]
        try:
            start = int(d.get("start_char", s["start_char"]))
            end = int(d.get("end_char", s["end_char"]))
        except (TypeError, ValueError):
            problems.append(f"{sid}: non-numeric offsets")
            continue
        if not (s["start_char"] <= start <= end <= s["end_char"]):
            problems.append(
                f"{sid}: offsets [{start},{end}) fall outside the sentence "
                f"[{s['start_char']},{s['end_char']})"
            )
        if decision == "omitted" and end <= start:
            problems.append(f"{sid}: omitted but the range is empty — records nothing")

    missing = [s["span_id"] for s in spans if s["span_id"] not in seen]
    if missing:
        problems.append(f"{len(missing)} sentences got no decision: {missing[:5]}")

    return problems


def stub_decisions(spans) -> list[dict]:
    """No-LLM fallback: mark every sentence retained, with an honest reason.

    This exists for deterministic testing and for the case where the model is unavailable.
    It is NOT a silent pass: the reason names the stub explicitly, so a run that used it is
    distinguishable from one the model judged. The spec's "dense edited prose should be
    effectively a no-op that still records 'we kept everything'" is what this implements.
    """
    return [
        {
            "span_id": s["span_id"],
            "decision": "retained",
            "start_char": s["start_char"],
            "end_char": s["end_char"],
            "reason": "kept whole — stub run: no LLM judgment was made",
            "proposed_by": "stub",
        }
        for s in spans
    ]


def run(document_id: str, db_path: Path, coverage: str, use_stub: bool,
        dry_run: bool, keep_prompt: bool) -> int:
    if not db_path.exists():
        print(_safe(f"  ERROR: {db_path} not found"))
        return 2

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        loaded = _load_document(conn, document_id)
        if not loaded:
            print(_safe(f"  ERROR: document {document_id} not found"))
            return 2
        doc, spans = loaded
        if not spans:
            print(_safe(f"  ERROR: document {document_id} has no sentence spans — run ingest first"))
            return 2

        print(_safe(f"  document    : {doc['source_name']} ({document_id})"))
        print(f"  language    : {doc['language_code']}")
        print(f"  policy      : {coverage}")
        print(f"  sentences   : {len(spans)}")
        print(f"  mode        : {'STUB (no LLM)' if use_stub else 'LLM decides'}")

        # --- propose ------------------------------------------------------
        candidate_count = sum(
            1 for s in spans for c in propose_candidates(s["surface_text"], s["start_char"])
            if c["kind"] != "whole_sentence"
        )
        print(f"\n  --- proposal (structural only) ---")
        print(f"    candidate spans offered : {candidate_count}")
        print(f"    plus every sentence unconditionally — the model is never confined")

        # --- decide -------------------------------------------------------
        if use_stub:
            decisions = stub_decisions(spans)
        else:
            prompt = build_prompt(doc, spans, coverage)
            if keep_prompt:
                PROMPT_DIR.mkdir(parents=True, exist_ok=True)
                pf = PROMPT_DIR / f"defluff_{document_id}.prompt.txt"
                pf.write_text(prompt, encoding="utf-8")
                print(f"    prompt saved : {pf}")
            print(f"\n  --- asking the model ---")
            print(f"    question : {QUESTION}")
            response, err = call_llm(prompt)
            if err:
                print(_safe(f"\n  REFUSED — the model call failed: {err}"))
                print("\n  A failed defluff must not fall back to a silent stub: that would")
                print("  record 'we kept everything' when nothing was judged. Re-run, or use")
                print("  --stub deliberately to record that no judgment was made.")
                return 1
            try:
                decisions = _extract_json(response)
            except (ValueError, json.JSONDecodeError) as exc:
                print(_safe(f"\n  REFUSED — the response was not usable JSON: {exc}"))
                return 1

        # --- validate the bookkeeping -------------------------------------
        print(f"\n  --- accounting ---")
        problems = validate_decisions(decisions, spans)
        if problems:
            print(_safe(f"    VIOLATIONS ({len(problems)}):"))
            for p in problems[:12]:
                print(_safe(f"      - {p}"))
            if len(problems) > 12:
                print(f"      ... and {len(problems) - 12} more")
            print(_safe(f"\n  RESULT: FAIL — the decision record is not auditable. Nothing written."))
            return 3

        retained = [d for d in decisions if d.get("decision") == "retained"]
        omitted = [d for d in decisions if d.get("decision") == "omitted"]
        by_llm = [d for d in decisions if d.get("proposed_by") == "llm"]
        by_stub = [d for d in decisions if d.get("proposed_by") == "stub"]

        print(f"    ok  every sentence has a decision ({len(decisions)}/{len(spans)})")
        print(f"    ok  every row names its decider and a reason")
        print(f"    ok  every offset falls inside its sentence")
        print(f"    retained : {len(retained)}")
        print(f"    omitted  : {len(omitted)}")
        if by_llm:
            print(f"    decided by the model where Python proposed nothing : {len(by_llm)}")
        if by_stub:
            print(f"    stub decisions (no judgment made) : {len(by_stub)}")

        if omitted:
            kept_pct = len(retained) / len(spans) * 100
            print(f"    kept     : {kept_pct:.1f}% of sentences")
            print(f"    dropped spans:")
            for d in omitted[:6]:
                print(_safe(f"      {d['span_id']} {d.get('reason', '')[:70]!r}"))
            if len(omitted) > 6:
                print(f"      ... and {len(omitted) - 6} more")

        if dry_run:
            print(f"\n  DRY RUN — nothing written.")
            return 0

        # --- write the span filter ----------------------------------------
        now = datetime.now(timezone.utc).isoformat()
        interpretation_id = f"INT_{uuid.uuid4().hex[:16]}"

        conn.execute(
            "INSERT INTO interpretation(interpretation_id, document_id, snapshot_status,"
            " completion_status, preparation_policy, coverage_mode, processor_version,"
            " sealed_at, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (interpretation_id, document_id, "DRAFT", "complete", "defluff",
             coverage, "defluffer.py v1", None, now),
        )

        rows = []
        for d in decisions:
            rows.append((
                f"SEL_{uuid.uuid4().hex[:16]}",
                interpretation_id,
                document_id,
                d["span_id"],
                int(d["start_char"]),
                int(d["end_char"]),
                d["decision"],
                d["reason"],
                coverage,
            ))
        conn.executemany(
            "INSERT INTO source_selection(selection_id, interpretation_id, document_id,"
            " span_id, start_char, end_char, decision, reason, coverage_mode)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.commit()

        print(f"\n  --- written ---")
        print(f"    interpretation_id : {interpretation_id}")
        print(f"    source_selection  : {len(rows)} rows")

        # read back and confirm the accounting held in the database
        written = conn.execute(
            "SELECT decision, count(*) FROM source_selection WHERE interpretation_id = ?"
            " GROUP BY decision",
            (interpretation_id,),
        ).fetchall()
        tally = {r[0]: r[1] for r in written}
        print(f"    read back : {tally.get('retained', 0)} retained, "
              f"{tally.get('omitted', 0)} omitted")
        if sum(tally.values()) != len(spans):
            print(f"\n  RESULT: FAIL — {sum(tally.values())} rows written for {len(spans)} sentences")
            return 1
        print(f"    ok  row count matches sentence count")

    finally:
        conn.close()

    print(f"\n  RESULT: PASS")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--document", required=True, help="document_id to defluff")
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--coverage", default="broad", choices=sorted(COVERAGE_MODES))
    ap.add_argument("--stub", action="store_true",
                    help="no LLM; mark every sentence retained and say so")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--keep-prompt", action="store_true")
    args = ap.parse_args()
    return run(args.document, Path(args.db), args.coverage, args.stub,
               args.dry_run, args.keep_prompt)


if __name__ == "__main__":
    sys.exit(main())
