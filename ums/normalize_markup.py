"""Stage 01.5 — normalize_markup.py. Strip mechanical markup only.

PIPELINE.md's step contract for stage 01.5 (line 1087):

    MUST    Mechanical markup is removed BEFORE the coordinate space is frozen:
            <ref> blocks and their contents, {{templates}}, [edit] links, table
            scaffolding. Every removal is recorded. NO LLM DECIDES THIS — markup is
            not language. Runs before 02, because 02's offsets are what every later
            stage filters over.
    SHOULD  A deterministic regex/template pass per markup dialect; refuse unknown
            template syntax rather than guessing.
    WILL    Additional dialects (LaTeX, Markdown tables) as sources require.

Read the MUST twice. It says "NO LLM DECIDES THIS." That is unusual in this pipeline —
almost every other stage hands judgment to the model. The reason is stated in the spec's
own words: markup is not language. A `<ref>` element and its contents are a citation
apparatus; the prose does not assert them. Deciding whether "Water Tower Survey" is a claim
the document makes is not a reading question, it is a parsing question. So this stage is
pure Python, and that is correct here rather than a violation of L8.

WHY THIS RUNS BEFORE STAGE 02. Stage 02 freezes the coordinate space, and every later stage
addresses text by character offset into that frozen text. If markup is stripped after the
freeze, every offset computed against the marked-up text shifts, and lineage breaks. So the
strip happens first and 02 freezes the clean text. This is why the removal log matters: it
is the only record that the strip happened at all, because after 02 the marked-up text is
gone.

THE RECORDING REQUIREMENT, TAKEN SERIOUSLY. "Every removal is recorded" is the invariant
that makes this stage auditable. A strip that silently deletes 40% of a document and reports
success is the "built is not used" failure in its worst form — the pipeline would then
compile a ledger from text nobody chose. So every removal writes a row: what kind of
construct, where it was in the ORIGINAL text, how long, and what was removed. The log is the
evidence that the strip was mechanical and not editorial.

WHAT COUNTS AS MECHANICAL. Four constructs, each named by the spec:
  * <ref ...> ... </ref>          citation apparatus — tag plus its contents
  * <ref ... />                    self-closing citation
  * {{ ... }}                      template invocations (nested braces tracked)
  * [edit]                         section-edit links
  * <table ...> ... </table>       table scaffolding
  * HTML comments <!-- ... -->     editorial apparatus
  * <sup>/<sub>...</sup>           presentational wrappers — the tag goes, the text stays
  * [[link|display]]               wiki links — the display text stays, the target goes
  * bare HTML tags <b> etc.        the tag goes, the text stays

The last three are different from the first five and the difference matters: a `<ref>` is
removed WITH its contents because its contents are apparatus; a `<b>` is removed WITHOUT its
contents because the text inside is prose. Confusing the two either deletes prose or leaves
markup in it. So each pattern declares whether it takes its contents with it.

WHAT THIS STAGE REFUSES. The spec's SHOULD: "refuse unknown template syntax rather than
guessing." A `{{` with no matching `}}`, or a `<ref` with no closing tag, is malformed. The
stage refuses rather than stripping half a construct, because a half-strip leaves either
dangling markup or a truncated sentence — both of which corrupt the ledger silently. Refusal
is exit 3 (validation gated): the source is not in a state the pipeline can compile, and
that is a source problem, not a crash.

Exit codes follow PIPELINE.md's contract (line 1184): 0 success, 1/2 execution error,
3 validation gated.

Usage:
    py normalize_markup.py --in fixtures/FX2_wikipedia_markup.txt
    py normalize_markup.py --in X.txt --out Y.txt --log Y.removals.jsonl
    py normalize_markup.py --in X.txt --dry-run      # report, write nothing
"""
import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT_DIR = HERE / "out"
LOG_DIR = HERE / "out" / "logs"


