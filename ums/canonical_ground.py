"""Stage 08.5 — canonical_ground.py. Every node carries a canonical ID.

PIPELINE.md step contract (line 1097):

    MUST    EVERY NODE CARRIES A CANONICAL ID — provisional at minimum. Nothing is left
            without one. Assignment is mandatory; grounding is optional but recommended.
    SHOULD  Provisional IDs assigned first (sense-bearing, with a definition); the optional
            lookup is upgrade-only — it never changes a claim, a role, or a dimension.
    WILL    Off by default so tests stay deterministic; enable with --funnel/--llm.

Walkthrough (line 629): en.book.written_work.noun.provisional for the book — provisional
at minimum, dictionary funnel can upgrade, nothing left without an ID.

ID grammar (AGENTS §10): {language}.{lemma}.{microgloss}.{pos}.{namespace}
Deterministic provisional path (AGENTS §10's structural fallback): microgloss = lemma —
en.give.give.verb.provisional. The sense-bearing microgloss (book.written_work) is PHASE 1
(--llm), the dictionary upgrade (namespace -> public) is PHASE 2 (--funnel). Both are
optional here per the WILL: this stage's MUST is satisfied by assignment alone, and default
runs stay deterministic so tests measure the pipeline, not the model.

The three node kinds:
  synapse        pos slot = verb   (the hub's lemma)
  noun_phrase    pos slot = noun   (the NP's head lemma) — matches the walkthrough
  entity         pos slot = entity — a referent has no part of speech; A6 wants the KIND
                 named, and the sort vocabulary lives on the dictionary layer (entity.sort,
                 one of SCHEMA.md's three proposed nullable columns, not yet in the DDL).
                 Named honestly here rather than borrowing a word-class slot.

Slug rules (deterministic transliteration mechanics, NOT language knowledge):
  NFKD -> strip to ASCII -> lowercase -> non [a-z0-9] runs collapse to single '_' -> trim.
  An empty result (all-non-ASCII label) falls back to 'x' — an ID field may never be empty.

Upgrade-only: this stage UPDATEs rows whose canonical_id IS NULL. An existing provisional
is never overwritten (the measured bug where phase-2 clobbered phase-1 senses lives in the
other direction; both directions are protected by fill-only).

Writes: in place on synapse / noun_phrase / entity (this stage and 08.5 are the ID layer;
stage 08 remains the ledger writer for content rows — these UPDATEs are the assignment the
contract mandates). Read back: zero NULLs, every ID matches the five-field grammar.

Exit codes: 0 success, 1/2 execution error, 3 validation gated.

Usage:
    py canonical_ground.py --document DOC_xxx
"""
import argparse
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "db" / "ums.db"

ID_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+\.[a-z0-9_]+\.[a-z0-9_]+\.[a-z0-9_]+$")
LANG = "en"  # document.language_code drives this; all current fixtures are en


def _safe(text: str) -> str:
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(enc, "replace").decode(enc, "replace")


def slug(text: str) -> str:
    """Deterministic transliteration. Mechanics, not language knowledge."""
    ascii_txt = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    sluged = re.sub(r"[^a-z0-9]+", "_", ascii_txt.lower()).strip("_")
    return sluged or "x"


def make_id(language: str, lemma: str, pos: str, namespace: str = "provisional") -> str:
    s = slug(lemma)
    return f"{language}.{s}.{s}.{pos}.{namespace}"


