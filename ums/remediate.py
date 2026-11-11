"""Wipe stages 03/04/03.5 data for every document, so they rebuild cleanly.

Why a full wipe: the old stage-03 writer never deleted entity rows (it deleted only aliases),
so every re-run orphaned a full set — and 13 pronoun-entities plus their 16 downstream
anchors poisoned stage 03.5 and stage 04 (FX4 anti-oracle). Rebuilding all three stages from
scratch after the writer fixes is the only way the ledger tells the truth.

Keeps: document, and the sentence/paragraph/document/clause spans (stage 02's frozen
coordinate space — never touched).
"""
import sqlite3
import sys
from pathlib import Path

DB = Path(__file__).resolve().parent / "db" / "ums.db"

c = sqlite3.connect(str(DB))
c.execute("PRAGMA foreign_keys = ON")

docs = c.execute("SELECT document_id, source_name FROM document ORDER BY source_name").fetchall()
print(f"  documents: {len(docs)}")

for doc_id, name in docs:
    # stage 04 artifacts (delete children first)
    c.execute("DELETE FROM fused_phrase_modifier WHERE fused_phrase_id IN"
              " (SELECT fused_phrase_id FROM fused_phrase WHERE document_id = ?)", (doc_id,))
    c.execute("DELETE FROM fused_phrase WHERE document_id = ?", (doc_id,))
    c.execute("DELETE FROM predication_argument WHERE predication_id IN"
              " (SELECT p.predication_id FROM predication p JOIN source_span s"
              "  ON s.span_id = p.span_id WHERE s.document_id = ?)", (doc_id,))
    c.execute("DELETE FROM predication WHERE predication_id IN"
              " (SELECT p.predication_id FROM predication p JOIN source_span s"
              "  ON s.span_id = p.span_id WHERE s.document_id = ?)", (doc_id,))
    c.execute("DELETE FROM predicate_occurrence WHERE span_id IN"
              " (SELECT span_id FROM source_span WHERE document_id = ?)", (doc_id,))

    # stage 03.5 artifacts
    c.execute("DELETE FROM resolution_evidence WHERE reference_id IN"
              " (SELECT reference_id FROM reference WHERE mention_id IN"
              "  (SELECT mention_id FROM mention WHERE span_id IN"
              "   (SELECT span_id FROM source_span WHERE document_id = ?)))", (doc_id,))
    c.execute("DELETE FROM reference_candidate WHERE reference_id IN"
              " (SELECT reference_id FROM reference WHERE mention_id IN"
              "  (SELECT mention_id FROM mention WHERE span_id IN"
              "   (SELECT span_id FROM source_span WHERE document_id = ?)))", (doc_id,))
    c.execute("DELETE FROM reference WHERE mention_id IN"
              " (SELECT mention_id FROM mention WHERE span_id IN"
              "  (SELECT span_id FROM source_span WHERE document_id = ?))", (doc_id,))
    c.execute("DELETE FROM mention_resolution WHERE mention_id IN"
              " (SELECT mention_id FROM mention WHERE span_id IN"
              "  (SELECT span_id FROM source_span WHERE document_id = ?))", (doc_id,))

    # stage 03 artifacts
    c.execute("DELETE FROM entity_alias WHERE scope_document_id = ?", (doc_id,))
    c.execute("DELETE FROM mention WHERE span_id IN"
              " (SELECT span_id FROM source_span WHERE document_id = ?)", (doc_id,))

    # derived spans (mention/predicate kinds) — recomputed by stages 03/04
    c.execute("DELETE FROM source_span WHERE document_id = ?"
              " AND span_kind IN ('mention', 'predicate')", (doc_id,))

    # entities for this doc (linked only through its aliases; capture ids first via a
    # temp pass — after alias deletion we cannot join, so delete by the pre-captured set)
    # (handled above by capturing before alias delete? no — do it properly:)
print("  (entities wiped in second pass by run)")
c.commit()

# second pass: any entity with no alias at all is now an orphan from these docs
c.execute("DELETE FROM entity WHERE entity_id NOT IN"
          " (SELECT DISTINCT entity_id FROM entity_alias)")
c.commit()

left = {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        for t in ("entity", "entity_alias", "mention", "predication",
                  "predicate_occurrence", "fused_phrase", "reference",
                  "mention_resolution")}
print("  after wipe:", left)
if any(left.values()):
    print("  WARN: residual rows remain")
    sys.exit(1)
print("  wipe complete — stages 03/04/03.5 clean")
c.close()