# ---------------------------------------------------------------------------
# The constructs. Order matters: a construct that swallows contents must run
# before a construct that only strips a tag, or the contents-swallower will
# match a partially-stripped remnant.
#
# Each entry: (name, compiled pattern, takes_contents)
#   takes_contents=True  -> the whole match is removed (apparatus)
#   takes_contents=False -> only the tag/link syntax goes; inner text is kept
#                          via a replacement group
# ---------------------------------------------------------------------------
def _build_constructs() -> list[tuple[str, re.Pattern, bool, str]]:
    return [
        # --- apparatus: removed with their contents -------------------------
        (
            "ref_block",
            re.compile(r"<ref\b[^>]*>.*?</ref>", re.S),
            True,
            "",
        ),
        (
            "ref_self_closing",
            re.compile(r"<ref\b[^>]*/>", re.S),
            True,
            "",
        ),
        (
            "html_comment",
            re.compile(r"<!--.*?-->", re.S),
            True,
            "",
        ),
        (
            "table_block",
            re.compile(r"<table\b[^>]*>.*?</table\s*>", re.S | re.I),
            True,
            "",
        ),
        (
            "template",
            # {{ ... }} with nested-brace tracking done by the balancing pass below;
            # this pattern catches the non-nested common case.
            re.compile(r"\{\{[^{}]*\}\}", re.S),
            True,
            "",
        ),
        # --- presentational: tag goes, text stays ---------------------------
        (
            "sup_sub_wrapper",
            re.compile(r"</?(?:sup|sub)\b[^>]*>", re.I),
            False,
            "",
        ),
        (
            "wiki_link",
            # [[target|display]] keeps display; [[target]] keeps target as display
            re.compile(r"\[\[[^\]|]*\|([^\]]*)\]\]"),
            False,
            r"\1",
        ),
        (
            "wiki_link_plain",
            re.compile(r"\[\[([^\]]*)\]\]"),
            False,
            r"\1",
        ),
        (
            "edit_link",
            re.compile(r"\[edit\]", re.I),
            False,
            "",
        ),
        (
            "html_tag",
            # any remaining simple HTML tag, opening or closing, with no contents swallowed
            re.compile(r"</?[a-zA-Z][a-zA-Z0-9]*(?:\s[^<>]*)?/?>"),
            False,
            "",
        ),
    ]


CONSTRUCTS = _build_constructs()

# After stripping, these must not survive. If one does, the strip was incomplete and the
# text is not safe to freeze. Each is a mechanical marker of unremoved markup.
SURVIVORS = [
    ("<", "angle bracket"),
    ("{{", "template opener"),
    ("}}", "template closer"),
    ("[edit]", "edit link"),
    ("[[", "wiki link opener"),
    ("]]", "wiki link closer"),
]


def _balance_templates(text: str) -> tuple[str, list[dict]]:
    """Remove {{ ... }} templates with proper brace nesting.

    A regex cannot match nested braces: {{outer|{{inner}}}} needs depth tracking. A naive
    pattern strips the inner pair and leaves {{outer|}}, which is still markup and reads as
    a broken sentence. So templates are removed by a depth-counting scan, and each removal
    is recorded with its span in the ORIGINAL text.

    Returns (text_without_templates, removals). Removals are in original coordinates and
    each carries its own length, so the caller can map spans back if needed.
    """
    removals: list[dict] = []
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text.startswith("{{", i):
            depth = 0
            j = i
            while j < n:
                if text.startswith("{{", j):
                    depth += 1
                    j += 2
                    continue
                if text.startswith("}}", j):
                    depth -= 1
                    j += 2
                    if depth == 0:
                        break
                    continue
                j += 1
            if depth != 0:
                # unbalanced — signal to the caller; the scan cannot continue safely
                raise ValueError(
                    f"unbalanced template opened at offset {i}: no matching '}}}}'"
                )
            removals.append({
                "construct": "template",
                "start": i,
                "end": j,
                "length": j - i,
                "matched": j - i,
                "removed": text[i:j],
                "keeps_contents": False,
            })
            i = j
            continue
        out.append(text[i])
        i += 1
    return "".join(out), removals


def _apply_constructs(text: str) -> tuple[str, list[dict]]:
    """Apply every regex construct in order. Returns (text, removals).

    Removals record spans in the text AS IT EXISTS when that construct runs. Because each
    pass shortens the text, later spans are in a shifted coordinate space. The log states
    this explicitly rather than pretending otherwise: a span in the log is valid against
    the intermediate text. For the audit question that matters — "what was removed and how
    much" — the removed text itself is the evidence, and it is stored verbatim.

    Each removal records TWO lengths, and the distinction is load-bearing for the
    accounting check:
        matched  — how much text the pattern matched
        removed  — how much text actually left the document
    For a construct that takes its contents (`<ref>`), the two are equal. For one that keeps
    its contents (`<b>text</b>`, `[[target|display]]`), the match is longer than what is
    removed, because the inner text stays. Summing `matched` over both kinds overstates the
    loss — measured: FX2b reported 769 chars accounted for against 744 actually gone, a
    25-char discrepancy that is exactly the difference between the two columns. The
    reconciliation check caught it. Sum `removed`, never `matched`.
    """
    removals: list[dict] = []
    for name, pattern, takes_contents, replacement in CONSTRUCTS:
        if takes_contents:
            def _sub(m: re.Match, _n=name) -> str:
                removals.append({
                    "construct": _n,
                    "start": m.start(),
                    "end": m.end(),
                    "length": m.end() - m.start(),
                    "matched": m.end() - m.start(),
                    "removed": m.group(0),
                    "keeps_contents": False,
                })
                return ""
            text = pattern.sub(_sub, text)
        else:
            def _sub_keep(m: re.Match, _n=name, _r=replacement) -> str:
                kept_text = m.expand(_r)
                # "removed" is what actually left the document: the match minus what
                # survives in its place. Recording len(kept_text) here was wrong — for
                # `<sup>` the kept text is empty and the tag's 5 chars are gone, but the
                # log said 0 removed. That undercounted by 12 chars on FX2b and the
                # reconciliation check caught it.
                removals.append({
                    "construct": _n,
                    "start": m.start(),
                    "end": m.end(),
                    "length": (m.end() - m.start()) - len(kept_text),
                    "matched": m.end() - m.start(),
                    "removed": m.group(0),
                    "kept": kept_text,
                    "keeps_contents": True,
                })
                return kept_text
            text = pattern.sub(_sub_keep, text)
    return text, removals


