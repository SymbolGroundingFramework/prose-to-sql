# prose-to-sql

**Free prose in. Normalised SQL out.**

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

## Documentation

- **[UMS Core 0.2 Schema](schema/UMS_Core_0_2_Schema_White_Paper.md)** — what the container is
- **[Claim-centred workflow](schema/SGF_UMS_Claim_Centered_Workflow_White_Paper.md)** — how claims move through it
- **[Language-neutral specification](LANGNEUTRAL_SPEC.md)** — the contract, independent of this implementation
- **[ums/README.md](ums/README.md)** — how to run it

## Relationship to SGF

The UMS is the storage layer of **[the Symbol Grounding Framework](https://github.com/SymbolGroundingFramework/sgf)** — the book *THE SYNAPSE* argues why the predication is the atom. This repository is the implementation of that argument for prose.

## Licence and credentials

Apache 2.0 — see [LICENSE](LICENSE). The architecture itself is public domain.

Credentials are never in this repository. `llm_wrapper.py` reads the API key from `OPENROUTER_KEY` / `OPENROUTER_API_KEY` in the environment, then `MERCURY_KEY`, then — on Windows — a registry entry. If none is present it fails rather than improvising.
