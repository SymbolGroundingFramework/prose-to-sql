# ums — the unified meaning store

A rebuilt pipeline that turns prose into a queryable ledger of predications. This directory
holds the **schema and vocabulary foundation**: the database contract every later stage writes
against. It is built and verified. Nothing here calls an LLM.

## Run it

```bash
py run_all.py
```

One command rebuilds the database from the documents and verifies it. Six steps, each with a
measured pass/fail. Exit 0 only when all six pass.

| step | script | what it proves |
|---|---|---|
| 01 | `extract_ddl.py` | the DDL can be read out of `SCHEMA.md` without hand-transcription |
| 02 | `build_schema.py` | 56 application tables build cleanly, foreign keys intact |
| 03 | `seed_schema.py` | 142 closed-vocabulary values seed, no dangling references |
| 04 | `verify_seed.py` | the new database reproduces the running system's vocabularies |
| 05 | `audit_doc.py` | 18 countable claims in the document agree with the database |
| 06 | `check_coverage.py` | every table in the database is documented |

## The design stance this directory encodes

**Python counts; the LLM reads.** Python does the mechanical work — segmentation, offsets,
foreign keys, row counts, validation. It reports *structure* as evidence. It never concludes a
*meaning* from structure. Every question whose answer requires knowing the language belongs to
the LLM, choosing among closed vocabularies it may not extend.

That is why this directory contains no grammar rules. There is no list mapping dependency labels
to thematic roles, because "the subject is the agent" is a language judgment, not a structural
fact — "the stove is hot" has a subject and no agent. The roles are locked to fifteen names; the
model picks among them. Python's job is to make sure the name it picks is one of the fifteen.

## What is here

```
ums/
  run_all.py          — run steps 01-06 in order
  extract_ddl.py      — pull the SQL out of SCHEMA.md
  build_schema.py     — execute it against a fresh database
  seed_schema.py      — fill the closed vocabularies
  verify_seed.py      — new db vs running db, table by table
  audit_doc.py        — document claims vs database facts
  check_coverage.py   — every table documented?
  diag_schema.py      — execute statement by statement when something fails
  db/
    schema_source.sql — the extracted DDL (generated; do not edit by hand)
    ums.db            — the built database (generated)
  fixtures/           — text fixtures for later stages
```

**Everything under `db/` is generated.** Edit `big_picture_docs/SCHEMA.md`, then re-run.

## Defects found and corrected in the documents

The document was the authority, and it disagreed with the running system in five places. Each
was measured before being changed; each change is a correction, not a preference.

1. **`completion_status_type`** — `SCHEMA.md` said "4" values but listed 3
   (`complete|partial|unknown`). The running database has 4 different ones:
   `complete|unfinished|repaired|unbounded`. `partial` and `unknown` do not exist. Fixed.
2. **`stratum_type`** — `SCHEMA.md` said `discourse|document|utterance`. The running database
   has `packaging|discourse|world`. Fixed, and `work` added as a fourth (see 3).
3. **`work` stratum** — `group_kind_type` carries stratum `work` for group kind `series`, but
   no `stratum_type` row named it. A dangling reference in the running system. Seeded in the
   new database so every group kind's stratum resolves. This is the one *intended* difference
   from the reference, and `verify_seed.py` reports it as INTENDED rather than drift.
4. **Anchor-key tables** — `SCHEMA.md` called `fused_phrase` and `fused_phrase_modifier`
   "SPECIFIED, NOT BUILT." Both are now built with their foreign keys intact. The document's
   own count note was rewritten to distinguish the two databases (`output/corpus.db` has 54
   application tables; `ums/db/ums.db` has 56).
5. **Truncated index** — the document's final `CREATE UNIQUE INDEX` spans three lines; a naive
   extractor drops the `ON ... WHERE` tail. `extract_ddl.py` tracks statement state rather than
   parenthesis depth so multi-line statements survive. This was an extractor defect, not a
   document defect.

## Still open — for the owner, not to be silently decided

- **Q4 in `SCHEMA.md`: empty tables.** `evidence`, `mention_resolution`, `term`,
  `validation_issue` are declared and empty. An empty table in a ledger that claims to be
  lossless invites the reader to assume coverage it does not have. Populate, drop, or document
  as reserved — a decision, not a default.
- **The doc carries 57 distinct `CREATE TABLE` names; the database has 56.** The extra one is
  `sqlite_sequence`, which the document shows because it appears in the extraction of the live
  database, but which SQLite creates itself and refuses an explicit `CREATE`. Not a defect —
  but the document would read better saying so at the table, not only in a footnote.