def run(document_id: str, db_path: Path, dry_run: bool) -> int:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        doc = conn.execute(
            "SELECT document_id, source_name, language_code FROM document"
            " WHERE document_id = ?", (document_id,)).fetchone()
        if not doc:
            print(_safe(f"  ERROR: document {document_id} not found"))
            return 2
        lang = (doc["language_code"] or LANG).split("-")[0]

        print(_safe(f"  document : {doc['source_name']} ({document_id})"))
        print(f"  language : {lang}")
        print(f"  mode     : provisional assignment (deterministic; --llm/--funnel = WILL)")

        # --- assign, fill-only -------------------------------------------------
        n_syn = n_np = n_ent = 0

        syn_null = conn.execute(
            "SELECT synapse_id, lemma FROM synapse WHERE document_id = ?"
            " AND (canonical_id IS NULL OR canonical_id = '')", (document_id,)).fetchall()
        for r in syn_null:
            cid = make_id(lang, r["lemma"] or "pred", "verb")
            if not dry_run:
                conn.execute("UPDATE synapse SET canonical_id = ? WHERE synapse_id = ?",
                             (cid, r["synapse_id"]))
            n_syn += 1

        np_null = conn.execute(
            "SELECT noun_phrase_id, head_lemma FROM noun_phrase WHERE document_id = ?"
            " AND (canonical_id IS NULL OR canonical_id = '')", (document_id,)).fetchall()
        for r in np_null:
            cid = make_id(lang, r["head_lemma"] or "np", "noun")
            if not dry_run:
                conn.execute(
                    "UPDATE noun_phrase SET canonical_id = ? WHERE noun_phrase_id = ?",
                    (cid, r["noun_phrase_id"]))
            n_np += 1

        # entities are document-scoped through aliases; assign any still-null entity this
        # document uses (an entity may serve several documents — fill-only makes that safe)
        ent_null = conn.execute(
            "SELECT DISTINCT e.entity_id, e.canonical_label FROM entity e"
            " JOIN entity_alias a ON a.entity_id = e.entity_id"
            " WHERE a.scope_document_id = ?"
            " AND (e.canonical_id IS NULL OR e.canonical_id = '')",
            (document_id,)).fetchall()
        for r in ent_null:
            cid = make_id(lang, r["canonical_label"] or "entity", "entity")
            if not dry_run:
                conn.execute("UPDATE entity SET canonical_id = ? WHERE entity_id = ?",
                             (cid, r["entity_id"]))
            n_ent += 1

        print(f"\n  --- assigned ---")
        print(f"    synapse      : {n_syn} provisional IDs")
        print(f"    noun_phrase  : {n_np} provisional IDs")
        print(f"    entity       : {n_ent} provisional IDs")

        if dry_run:
            print(f"\n  DRY RUN — nothing written.")
            return 0
        conn.commit()

        # --- read back: NOTHING without an ID, every ID five fields -----------
        # Scope: entity assignment is per-document (JOIN via this doc's aliases), so the
        # check must be scoped the same way. The first version checked ALL entities
        # globally while assigning per-document — every doc but the last reported rows
        # "still without an ID" that belonged to OTHER documents not yet processed.
        problems = []
        for table in ("synapse", "noun_phrase", "entity"):
            if table == "entity":
                base = (" FROM entity e JOIN entity_alias a"
                        " ON a.entity_id = e.entity_id"
                        " WHERE a.scope_document_id = ?")
                args = (document_id,)
            else:
                base = f" FROM {table} WHERE document_id = ?"
                args = (document_id,)
            nulls = conn.execute(
                "SELECT count(*)" + base
                + " AND (e.canonical_id IS NULL OR e.canonical_id = '')"
                if table == "entity" else
                "SELECT count(*)" + base
                + " AND (canonical_id IS NULL OR canonical_id = '')",
                args).fetchone()[0]
            if nulls:
                problems.append(f"{table}: {nulls} rows still without an ID")
            bad = []
            rows = conn.execute(
                "SELECT canonical_id" + base.replace(
                    "e.canonical_id", "canonical_id").replace(
                    "SELECT count(*) ", "SELECT canonical_id ") if False else
                ("SELECT DISTINCT e.canonical_id" + base if table == "entity"
                 else "SELECT canonical_id" + base),
                args).fetchall()
            for r in rows:
                cid = r[0]
                if cid and not ID_RE.match(cid):
                    bad.append(cid)
                elif cid and not cid.startswith(lang + "."):
                    bad.append(cid)
            if bad:
                problems.append(f"{table}: {len(bad)} IDs fail the grammar, e.g. "
                                f"{bad[0]!r}")

        print(f"\n  --- accounting ---")
        if problems:
            print(_safe(f"    VIOLATIONS ({len(problems)}):"))
            for p in problems:
                print(_safe(f"      - {p}"))
            print(_safe("\n  RESULT: FAIL — every node must carry a legal ID."))
            return 3

        samples = conn.execute(
            "SELECT canonical_id FROM synapse WHERE document_id = ?"
            " LIMIT 2", (document_id,)).fetchall()
        for s in samples:
            print(f"    ok   sample synapse ID: {s[0]}")
        print(f"    ok   zero NULLs; every ID is 5-field {lang}.*.*.*.provisional")
        print(f"\n  RESULT: PASS")
        return 0
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--document", required=True)
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    return run(args.document, Path(args.db), args.dry_run)


if __name__ == "__main__":
    sys.exit(main())