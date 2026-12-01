# ums — the unified meaning store

The pipeline. It turns prose into a queryable ledger of predications: one row per claim, a
hub with its verb dimensions, spokes in the closed fifteen roles, and provenance down to the
source span. Every stage after the first writes JSONL that the next stage reads; the ledger
itself is SQLite and is written by one script only.

Start with `../QUICKSTART.md` — it is the shortest path to a claim in a table. This file is
the map of what is here and why it is shaped this way.

## Run it

```powershell
py init_db.py                              # once: build + seed from ../big_picture_docs/SCHEMA.md
py ingest_document.py --in fixtures/FX1_recipe.txt
py run_pipeline.py                         # every stage, in spec order, for every frozen document
py inspect_corpus.py                       # read-only report of the whole ledger
```

`run_pipeline.py` discovers documents **from the ledger**, so a document must be ingested
before the orchestrator can act on it. Its argument order is the spec's stage order, and
`--through <stage>` stops after one step.

| stage | script | what it does |
|---|---|---|
| 01 | `init_db.py` | reads the DDL out of `SCHEMA.md`, builds and seeds; idempotent, repairs in place |
| 01.5 | `normalize_markup.py` | strips mechanical markup before the freeze (operator step, not orchestrated) |
| 02 | `ingest_document.py` | freezes the source: hash, document row, paragraphs/sentences/clauses as spans |
| 02.5 | `defluffer.py` | drops presentation only; every decision recorded with its decider |
| 03 | `entity_alias_map.py` | mentions → entity candidates, aliases, anchor keys |
| 03.5 | `reference_resolve.py` | pronouns: RESOLVED / AMBIGUOUS / UNRESOLVED (the last two become gaps) |
| 04 | `predication_extract.py` | bursts text into claims: verb dimensions, clause nesting |
| 05 | `compose.py` | groups (C15) and typed links |
| 06 | `synapse_builder.py` | hub-and-spoke Synapses: fifteen roles, stance, dimensions |
| 07 | `validate_pipeline.py` | structural guards that run **before** anything is committed |
| 08 | `materialize_sqlite.py` | the only writer; validated JSONL → SQLite, bound parameters |
| 08.5 | `canonical_ground.py` | a canonical ID on every node (provisional; dictionary lookup upgrades) |
| 09 | `inspect_corpus.py` | read-only query and report |
| 10 | `rehydrate.py` | ledger → prose, reading the ledger only, never the source |
| 13 | `relation_map.py` | read-only classification of how claims connect |
| RT | `round_trip.py` | rehydrated vs frozen source; exit 4 is a finding, not a failure |

Also here: the tabular-lane T-series (`t01_describe` … `t06_roundtrip`), `spec_gate.py` (the
hot-spec gate: `read`, `guard`, `check`, `audit`), and the instruments — `verify_ingest.py`,
`verify_seed.py`, `check_variance.py`, `check_ablation.py`, `check_coverage.py`,
`check_ledger_equiv.py`, plus `measure_*.py`.

Generated and never committed: `out/` (stage artifacts, run manifest) and `db/` (the ledger
and its backups). Both are rebuilt by the commands above.

## The design stance this directory encodes

**Python counts; the LLM reads.** Python does the mechanical work — segmentation, offsets,
foreign keys, row counts, validation — and reports *structure* as evidence. It never
concludes a *meaning* from structure. Every question whose answer requires knowing the
language belongs to the model, choosing among closed vocabularies it may not extend.

That is why this directory contains no grammar rules. There is no list mapping dependency
labels to thematic roles, because "the subject is the agent" is a language judgment, not a
structural fact — *the stove is hot* has a subject and no agent. The roles are locked to
fifteen names; the model picks among them; Python's job is to make sure the name it picks is
one of the fifteen.

Two consequences worth stating, because they explain most of the code:

- **A hole is legal; a guess is a defect.** `LEGAL_GAP`, an unresolved pronoun, a declared
  absence and a skipped decision are correct output. Stages refuse rather than fabricate, and
  the refusal is recorded.
- **Ordinals are identity; character offsets are provenance.** A predication is identified by
  its position in the document, never by a character range — offsets shift under re-encoding,
  and a model asked to count characters returns confident wrong answers.

## Declared but not written

The ledger has 60 application tables; the pipeline populates 37. The rest are declared and
empty — `claim`, `semantic_object`, `evidence`, `claim_evidence`, `dictionary_*`, `scope_*`,
`quantifier_binding`, `mention_resolution`, `reference_candidate`, `reference_resolution`,
`resolution_evidence`, `predication_argument`, `validation_issue`, `term`,
`source_alignment`, `assertion_context`, `context_content`, `definition_support`,
`dictionary_reconciliation`.

The live claim unit is `synapse`; `claim` is the index the schema reserves for a later
consolidation. An empty table in a ledger that claims to be lossless invites the reader to
assume coverage it does not have — so populate it, drop it, or document it as reserved. That
is a decision for the owner, not a default for a coder.

## Corrections made to the documents

The document is the authority, so where it disagreed with the running system the
disagreement was measured and recorded rather than silently followed. `init_db.py`'s header
carries the detail; in short: `completion_status_type` had a wrong value set, `stratum_type`
was missing the `work` stratum that `group_kind_type` referenced, `fused_phrase` and
`fused_phrase_modifier` were labelled "SPECIFIED, NOT BUILT" but are now built, and the
document's final `CREATE UNIQUE INDEX` spans three lines in a way a naive extractor
truncates — which is why the extractor tracks statement state rather than parenthesis depth.

## Superseded

`superseded/` holds the earlier three-way split of stage 01 (`extract_ddl.py`,
`build_schema.py`, `seed_schema.py`). `init_db.py` does all three jobs in one script because
the spec says "a single schema script," and the split produced a real defect: a database that
could be built but not seeded, with nothing forcing the two questions to agree. The old
scripts remain only because `verify_seed.py` compares against them.
