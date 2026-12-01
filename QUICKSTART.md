# Quickstart

From a clone to a queryable ledger of claims.

Two tracks. **Track A** needs no credentials and takes about a minute — it builds the
container and freezes a document. **Track B** compiles that document into claims and scores
the round-trip, and it needs an OpenRouter key because the linguistic stages ask a model.

Run everything from the repository root.

## 0. Install

Python 3.12, plus two packages and one spaCy model:

```powershell
py -3.12 -m pip install -r requirements.txt
py -3.12 -m spacy download en_core_web_sm
```

On macOS or Linux substitute `python3.12` for `py -3.12`. The code is pure Python and runs
on all three; the LLM key lookup has an extra Windows registry path that is skipped
elsewhere.

Two facts that save time later:

- **The DDL is read out of `big_picture_docs/SCHEMA.md` on every run.** `init_db.py` keeps no
  copy of the schema. Change the document, not the code — a hand-edited script would only
  match the document by coincidence.
- Everything a run produces goes to `ums/out/` (stage artifacts) and `ums/db/ums.db` (the
  ledger). Both are gitignored and regenerable; neither is source.

## Track A — build the container (no key)

```powershell
py -3.12 ums/init_db.py
```

Expect `RESULT: PASS`, with:

```
sql blocks      : 8
CREATE TABLE    : 60
CREATE INDEX    : 11
ok   foreign-key check clean
ok   all 15 closed vocabularies at expected counts (160 values total)
```

That is the UMS: 60 application tables, the closed vocabularies seeded, foreign keys intact.
The table count is checked against the document rather than a constant, so a divergent
document fails here instead of surfacing three stages later.

Re-running is safe — it inspects, repairs missing tables in place, and never deletes the
ledger as a side effect. `--dry-run` reports what it would do and changes nothing;
`--force` backs the file up first.

Look at the one vocabulary everything else obeys — the fifteen roles, closed:

```powershell
py -3.12 -c "import sqlite3;[print(r[0]) for r in sqlite3.connect('ums/db/ums.db').execute('select role_code from semantic_role_type order by 1')]"
```

Now freeze a document. This is the provenance layer: the source becomes immutable text with
addressable spans, and every later row cites one of them.

```powershell
py -3.12 ums/ingest_document.py --in ums/fixtures/FX1_recipe.txt
```

Expect 17 spans (1 paragraph, 13 sentences, 2 clauses) and three invariants:

```
ok  every span in bounds and its surface_text matches its offsets
ok  every sentence nests inside its paragraph
ok  no uncovered text — every character is citable
```

The command prints a `document_id`. You will pass it to stages in Track B if you run them
individually rather than through the orchestrator.

## Track B — compile it into claims (needs a key)

Credentials are read from the environment — `OPENROUTER_KEY` (or `OPENROUTER_API_KEY`, or
`MERCURY_KEY`) — and never from a file in this repository. Nothing is improvised if they are
missing: the stages refuse and say so.

```powershell
$env:OPENROUTER_KEY = "sk-or-..."
py -3.12 ums/ingest_document.py --in ums/fixtures/FX3_nested_attribution.txt
py -3.12 ums/run_pipeline.py
```

**Ingest first, every time.** The orchestrator discovers documents *from the ledger*, not
from the fixtures directory. Against a fresh database it reports `documents: 0` and exits 0
having compiled nothing — a green run that did nothing, which is worth knowing before you
wonder why the tables are empty.

`run_pipeline.py` runs the stages in spec order and writes `ums/out/run_manifest.json` with
each stage's exit code and timing. Exit `4` is a *finding*, not a crash: the round-trip
discovered meaning loss, recorded it, and completed. Exit `1`/`2` stops the chain; exit `3`
is validation-gated.

Then look at what you have:

```powershell
py -3.12 ums/inspect_corpus.py
```

Read-only, whole ledger. Per document it prints claims, spokes, noun phrases, declared gaps,
groups, links, the role histogram and the assertion histogram.

## What a compiled document looks like

`FX3_nested_attribution.txt` is one paragraph about a plant closure, and it is the shortest
honest demonstration of why this exists. Eighteen claims; here are six of them:

| predicate | status | nested under | spokes |
|---|---|---|---|
| `said` | asserted | — | AGENT=Bob · THEME=the plant |
| `closing` | **reported** | said | EXPERIENCER=Bob · PATIENT=the plant |
| `asked` | asserted | — | AGENT=the council · PATIENT=the plant |
| `reopen` | **questioned** | asked | PATIENT=the plant |
| `denied` | asserted | — | EXPERIENCER=the plant manager · PATIENT=the plant |
| `closing` | **denied** | denied | EXPERIENCER=the plant manager · PATIENT=the plant |

The same words — *the plant was closing* — appear three times with three different statuses,
each pointing at the claim that framed it. A graph edge
`plant — closing → true` could hold only one of those, and would silently promote the other
two. That is the whole argument for the claim being the unit: the status and the parent are
stored, not inferred at read time.

Individual rows can be noisy — you will see repeated spokes on nested children, and a
two-word phrase occasionally bound as a participant. The whole-document round-trip score is
the measure that matters; it compares the rehydrated prose against the frozen source and
counts claims, roles and modality, not string overlap.

## Verify it isn't lying

Two independent checks, both runnable:

```powershell
py -3.12 ums/spec_gate.py read      # record that you read the spec
py -3.12 ums/spec_gate.py audit     # every script authorized by the spec's script list
py -3.12 ums/round_trip.py --document <document_id>
```

The gate is deliberately mechanical: it checks a hash of `big_picture_docs/PIPELINE.md`, a
25-minute freshness window, and whether the file you are changing is on the spec's script
list. It cannot be argued with, which is the point.

The round-trip reads the ledger **only** — never the source — rebuilds prose, and compares.
`round_trip.py` exits 4 when it found loss, which is the product working.

## Gotchas

- **`run_all.py` is not the quickstart.** It self-checks stage 01 against a live reference
  database (`output/corpus.db`) that is not shipped with this repository, so two of its four
  steps cannot pass on a fresh clone — and `audit_doc.py` still carries two claims that the
  current build contradicts. Use the tracks above.
- **No key?** Stages 02.5 onward refuse rather than stub. `--stub` exists on several stages
  and records the opposite of a judgment: a mechanical ledger with predicate `(stub)` and no
  spokes. It proves the plumbing, not the meaning.
- **FX2 / FX2b are markup fixtures.** Their normalized copies are produced by
  `normalize_markup.py` into `ums/out/` and are not committed; without that pre-step they
  ingest as raw markup and will not reproduce the documented numbers.
- **23 of the 60 tables are declared and empty** — `claim`, `semantic_object`, `evidence`,
  `dictionary_*`, `scope_*`. The live claim unit is `synapse`. `select count(*) from claim`
  returning 0 is a gap in coverage, not a broken build.
- **Grounding is optional.** Without `C:\synapedia` the canonical IDs stay provisional
  (`en.repair.repair.verb.provisional`). That is a declared capability gap, not a failure.
- **`--lang` / translation is parked.** English is the supported source language today;
  the ledger-equivalence instrument exists, the promise of fluent target prose does not.