def _collapse_whitespace(text: str) -> tuple[str, int]:
    """Collapse runs of spaces and blank lines left behind by removals.

    This is mechanical, not editorial: removing an inline <ref> leaves "since. It" with a
    double space, and leaving it means every downstream tokenizer sees a phantom gap. Line
    structure is preserved because paragraph boundaries are stage 02's business — this
    collapses only within-line spacing and strips trailing spaces.

    Returns (text, chars_removed) so the caller can report the true character accounting.
    An earlier version returned only the text and the stage reported "kept 100.0%" while
    actually dropping 10 characters — a rounding that hid real work. Trailing spaces are
    genuinely removed, so they are genuinely counted.
    """
    removed = 0
    lines = []
    for line in text.split("\n"):
        collapsed = re.sub(r"[ \t]+", " ", line).strip()
        removed += len(line) - len(collapsed)
        lines.append(collapsed)
    # remove runs of blank lines beyond one — a removed block leaves several
    out: list[str] = []
    blank = 0
    for line in lines:
        if not line:
            blank += 1
            if blank > 1:
                removed += 1  # the newline this blank line occupied
                continue
        else:
            blank = 0
        out.append(line)
    return "\n".join(out).strip() + "\n", removed


def normalize(text: str) -> tuple[str, list[dict], list[str], int]:
    """The whole strip. Returns (clean_text, removals, problems, whitespace_chars_removed).

    problems is non-empty when the text carries markup this stage cannot strip safely —
    unbalanced constructs. The caller decides what to do; this function never guesses.

    The fourth return value exists because "kept 100.0%" was a false statement. Removing
    markup is not the only thing this stage does: it also collapses whitespace, and on a
    document with no markup that is the ONLY change — so a stage that reported "100% kept,
    0 removals" while silently dropping 10 trailing spaces was misreporting its own work.
    Character accounting must reconcile: in - out = removed_markup + removed_whitespace.
    """
    problems: list[str] = []
    removals: list[dict] = []

    original_len = len(text)

    try:
        text, tpl_removals = _balance_templates(text)
        removals.extend(tpl_removals)
    except ValueError as exc:
        problems.append(str(exc))

    text, regex_removals = _apply_constructs(text)
    removals.extend(regex_removals)

    text, ws_removed = _collapse_whitespace(text)

    # the survivor check — the invariant that the strip actually completed
    for marker, label in SURVIVORS:
        if marker in text:
            # find the first occurrence and quote its surroundings so the failure is locatable
            at = text.index(marker)
            lo = max(0, at - 40)
            hi = min(len(text), at + 40)
            problems.append(
                f"{label} survived the strip at offset {at}: "
                f"...{text[lo:hi].replace(chr(10), ' ')}..."
            )

    for r in removals:
        r["original_document_chars"] = original_len
    return text, removals, problems, ws_removed


def _safe(text: str) -> str:
    """Make text safe to print on any console encoding.

    The failure this prevents is specific and was measured: a refusal message carrying a
    BOM (\\ufeff) crashed the REFUSAL PATH with UnicodeEncodeError under cp1252, so the
    stage died with a traceback instead of returning exit 3. A gate that cannot report its
    own reason is worse than no gate — the operator sees a crash and cannot tell a source
    problem from a code bug. So every string this script prints passes through here.
    """
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(enc, "replace").decode(enc, "replace")


