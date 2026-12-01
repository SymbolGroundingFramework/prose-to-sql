# prose-to-sql

**Free prose in. Normalised SQL out.**

Part of the [Symbol Grounding Framework](https://github.com/SymbolGroundingFramework). This repository is the **document intake** to the UMS — the Unified Meaning Substrate, a ledger in third normal form that is canonical for interpretation records rather than for facts. A second intake reads tabular sources into the same record type.

> **[Quickstart](QUICKSTART.md)** — build the container, freeze a document, compile it into claims. The first half needs no credentials.

This is a compiler. It takes documents that make claims — essays, transcripts, white papers, articles — and turns them into a relational container whose smallest correctable unit is one **claim**, not one sentence and not one paragraph. The output shape is called the **UMS**.

The reason is narrow and worth stating plainly: a sentence can hold several claims and only one truth value, so when the record is wrong it cannot say which part failed. A correction has to rewrite the sentence. If the unit is the claim, a correction changes one row and leaves the rest intact.

## What it produces

One claim becomes:

- a **predicate** at the hub, with a sense
- **participants** on spokes, in a closed set of fifteen roles
- **dimensions** on the rim — voice, aspect, mood, tense, number, modality, polarity, force
- the **source span** beneath, so a reviewer can check it

That is a claim row plus one row per spoke, joined by a foreign key. Third normal form, and the reason for third normal form: the claim key is what distinguishes two readings that share every role row. Without it, five rows can be read two ways and the store cannot choose.

## The pipeline

| Stage | Module |
|---|---|
| Normalise markup | `ums/normalize_markup.py` |
| Strip rhetorical filler, preserve hedges | `ums/defluffer.py` |
| Extract predications | `ums/predication_extract.py` |
| Resolve entities and aliases | `ums/entity_alias_map.py`, `ums/reference_resolve.py` |
| Map relations between claims | `ums/relation_map.py` |
| Build claims | `ums/synapse_builder.py` |
| Compose groups of claims | `ums/compose.py` |
| Materialise the SQL container | `ums/materialize_sqlite.py` |
| Verify by reconstructing prose | `ums/rehydrate.py`, `ums/round_trip.py` |
| Gate against the specification | `ums/spec_gate.py` |

Orchestration is `ums/run_pipeline.py`; schema creation is `ums/init_db.py`.

**What it refuses to do** matters as much as what it does. Hedges survive: "the CEO allegedly embezzled funds" must not become "the CEO embezzled funds," and if the round-trip cannot rebuild the hedge from the stored claim, the extraction is rejected rather than stored. A record that cannot rebuild what the source said has not captured it.

## Verification, not assertion

Two independent checks, both runnable:

- **Round-trip** — reconstruct prose from the stored claims with a model that never saw the source, then compare at the level of claims, roles and modality.
- **Spec gate** — check the produced container against the published schema contract.

Fixtures `ums/fixtures/FX1`–`FX9` are the regression set; they cover nested attribution, pronoun without antecedent, passive with known subject, stance modifiers, markup-heavy text, and a five-paragraph document.

## Status — measured, not claimed (2026-10-31)

| Metric | Value |
|---|---|
| Fixture documents compiling end-to-end | **10 / 10 PASS** |
| Mean round-trip composite | **0.9943** (baseline 0.8760); six documents at a perfect 1.0 |
| Round-trip criticals / missing surfaces | **0 / 0** across the corpus |
| Torture corpus (249 sentences, 416 claims) | **0.9782 PASS** — meaning 1.0, order 1.0 |
| Stage gates firing in full runs | **0** (was 5 per run before the D1–D44 defect campaign) |
| Repeated-run stability | **36 / 36 runs pass** |
| Ledger law | FK 0 · dangling gaps 0 · every document-space span slices the frozen source exactly |
| Prose + tabular in one ledger | **719 prose hubs beside 72 tabular hubs**, one query |

Composite weights are engineering proxies, not calibrated to human judgement — treat them as within-system comparatives. One instrument remains honestly *unchecked* (`stance_promoted`: no output-side detector yet; never faked green). The rest is specified-but-unbuilt: 23 of the 60 tables are declared and empty, and third normal form is intended by design rather than certified by a functional-dependency audit. `ums/README.md` lists both.

## Design laws

- **A hole is legal; a guess is a defect.** `LEGAL_GAP`, unresolved pronouns and declared loss are correct output.
- **Fifteen roles, closed.** A sixteenth is a federation failure, not a feature.
- **Ordinals are identity; character offsets are provenance.** Never keys, never model-produced.
- **Predication-centric.** A prose sentence and a transactional row compile to the same hub; an edge is not a predication.
- **No hard-coded language content in Python** — Universal Dependencies structure and closed vocabularies only.
- **Source and target language are separate settings;** acceptance for a target is ledger equivalence, not surface overlap.

## Documentation

- **[QUICKSTART.md](QUICKSTART.md)** — from a clone to a claim in a table
- **[big_picture_docs/SCHEMA.md](big_picture_docs/SCHEMA.md)** — the DDL this build reads; the schema authority
- **[big_picture_docs/PIPELINE.md](big_picture_docs/PIPELINE.md)** — the step contract, and what the spec gate checks
- **[Language-neutral specification](LANGNEUTRAL_SPEC.md)** — the contract, independent of this implementation
- **[ums/README.md](ums/README.md)** — what each stage is and why it is shaped that way
- **[UMS Core 0.2 Schema](schema/UMS_Core_0_2_Schema_White_Paper.md)** — design background, 8 October 2026; predates the current schema (45 tables / 237 columns against today's 60 / 416), so read it for the reasoning, not the DDL
- **[Claim-centred workflow](schema/SGF_UMS_Claim_Centered_Workflow_White_Paper.md)** — how claims move through the design, same date and same caveat

## Relationship to SGF

The UMS is the storage layer of **[the Symbol Grounding Framework](https://github.com/SymbolGroundingFramework/sgf)** — the book *THE SYNAPSE* argues why the predication is the atom. This repository is the implementation of that argument for prose.

## Licence and credentials

Apache 2.0 — see [LICENSE](LICENSE). The architecture itself is public domain.

Credentials are never in this repository. `llm_wrapper.py` reads the API key from `OPENROUTER_KEY` / `OPENROUTER_API_KEY` in the environment, then `MERCURY_KEY`, then — on Windows — a registry entry. If none is present it fails rather than improvising.