def run(in_path: Path, out_path: Path | None, log_path: Path | None,
        dry_run: bool) -> int:
    if not in_path.exists():
        print(f"  ERROR: {in_path} not found")
        return 2

    # utf-8-sig strips a BOM if one is present. A BOM is not markup the pipeline should
    # ever carry into the ledger, and leaving it in makes the first token of the document
    # a zero-width character that no downstream stage expects.
    raw = in_path.read_text(encoding="utf-8-sig")
    clean, removals, problems, ws_removed = normalize(raw)

    print(_safe(f"  source      : {in_path}"))
    print(f"  in chars    : {len(raw):,}")
    print(f"  out chars   : {len(clean):,}")

    # Character accounting must reconcile, or the percentages above are decoration.
    # in - out must equal (markup removed) + (whitespace collapsed).
    markup_removed = sum(r["length"] for r in removals)
    # A construct that keeps its contents ("wiki_link", "html_tag") records its full matched
    # length but only the syntax is gone; its inner text remains. So the naive sum overstates
    # the loss. Reconcile against the actual difference instead, and report both.
    actual_delta = len(raw) - len(clean)

    # Report the delta in characters rather than a rounded percentage. "kept 100.0%" was a
    # false statement on a document with no markup: the strip removed 10 trailing spaces and
    # the rounding reported none of it. Characters gone is the honest headline.
    print(f"  removed     : {actual_delta:,} chars of {len(raw):,} "
          f"({actual_delta / len(raw) * 100:.2f}% of the original)" if raw else "  removed     : 0")
    print(f"  removals    : {len(removals)}")
    print(f"  accounting  : {len(raw):,} in - {len(clean):,} out = {actual_delta:,} chars gone")
    print(f"                markup matched {markup_removed:,} + whitespace {ws_removed:,}"
          f" = {markup_removed + ws_removed:,}")

    if removals:
        by_kind: dict[str, list[dict]] = {}
        for r in removals:
            by_kind.setdefault(r["construct"], []).append(r)
        print(f"  by construct:")
        for kind in sorted(by_kind):
            items = by_kind[kind]
            chars = sum(r["length"] for r in items)
            print(f"    {kind:<20} {len(items):>3} removals  {chars:>7,} chars")

    # The reconciliation check. A mismatch means the strip did something it did not record,
    # which is exactly the "every removal is recorded" invariant failing. Report it as a
    # problem rather than printing a comfortable percentage over an unexplained delta.
    if not problems and markup_removed + ws_removed != actual_delta:
        problems.append(
            f"accounting does not reconcile: {actual_delta:,} chars gone but "
            f"{markup_removed + ws_removed:,} accounted for "
            f"({markup_removed:,} markup + {ws_removed:,} whitespace) — "
            f"{actual_delta - markup_removed - ws_removed:+,} unexplained"
        )

    if problems:
        print(f"\n  REFUSED — {len(problems)} problem(s):")
        for p in problems:
            print(_safe(f"    - {p}"))
        print("\n  The source carries markup this stage cannot strip mechanically. That is")
        print("  a source problem, not a crash: the text needs cleaning before the pipeline")
        print("  can freeze it. Nothing was written.")
        return 3

    # The invariant the fixture exists to prove: no mechanical markup survives.
    print(f"\n  survivor check: PASS — no <, {{{{, }}}}, [edit], [[, ]] in the output")

    # Quote the text the next stage will receive, so the strip is visible rather than asserted.
    preview = " ".join(clean.split())
    print(f"\n  output preview:")
    print(f"    {preview[:160]}{'...' if len(preview) > 160 else ''}")

    if dry_run:
        print("\n  DRY RUN — nothing written.")
        return 0

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    if out_path is None:
        out_path = OUT_DIR / f"{in_path.stem}.normalized.txt"
    if log_path is None:
        log_path = LOG_DIR / f"{in_path.stem}.removals.jsonl"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    out_path.write_text(clean, encoding="utf-8")

    with log_path.open("w", encoding="utf-8") as fh:
        for r in removals:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    # A manifest row so the artifact proves its own provenance. The "built is not used"
    # discipline: a stage's output should be able to say what produced it.
    manifest = {
        "stage": "01.5 normalize_markup",
        "at": datetime.now(timezone.utc).isoformat(),
        "source": str(in_path),
        "source_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "output": str(out_path),
        "output_sha256": hashlib.sha256(clean.encode("utf-8")).hexdigest(),
        "chars_in": len(raw),
        "chars_out": len(clean),
        "removals": len(removals),
        "constructs": sorted({r["construct"] for r in removals}),
        "decision": "mechanical_strip_no_llm",
    }
    manifest_path = log_path.with_suffix(".manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print(f"\n  wrote       : {out_path}")
    print(f"  removal log : {log_path}")
    print(f"  manifest    : {manifest_path}")
    print(f"\n  RESULT: PASS")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--in", dest="in_path", required=True, help="source text to normalize")
    ap.add_argument("--out", dest="out_path", default=None)
    ap.add_argument("--log", dest="log_path", default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    return run(Path(args.in_path),
               Path(args.out_path) if args.out_path else None,
               Path(args.log_path) if args.log_path else None,
               args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
