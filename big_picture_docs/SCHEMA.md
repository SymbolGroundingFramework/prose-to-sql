# SGF — 3NF Schema (DDL + explanation)

*This file carries the canonical `CREATE TABLE` statements for every table in the UMS ledger.*

> **Authority — read this before trusting any line in this file.**
>
> **This document governs.** `PIPELINE.md` prescribes the shape the data must have; this document gives the `CREATE TABLE` statements that implement it. Where the two disagree, **that disagreement is a defect in one of them** and must be resolved before coding continues — not deferred, and not resolved by preferring whichever is more convenient.
>
> **The old code is not the source of truth.** Earlier revisions of this file were auto-extracted from `code/init_db.py` and carried the note "the source of truth" above the DDL. That was wrong and is withdrawn. The old system did not work and is being replaced; it cannot be the standard for its own replacement. Where this DDL and the old code differ, **this DDL is right and the old code is the failure being corrected.** The four defects the old schema shipped — nine seeded `synapse_kind` values with two producers, `entity_alias` at 1:1, a mostly-NULL `entity_type`, and optional canonical IDs — are listed in `PIPELINE.md` under "What the old system's schema got wrong, so the new DDL does not repeat it." Do not port them.
>
> **Two lanes read this schema.** The prose lane compiles documents; the tabular lane compiles rows from upstream transactional systems. See `big_picture_docs/TABULAR_INTAKE.md` for the second lane's requirements. **A schema change proposed for one lane must be checked against the other** — a column added for prose reasons can break the tabular intake without anything failing.

---

## FOR THE PEER REVIEWER — read this first

**What this system does:** compiles prose into a normalized 3NF SQLite ledger of
*predications* (the Synapse: predicate hub + role-bearing participant spokes),
then rehydrates the ledger back to prose and compares the output to the input to
detect **loss of meaning**. SQLite is canonical; Neo4j/RDF exports are declared-
lossy projections.

**What we want from review:** we are an outside architect's freshest eyes on
three genuine difficulties we are stuck on. They are framed as questions in
**Open questions for review** at the bottom. Everything else is context you need
to answer those. We are not asking you to review every column — we are asking
you to pressure-test the *shape* where we suspect it may be wrong.

**The three difficulties (summary):**
1. **Verb dimensions live as COLUMNS on `synapse`**, but the architecture spec
   suggests a `SynapseQualifier(type,value)` table. Which is right at our scale?
2. **Staging tables (`predication`, `predicate_occurrence`, `predication_argument`)
   are transient** — they materialize onto live tables. Is that a clean 2-tier
   design, or a smell that some data has no real home?
3. **Provenance is char offsets into a frozen source**, and we enrich features
   with a *second parser* (Stanza) keyed by offset. Does that hold up, or are we
   papering over a tokenization mismatch?

---

## Relationships (ER sketch)

```text
document ──< source_span (document|paragraph|sentence|clause|mention|...)
    │              ▲ provenance (span_id) points back here for EVERY record
    │              │
    ├──< mention ──┘  (entity reference span; grammatical_json)
    │       │
    │       └──< mention_resolution (pronoun -> entity; coref)
    │
    ├──< predication (staging; parent_predication_id = nesting)      ┐ stage 04
    │       ├──< predicate_occurrence (verb identity — D1 staging)    │ STAGING
    │       └──< predication_argument (candidate roles — D2 staging)  ┘ transient
    │
    ├──< synapse  ◄══ THE HUB (1:1 with predication) ══  verb dims as columns
    │       │              + assertion_status + illocution + provenance
    │       ├──< synapse_participant ──> noun_phrase (or entity/term/literal)
    │       │        (role_code: closed 15;  POINT join)
    │       └──< (self) parent_synapse_id = mirror of NESTED_IN
    │
    ├──< noun_phrase ──> entity (resolved_entity_id; may be NULL = gap)
    │        (participant node: determiner, quantifier, degree, attachment,
    │         temporal_relation, location_path, comparative_base)
    │
    ├──< synapse_group ──< group_member ──> (synapse | group)   CONTAIN join
    │
    └──< semantic_link ──> (synapse | synapse_group)             LINK join
             (NESTED_IN | CAUSES | PRECEDES | SUPPORTS | ... ; family = 8 kinds)

entity ──< entity_alias (surface -> entity)
term   (grounded lemma; canonical_id; dictionary lookup)
```

**The three joins, and only three:**
- **POINT** — `synapse_participant` fills one role on one hub.
- **CONTAIN** — `synapse_group` + ordered `group_member` (bounded collection).
- **LINK** — `semantic_link` with a family: NEST / RELATE / LIFECYCLE.

**A role never expresses composition.** Nesting a proposition is the typed join
`NESTED_IN`, never a role slot — a proposition is a complete predication with its
own hub, spokes, stance, and source span.

---

## Design in one paragraph

The ledger is a **prose compiler** target: prose in -> a normalized 3NF
SQLite ledger of **predications** out, plus a rehydration flow back to prose
for lossless comparison. The atom is the **Synapse**: one predicate hub +
**role-bearing participant spokes** (the 15 closed thematic roles) + verb
qualifiers + provenance (char offsets into the frozen source) + typed links
to other Synapses. Every claim is independently addressable, sourced, and
revisable — never flattened into a sentence string, JSON blob, or triple.

**Three joins only:** POINT (a participant fills a role on one hub) ·
CONTAIN (`synapse_group` + ordered `group_member`) · LINK (`semantic_link`:
NEST / RELATE / LIFECYCLE families). A role never expresses composition;
nesting is the typed join `NESTED_IN`, never a role slot.

**Normalization:** one row per predication (hub), one row per role-bearing
spoke, one row per qualifier column, one row per source span, one row per
typed link, one row per containment member — all FK'd, never a blob.

## Tables

| table | rows | role in the model |
|---|---:|---|
| `assertion_status_type` | 8 | seed: asserted|reported|denied|conditional|commanded|questioned|hypothetical|quoted |
| `compile_run` | 0 | run bookkeeping (config, timing, token/cost) |
| `completion_status_type` | 4 | seed: complete|unfinished|repaired|unbounded |
| `document` | 0 | frozen source artifact (sha256, raw_text, language_code) |
| `entity` | 0 | document-local candidate identity (canonical_label, namespace, lifecycle) |
| `entity_alias` | 0 | surface form -> entity (normalized, scope) |
| `evidence` | 0 | provenance rows for support claims |
| `group_kind_type` | 19 | seed: the closed group kinds |
| `group_member` | 0 | containment member (ordinal, membership_reason) |
| `link_family_type` | 8 | seed: discourse|composition|causal|identity|part_whole|revision|temporal|spatial |
| `link_type` | 45 | seed: the closed typed-link vocabulary (incl. BEFORE/AFTER/CAUSES/NESTED_IN) |
| `member_kind_type` | 2 | seed: synapse|group |
| `mention` | 0 | an entity reference span in the source (grammatical features) |
| `mention_resolution` | 0 | pronoun/entity binding (coref) |
| `namespace` | 6 | seed: public|private|corpus|document|candidate|provisional |
| `noun_phrase` | 0 | **PARTICIPANT NODE** — surface, determiner, quantifier, degree, attachment, path |
| `predicate_kind_type` | 8 | seed: EVENT|STATE|PROPERTY|CLASSIFICATION|RELATION|COMMUNICATION|ATTITUDE|EXISTENCE |
| `predicate_occurrence` | 0 | stage-04 staging: the verb identity (D1: dims live on synapse) |
| `predication` | 0 | stage-04 staging: one predication occurrence (parent = nesting) |
| `predication_argument` | 0 | stage-04 staging: candidate role fillers (D2: resolved on synapse_participant) |
| `quantifier_kind_type` | 5 | seed: universal|existential|negative_polar|partitive|unknown |
| `semantic_link` | 0 | **LINK** — typed relation among Synapses/groups (NESTED_IN, CAUSES, PRECEDES, ...) |
| `semantic_role_type` | 15 | seed: the closed 15 thematic roles |
| `source_span` | 0 | provenance: char offsets, span_kind = document/paragraph/sentence/clause/mention/... |
| `sqlite_sequence` | 0 |  |
| `stratum_type` | 4 | seed: packaging|discourse|world|work |
| `synapse` | 0 | **THE HUB** — one predicate instance + ALL verb dimensions + stance + provenance FK |
| `synapse_group` | 0 | **CONTAIN** — bounded collection with one organizing reason |
| `synapse_kind_type` | 9 | seed: event|state|property|classification|relation|communication|attitude|existence|move |
| `synapse_participant` | 0 | **THE SPOKES** — role_code (closed 15) -> target (noun_phrase/entity/...) |
| `target_kind_type` | 9 | seed: noun_phrase|mention|entity|term|literal|synapse|group |
| `term` | 0 | grounded lemma with canonical_id (dictionary) |
| `validation_issue` | 0 | structural guard findings (H-rules) |

### The dictionary / grounding layer (7 tables)

Added when `canonical_ground.py` landed. These hold the two-phase ID assignment: an LLM assigns a sense-bearing provisional ID plus a definition, then the definition drives a Synapedia search.

| table | role in the model |
|---|---|
| `dictionary_namespace` | the scopes: PUBLIC (= Synapedia, read-only) and the private scopes (document, corpus, business, industry, catalog) |
| `dictionary_entry` | one grounded term: canonical_id, namespace, lifecycle_status |
| `dictionary_definition` | the sense-bearing gloss the LLM wrote; **this drives the search**, not the bare lemma |
| `dictionary_form` | surface forms attached to an entry (the lemma and its variants) |
| `dictionary_reconciliation` | provisional → official ID upgrade record; the audit trail for "which ID became which" |
| `definition_support` | evidence rows backing a definition's provenance |
| `namespace_seeded` | placeholder from the original seed script; retained so older DBs migrate cleanly |

### The reference / coreference layer (4 tables)

Added when `reference_resolver.py` landed. These hold pronoun and definite-description resolution as a first-class, auditable decision rather than a silent rewrite.

| table | role in the model |
|---|---|
| `reference` | a mention that needs resolving (pronoun, definite description) |
| `reference_candidate` | the possible antecedents found for a reference, with their scores |
| `reference_resolution` | the chosen binding: RESOLVED / AMBIGUOUS / UNRESOLVED |
| `resolution_evidence` | why the resolver chose or declined — the provenance trail for a coreference decision |

### The scope layer (3 tables)

Added for quantifier scope and negation scope. "Not every teacher read a book" and "Every teacher did not read a book" are different claims; these tables keep them apart.

| table | role in the model |
|---|---|
| `scope_node` | a scope-bearing constituent (quantifier, negator, modal) |
| `scope_operand` | what that constituent scopes over |
| `quantifier_binding` | the resolved binding of a quantifier to its restrictor and scope |

### The interpretation / claim layer (6 tables)

Added for stance, quotation context, and the interpretation gaps the pipeline records instead of guessing.

| table | role in the model |
|---|---|
| `interpretation` | an interpretive decision the pipeline made (sense choice, attachment choice), with its confidence |
| `interpretation_gap` | a legal gap: a place where the pipeline declined to decide, with the reason |
| `assertion_context` | who asserted this, in what frame (reported, quoted, denied) |
| `context_content` | what that context contains |
| `claim` | the claim-level record above the predication (the unit the evaluator scores) |
| `claim_evidence` | provenance rows for a claim |

### The lineage layer (3 tables)

Added for traceability — every stage artifact, its lineage edge, and its span mapping.

| table | role in the model |
|---|---|
| `source_selection` | which source spans a stage retained vs dropped, with the reason |
| `source_alignment` | how a derived text maps back to the frozen original's offsets |
| `semantic_object` | a generic typed object row for artifacts that are neither predication nor link |

### The core layer (24 tables)

The original model — the tables the pipeline is built around.

| table | role in the model |
|---|---|
| `assertion_status_type` | seed: asserted|reported|denied|conditional|commanded|questioned|hypothetical|quoted |
| `compile_run` | run bookkeeping (config, timing, token/cost) |
| `completion_status_type` | seed: complete|unfinished|repaired|unbounded |
| `document` | frozen source artifact (sha256, raw_text, language_code) |
| `entity` | document-local candidate identity (canonical_label, namespace, lifecycle) |
| `entity_alias` | surface form → entity (normalized, scope) |
| `evidence` | provenance rows for support claims |
| `group_kind_type` | seed: the closed group kinds |
| `group_member` | containment member (ordinal, membership_reason) |
| `link_family_type` | seed: discourse|composition|causal|identity|part_whole|revision|temporal|spatial |
| `link_type` | seed: the closed typed-link vocabulary (incl. BEFORE/AFTER/CAUSES/NESTED_IN) |
| `member_kind_type` | seed: synapse|group |
| `mention` | an entity reference span in the source (grammatical features) |
| `mention_resolution` | pronoun/entity binding (coref) |
| `namespace` | seed: public|private|corpus|document|candidate|provisional |
| `noun_phrase` | **PARTICIPANT NODE** — surface, determiner, quantifier, degree, attachment, path |
| `predicate_kind_type` | seed: EVENT|STATE|PROPERTY|CLASSIFICATION|RELATION|COMMUNICATION|ATTITUDE|EXISTENCE |
| `predicate_occurrence` | stage-04 staging: the verb identity (D1: dims live on synapse) |
| `predication` | stage-04 staging: one predication occurrence (parent = nesting) |
| `predication_argument` | stage-04 staging: candidate role fillers (D2: resolved on synapse_participant) |
| `quantifier_kind_type` | seed: universal|existential|negative_polar|partitive|unknown |
| `semantic_link` | **LINK** — typed relation among Synapses/groups (NESTED_IN, CAUSES, PRECEDES, ...) |
| `semantic_role_type` | seed: the closed 15 thematic roles |
| `source_span` | provenance: char offsets, span_kind = document/paragraph/sentence/clause/mention/... |
| `stratum_type` | seed: packaging|discourse|world|work |
| `synapse` | **THE HUB** — one predicate instance + ALL verb dimensions + stance + provenance FK |
| `synapse_group` | **CONTAIN** — bounded collection with one organizing reason |
| `synapse_kind_type` | seed: event|state|property|classification|relation|communication|attitude|existence|move |
| `synapse_participant` | **THE SPOKES** — role_code (closed 15) → target (noun_phrase/entity/...) |
| `target_kind_type` | seed: noun_phrase|mention|entity|term|literal|synapse|group |
| `term` | grounded lemma with canonical_id (dictionary) |
| `validation_issue` | structural guard findings (H-rules) |

> **Count check — MEASURED against two databases, not asserted.** There are now **two** databases and the numbers differ, so this note states both.
>
> - **`output/corpus.db` — the pre-existing database.** It contains **54 application tables**, plus SQLite's own internal `sqlite_sequence`, for **55 physical tables**. The query below returns 54 on it.
> - **`ums/db/ums.db` — the database built from this document.** It contains **58 application tables** and **59 physical tables**. The two anchor-key tables in "Full DDL, part 3" (`fused_phrase`, `fused_phrase_modifier`) and the two closed-vocabulary tables (`role_marker_type`, `burst_relation_type`, added 2026-10-29) are **built here**, which is the difference.
>
> This document carries a `CREATE TABLE` for **64** tables. That number is not a claim about either database — it counts the DDL shown in the document's own examples, some of which are illustrative variants rather than distinct tables. **The number that matters is the one the query returns, and it depends on which database you run it against.**
>
> ```sql
> SELECT count(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';
> ```
>
> **On `ums/db/ums.db` that query returns 56; on `output/corpus.db` it returns 54.** The two-table difference is the anchor key. If either query returns anything else, this document is wrong and the difference is a defect. (This is the "built is not used" trap applied to the schema document itself — a document that claims completeness it does not have.)
>
> **Verified counts, so nothing here rests on assertion.** `ums/db/ums.db` holds 58 application tables (59 physical, including `sqlite_sequence`) and passes a clean `PRAGMA foreign_key_check`. `synapse_kind_type` seeds 9 values (`event`, `state`, `property`, `classification`, `relation`, `communication`, `attitude`, `existence`, `move`), confirmed by query. These figures were measured against the built database by `ums/audit_doc.py`, not carried forward from a prior revision.
>
> **"Built" and "used" are different counts — measured 2026-10-27, revised 2026-10-29.** The 58 breaks down as **15 seed tables** (populated: 158 closed-vocabulary values) and **43 data tables** (empty in a freshly built database, because no document has been compiled into it). The honest usage figure comes from a database that has actually run: `out_verify/live.db` populates **33 of its 54 tables** — `source_span` (161 rows), `mention` (74), `entity_alias` (57), `synapse_participant` (51), `synapse` (24), and so on. So the data tables are **real and exercised**, not residue from the old DDL. **21 tables remain empty even after real runs** — `dictionary_*`, `scope_*`, `claim`, `claim_evidence`, `mention_resolution`, `validation_issue` and others — and those are exactly the Q4 question below. Two tables are genuinely unreferenced: `fused_phrase` and `fused_phrase_modifier`, which exist in this DDL but no pipeline code writes.
>
> **Two tables were SPECIFIED and are now CREATED — but not yet USED: `fused_phrase` and `fused_phrase_modifier`.** Their DDL is in "Full DDL, part 3" below. They are the anchor key — the mechanism that binds a fused phrase's modifiers to one entity. An earlier revision called them "not in the live database yet"; they now exist in `ums/db/ums.db` with their foreign keys intact, taking the application count to 56. **But created is not used:** no pipeline code writes them and `out_verify/live.db` does not carry them. An intermediate revision of this note said "BUILT," which overstated it — the tables exist in the schema, the pipeline does not populate them. **Build the writer before the pipeline runs on real documents**, because retrofitting an anchor key into a populated ledger means recomputing reference for every claim — and the writer does not exist yet.

## Full DDL

```sql
CREATE TABLE assertion_status_type (
    assertion_status TEXT PRIMARY KEY,
    description TEXT
);

CREATE TABLE compile_run (
    run_id              TEXT PRIMARY KEY,
    pipeline_version    TEXT NOT NULL,
    started_at          TEXT NOT NULL,
    completed_at        TEXT,
    config_json         TEXT NOT NULL,
    input_path          TEXT,
    input_sha256        TEXT,
    drop_policy_id      TEXT,
    drop_policy_version TEXT,
    prompt_tokens       INTEGER NOT NULL DEFAULT 0,
    completion_tokens   INTEGER NOT NULL DEFAULT 0,
    est_cost_usd        REAL NOT NULL DEFAULT 0.0,
    seconds             REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE completion_status_type (
    completion_status TEXT PRIMARY KEY
);

CREATE TABLE document (
    document_id     TEXT PRIMARY KEY,
    source_name     TEXT NOT NULL,
    source_path     TEXT,
    language_code   TEXT NOT NULL DEFAULT 'en',
    raw_text        TEXT NOT NULL,
    content_sha256  TEXT NOT NULL UNIQUE,
    ingested_at     TEXT NOT NULL,
    metadata_json   TEXT
);

CREATE TABLE entity (
    entity_id       TEXT PRIMARY KEY,
    canonical_label TEXT NOT NULL,
    canonical_id    TEXT,               -- GROUNDED id for the entity, REQUIRED
                                        -- (provisional at minimum, AGENTS.md S10).
                                        -- namespace in this row tells public vs private.
    entity_type     TEXT,               -- PERSON|PLACE|ORG|WORK|...
    namespace       TEXT NOT NULL DEFAULT 'document'
                    REFERENCES namespace(namespace),
    lifecycle_status TEXT NOT NULL DEFAULT 'DOCUMENT_LOCAL_CANDIDATE',
    created_run_id  TEXT REFERENCES compile_run(run_id)
);

CREATE TABLE entity_alias (
    alias_id        TEXT PRIMARY KEY,
    entity_id       TEXT NOT NULL REFERENCES entity(entity_id),
    alias_surface   TEXT NOT NULL,
    alias_normalized TEXT NOT NULL,
    alias_kind      TEXT NOT NULL DEFAULT 'SURFACE',
                    -- CANONICAL_NAME_VARIANT|SURNAME|INITIALISM|TITLE_FORM|SURFACE
    scope_document_id TEXT REFERENCES document(document_id),  -- NULL = global
    status          TEXT NOT NULL DEFAULT 'PROVISIONAL',
    UNIQUE (alias_normalized, entity_id, scope_document_id)
);

CREATE TABLE evidence (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    object_kind  TEXT NOT NULL,
    object_id    TEXT NOT NULL,
    span_id      TEXT NOT NULL REFERENCES source_span(span_id),
    method       TEXT NOT NULL,
    confidence   REAL NOT NULL DEFAULT 1.0
);

CREATE TABLE group_kind_type (
    group_kind TEXT PRIMARY KEY,
    stratum TEXT NOT NULL,
    description TEXT
);

CREATE TABLE group_member (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id        TEXT NOT NULL REFERENCES synapse_group(group_id),
    member_kind     TEXT NOT NULL REFERENCES member_kind_type(member_kind),
    member_id       TEXT NOT NULL,
    ordinal         INTEGER NOT NULL DEFAULT 0,
    membership_reason TEXT,
    UNIQUE (group_id, member_kind, member_id)
);

CREATE TABLE link_family_type (
    family TEXT PRIMARY KEY
);

CREATE TABLE link_type (
    link_type TEXT PRIMARY KEY,
    family TEXT NOT NULL REFERENCES link_family_type(family)
);

CREATE TABLE member_kind_type (
    member_kind TEXT PRIMARY KEY
);

CREATE TABLE mention (
    mention_id      TEXT PRIMARY KEY,
    span_id         TEXT NOT NULL UNIQUE REFERENCES source_span(span_id),
    mention_kind    TEXT NOT NULL,
                    -- NAMED_ENTITY|PROPER_NAME|NOMINAL|PRONOUN|DATE|QUANTITY|...
    surface_text    TEXT NOT NULL,
    normalized_surface TEXT NOT NULL,
    head_lemma      TEXT,
    grammatical_json TEXT,              -- number/person/case/animacy hints
    candidate_status TEXT NOT NULL DEFAULT 'UNRESOLVED'
                    -- UNRESOLVED|CANDIDATE|PROVISIONAL|ACCEPTED|REJECTED|LEGAL_GAP
);

CREATE TABLE mention_resolution (
    resolution_id   TEXT PRIMARY KEY,
    mention_id      TEXT NOT NULL REFERENCES mention(mention_id),
    entity_id       TEXT NOT NULL REFERENCES entity(entity_id),
    resolution_status TEXT NOT NULL,    -- CANDIDATE|PROVISIONAL|ACCEPTED|REJECTED|LEGAL_GAP
    confidence      REAL NOT NULL DEFAULT 0.0,
    method          TEXT NOT NULL,      -- exact_alias|normalized|mint_document_local|coref_rule|llm_batched|...
    evidence_json   TEXT,
    run_id          TEXT REFERENCES compile_run(run_id)
);

CREATE TABLE namespace (namespace TEXT PRIMARY KEY, description TEXT);

CREATE TABLE noun_phrase (
    noun_phrase_id       TEXT PRIMARY KEY,
    document_id          TEXT NOT NULL REFERENCES document(document_id),
    span_id              TEXT NOT NULL REFERENCES source_span(span_id),
    head_lemma           TEXT NOT NULL,
    canonical_id         TEXT,           -- GROUNDED id for the NP's head term,
                                         -- REQUIRED (provisional at minimum,
                                         -- AGENTS.md S10). Assigned by
                                         -- canonical_ground; namespace=provisional
                                         -- until dictionary lookup upgrades it.
    part_of_speech       TEXT,
    surface_text         TEXT,           -- the NP's exact source surface; the
                                         -- rehydrator echoes this to rebuild
                                         -- participants losslessly (source-faithful)
    prep                 TEXT,           -- the source's preposition attaching this
                                         -- NP to the verb ('in','with','by') — echoed
                                         -- by rehydration (L8: replaces ROLE_PREP table)
    grammatical_number   TEXT,           -- Sing|Plur|NULL (from stage 03 mention)
    definiteness         TEXT,           -- Def|Ind|NULL (from stage 03)
    determiner_surface   TEXT,           -- the|a|my|our|NULL
    -- ROUND 29 — QUANTIFIER KIND + EXHAUSTIVITY, the one MEASURED collision in
    -- `semantic_adequacy` (All ≡ Some ≡ No in the ledger). FK to
    -- quantifier_kind_type; NULL means "not determined", which today is EVERY
    -- row: see QUANTIFIER_KINDS in this file for the measurement showing that
    -- neither en_core_web_sm nor en_core_web_lg emits UD PronType on
    -- determiners. Legal gap (L6), not a guess. The home exists so the batched
    -- LLM leg has a column to commit and so the gap is a measured 0/N.
    quantifier_kind      TEXT REFERENCES quantifier_kind_type(quantifier_kind),
    -- Whether the claim reads as an exhaustive set ("all of them") or merely
    -- asserts membership ("some of them"). NULL for the same measured reason.
    exhaustivity         TEXT,
    -- ROUND 33 — TEMPORAL RELATION TYPE (P3 gap). "The meeting was after the
    -- launch" vs "was before the launch" both bind TIME, but the DIRECTION is
    -- opposite and is currently lost. The signal is the prep surface ('after'
    -- vs 'before') which is ENGLISH LANGUAGE KNOWLEDGE — L3/L8 assign that to
    -- the batched LLM, not a word list. Populated by classify_temporal_relation
    -- (composition_builder or synapse_builder); NULL = LEGAL_GAP (L6) when the
    -- LLM is off or the prep is not temporal. Vocabulary: BEFORE|AFTER|
    -- DURING|OVERLAPS (already seeded in link_type, temporal family).
    temporal_relation    TEXT,
    -- ROUND 36 — PP/relcl ATTACHMENT (P3 gap). Which NP does a modifier attach
    -- to? "the cell with the nucleus" — the PP modifies CELL (which cell),
    -- while "observed the cell with the microscope" the PP modifies the
    -- OBSERVING (how). The HOST is the NP this one is a modifier OF; NULL =
    -- not a modifier (a top-level participant). Populated by an LLM classifier
    -- (judgment call, L3/L8 — no deterministic rule resolves PP attachment
    -- reliably); NULL = LEGAL_GAP (L6) when LLM off or not a modifier.
    parent_np_id        TEXT REFERENCES noun_phrase(noun_phrase_id),
    -- ROUND 41 — COMPARATIVE DEGREE + BASE (P3 gap). "taller than the barn" vs
    -- "as tall as the barn": same predicate, same participants, but the
    -- comparative morpheme encodes STRICT inequality vs equativity. UD `Degree`
    -- (Pos|Cmp|Sup) is emitted by BOTH spaCy's morph and Stanza (MEASURED) —
    -- deterministic, no LLM. The BASE ("the barn") is the comparison target;
    -- for the strict comparative it attaches as a prep on the adjective. NULL =
    -- not comparative / not determined (L6).
    degree              TEXT,
    comparative_base_np_id TEXT REFERENCES noun_phrase(noun_phrase_id),
    -- ROUND 43 — LOCATION.PATH (P3 gap, spec calls for it, no column existed).
    -- "shipped FROM the warehouse TO the store" records ORIGIN and DESTINATION;
    -- "shipped TO the store" only DESTINATION. Collapsing both to a bare
    -- LOCATION loses the ORIGIN. The prep surface ('from'/'to') is ENGLISH
    -- LANGUAGE KNOWLEDGE -> L3/L8 assign the ORIGIN/DESTINATION classification
    -- to the batched LLM (like temporal_relation), not a word list. Vocabulary:
    -- ORIGIN|DESTINATION (seeded in link_type spatial family). NULL = LLM off
    -- or not a path (L6 legal gap).
    location_path       TEXT,
    possessor_span       TEXT,           -- "Bob's"/"her" for possessive instance
    reference_mode       TEXT,           -- identifiable|generic|quantified|deictic|NULL
    cardinality_value    TEXT,           -- 'two','three','every' | NULL
    -- canonical id when the NP resolves to a certain entity; NULL = unbound
    -- (LEGAL_GAP / not-yet-resolved — L6; pronouns stay NULL until coref)
    resolved_entity_id   TEXT REFERENCES entity(entity_id),
    confidence           REAL NOT NULL DEFAULT 1.0
);

CREATE TABLE predicate_kind_type (
    predicate_kind TEXT PRIMARY KEY
);

CREATE TABLE predicate_occurrence (
    predicate_id    TEXT PRIMARY KEY,
    span_id         TEXT NOT NULL REFERENCES source_span(span_id),
    term_id         TEXT REFERENCES term(term_id),  -- grounding result (later stage)
    surface_form    TEXT,               -- 'gave', 'is', NULL for verbless
    lemma           TEXT NOT NULL,      -- 'give', 'be'
    predicate_kind  TEXT NOT NULL REFERENCES predicate_kind_type(predicate_kind),
    synapse_kind    TEXT NOT NULL,
    voice           TEXT,               -- active|passive|NULL (not marked)
    tense           TEXT,               -- past|present|future|NULL
    aspect          TEXT,               -- simple|progressive|perfect|perfect_progressive|NULL
    mood            TEXT,               -- indicative|imperative|conditional|subjunctive|NULL
    person          TEXT,
    grammatical_number TEXT,
    is_negated      INTEGER NOT NULL DEFAULT 0,
    negation_surface TEXT,               -- the source's OWN negation form ('did not','没有') — echoed by rehydration so negation round-trips in ANY language (round 58, L8)
    modality        TEXT,               -- none|possibility|necessity|obligation|ability|...
    copula_surface  TEXT,               -- 'is'/'was'/NULL
    ellipsis_status TEXT NOT NULL DEFAULT 'none'
                    -- none|copula_omitted|fragment_recovered|UNRESOLVED_PREDICATE
);

CREATE TABLE predication (
    predication_id TEXT PRIMARY KEY,
    predicate_id   TEXT NOT NULL REFERENCES predicate_occurrence(predicate_id),
    span_id        TEXT NOT NULL REFERENCES source_span(span_id),
    parent_predication_id TEXT REFERENCES predication(predication_id),
    assertion_status TEXT NOT NULL REFERENCES assertion_status_type(assertion_status),
    validation_status TEXT NOT NULL DEFAULT 'proposed',
                    -- proposed|valid|invalid|deferred
    sentence_ordinal INTEGER NOT NULL DEFAULT 0,
    -- PIPELINE.md line 1332: what marks a burst product is its fused_phrase_id FK
    -- (NULL = not a burst product). Filled by stage 04.
    fused_phrase_id TEXT REFERENCES fused_phrase(fused_phrase_id),
    -- PIPELINE.md line 1994: the nest's KIND travels in the method field so the
    -- rehydrator chooses the right connective (relcl|ccomp|advcl|...); recorded by
    -- stage 04 from its proposed clause kinds, copied to semantic_link.method by 05.
    nesting_method TEXT
);

CREATE TABLE predication_argument (
    argument_id    TEXT PRIMARY KEY,
    predication_id TEXT NOT NULL REFERENCES predication(predication_id),
    role_code      TEXT NOT NULL REFERENCES semantic_role_type(role_code),
    ordinal        INTEGER NOT NULL DEFAULT 0,
    mention_id     TEXT REFERENCES mention(mention_id),
    entity_id      TEXT REFERENCES entity(entity_id),
    literal_value  TEXT,               -- dates, quantities, raw NP text fallback
    span_id        TEXT REFERENCES source_span(span_id),
    confidence     REAL NOT NULL DEFAULT 1.0,
    CHECK (
        (mention_id IS NOT NULL) + (entity_id IS NOT NULL)
        + (literal_value IS NOT NULL) >= 1
    )
);

CREATE TABLE quantifier_kind_type (
    quantifier_kind TEXT PRIMARY KEY,
    description TEXT
);

CREATE TABLE semantic_link (
    link_id       TEXT PRIMARY KEY,
    stratum       TEXT NOT NULL REFERENCES stratum_type(stratum),
    family        TEXT NOT NULL REFERENCES link_family_type(family),
    link_type     TEXT NOT NULL REFERENCES link_type(link_type),
    source_kind   TEXT NOT NULL REFERENCES target_kind_type(target_kind),
    source_id     TEXT NOT NULL,
    target_kind   TEXT NOT NULL REFERENCES target_kind_type(target_kind),
    target_id     TEXT NOT NULL,
    confidence    REAL NOT NULL DEFAULT 1.0,
    status        TEXT NOT NULL DEFAULT 'proposed',
    span_id       TEXT REFERENCES source_span(span_id),
    evidence_json TEXT
, method TEXT, join_kind TEXT, ordinal INTEGER, standing TEXT, polarity TEXT, modality TEXT, rationale TEXT, basis TEXT, authority TEXT, scope TEXT, effective_at TEXT);

CREATE TABLE semantic_role_type (
    role_code TEXT PRIMARY KEY,
    role_name TEXT NOT NULL,
    role_family TEXT NOT NULL
);

CREATE TABLE source_span (
    span_id             TEXT PRIMARY KEY,
    document_id         TEXT NOT NULL REFERENCES document(document_id),
    parent_span_id      TEXT REFERENCES source_span(span_id),
    span_kind           TEXT NOT NULL,  -- document|paragraph|sentence|clause|mention|predicate|quote|record
                                        -- 'record' is the tabular lane's kind: one row of a source table.
                                        -- Free text, not a closed vocabulary, so adding 'record' needs
                                        -- no schema change. See "Two lanes" below.
    start_char          INTEGER NOT NULL,
    end_char            INTEGER NOT NULL,
    ordinal             INTEGER NOT NULL DEFAULT 0,
    surface_text        TEXT,
    -- SCHEMA_REVISION §3.3 — which coordinate space these offsets are IN:
    -- 'document' = into the frozen prose document; 'record' = into the serialized
    -- row (the tabular lane). NOT NULL default so every existing prose span
    -- classifies without a backfill. Revision gap #1: one column, two spaces with
    -- no discriminator — a consumer comparing offsets across spaces MUST check
    -- this first.
    offset_space        TEXT NOT NULL DEFAULT 'document',
    CHECK (start_char >= 0 AND end_char >= start_char)
);

-- SCHEMA_REVISION §3.1 — the tabular lane's provenance (the counterpart of
-- predicate_occurrence). A prose claim traces to characters in a document; a record
-- claim traces to columns of a row of a table of a snapshot. Child table, not synapse
-- columns: prose hubs stay clean and "which columns produced this" is a join.
CREATE TABLE source_record (
    record_id        TEXT PRIMARY KEY,
    snapshot_id      TEXT NOT NULL REFERENCES document(document_id),
                     -- the frozen snapshot: a document row whose span_kind is 'record'.
                     -- T02 creates one document row per table snapshot; this points at it.
    span_id          TEXT NOT NULL REFERENCES source_span(span_id),
                     -- the synthesized 'record' span for this row. 1:1 with this row.
    table_name       TEXT NOT NULL,      -- the upstream table, e.g. 'order_items'.
    row_key          TEXT NOT NULL,      -- serialized key values in descriptor order,
                     -- e.g. '88123|4' — a string: keys are not always integers.
    row_key_hash     TEXT NOT NULL UNIQUE,
                     -- sha256(table_name || row_key): the idempotency key. UNIQUE is
                     -- what makes T02's "refuse if already compiled" enforceable.
    field_lineage    TEXT NOT NULL,
                     -- JSON array of the columns this claim drew from (P-29's field
                     -- lineage obligation), e.g. '["order_id","product_id","quantity"]'
    row_ordinal      INTEGER NOT NULL DEFAULT 0,  -- "row 3 of 1,204" without parsing
    compiled_at      TEXT NOT NULL,
    run_id           TEXT REFERENCES compile_run(run_id)
);

CREATE TABLE sqlite_sequence(name,seq);

CREATE TABLE stratum_type (
    stratum TEXT PRIMARY KEY
);

CREATE TABLE synapse (
    synapse_id     TEXT PRIMARY KEY,
    -- SCHEMA_REVISION §3.2 — WIDENED (was NOT NULL): a tabular hub has no predication
    -- (a row has no lemma — forcing one would fabricate linguistic structure the
    -- source never had, L6-forbidden). The lane CHECK at the bottom keeps the
    -- relaxation narrow: prose hubs still MUST have one.
    predication_id TEXT REFERENCES predication(predication_id),
    document_id    TEXT NOT NULL REFERENCES document(document_id),
    source_span_id TEXT NOT NULL REFERENCES source_span(span_id),
    -- hub: the verb
    predicate      TEXT NOT NULL,        -- hub LEMMA or canonical id (BE|GIVE|SAY|...)
    predicate_surface TEXT,              -- 'gave','is' | NULL if verbless
    lemma          TEXT,                 -- 'give','be'
    canonical_id   TEXT,                 -- GROUNDED id for the hub verb, e.g.
                                         -- {lang}.{lemma}.{microgloss}.{pos}.{ns}
                                         -- REQUIRED (provisional at minimum,
                                         -- AGENTS.md S10 owner: "not optional").
                                         -- Assigned by canonical_ground stage;
                                         -- namespace=provisional until dictionary
                                         -- lookup upgrades it to public/private.
    synapse_kind   TEXT NOT NULL REFERENCES synapse_kind_type(synapse_kind),
    copula_surface TEXT,                 -- 'is'/'was'/NULL (copular hub)
    -- verb dimensions (the essential rehydration subset, AGENTS.md S11)
    tense          TEXT,                 -- past|present|future|NULL
    aspect         TEXT,                 -- simple|progressive|perfect|NULL
    voice          TEXT,                 -- active|passive|NULL
    mood           TEXT,                 -- indicative|imperative|conditional|NULL
    person         TEXT,
    grammatical_number TEXT,
    -- ROUND 44 — FINITENESS (owner's verb-dimension list). Whether the verb is
    -- marked for tense+agreement and can head an independent clause. UD
    -- VerbForm=Fin vs Inf/Ger/Ptcp. Structural (spaCy morph), deterministic.
    finiteness     TEXT,                 -- finite|non-finite|NULL
    -- ROUND 46 — VALENCY (Layer 5, argument structure). How many core
    -- participants the predicate SELECTS: avalent(0)|monovalent(1)|
    -- bivalent(2)|trivalent(3)|tetravalent_plus(4)|NULL. Distinct from adjuncts
    -- (prep/advmod are not selected arguments). Structural (spaCy dep arcs:
    -- nsubj/dobj/iobj/xcomp = core), deterministic, no LLM, no word list (L8).
    valency        TEXT,
    -- ROUND 46 — TRANSITIVITY (Layer 5). The argument CONFIGURATION, distinct
    -- from valency's count: intransitive(nsubj)|transitive(nsubj+dobj)|
    -- ditransitive(nsubj+dative+iobj+dobj)|complex_transitive(nsubj+dobj+xcomp)
    -- |NULL. Structural (spaCy dep arcs), deterministic, no LLM, no word list
    -- (L8). "chased mouse" vs "gave Ben a book" are both bivalent but differ
    -- in configuration — the ditransitive has an indirect object (recipient).
    transitivity   TEXT,
    modality       TEXT,                 -- ability|possibility|necessity|...|NULL
    modal_surface  TEXT,                 -- the source's spoken modal ('might','can') — echoed by rehydration (L8, lossless)
    marker_text    TEXT,                 -- the source's clause marker ('because','to','that') for a nested child — echoed as the connective by rehydration (L8, lossless)
    stance         TEXT,                 -- the hub's stance: asserted|author_judgment (walkthrough C6;
                                         -- PIPELINE.md says "lands in the synapse row's stance field").
                                         -- NULL = unknown, never a default (verb-dimensions rule).
    cc_marker      TEXT,                 -- the coordinating conjunction ('but','and','than') when this predication is a verb-conj sibling — echoed as the connective by rehydration (L8, lossless)
    polarity       TEXT NOT NULL DEFAULT 'positive',   -- positive|negative
    is_negated     INTEGER NOT NULL DEFAULT 0,
    negation_surface TEXT,                 -- the source's OWN negation form, echoed by rehydration (round 58, L8)
    -- ROUND 28 — NEGATION SCOPE. `is_negated` alone is a boolean, so "Not every
    -- teacher read a book" (negation governs the QUANTIFIER) and "Every teacher
    -- did not read a book" (negation governs the PREDICATION) were the same row.
    -- These two columns store the half-open char span of the constituent the
    -- negator governs, taken from the UD `neg` head's subtree. Additive only:
    -- no table moved, no join added, boolean kept for the queries that want it.
    negation_scope_start INTEGER,          -- NULL = scope not determined (LEGAL_GAP, L6)
    negation_scope_end   INTEGER,
    -- stance (honesty on the card)
    assertion_status TEXT NOT NULL REFERENCES assertion_status_type(assertion_status),
    illocution     TEXT,                 -- assertion|question|directive|promise|...
    absence_status TEXT,                 -- participant_omitted|unresolved|NULL
    -- NESTING: the official home is the TYPED JOIN `NESTED_IN` in semantic_link
    -- (parent -> child, target_kind='synapse'), NOT a role on this table -- a
    -- proposition is not a participant, so it cannot fill a theta slot
    -- (errata #2/#3/#20, owner ruling 2026-10-04).
    -- parent_synapse_id is a DENORMALIZED MIRROR of that join for query
    -- convenience ONLY — never an independent truth (AGENTS.md S7b-D4). If it
    -- disagrees with the NESTED_IN join, the JOIN wins; validate_pipeline V7
    -- raises.
    parent_synapse_id TEXT REFERENCES synapse(synapse_id),
    validation_status TEXT NOT NULL DEFAULT 'proposed',
    run_id         TEXT REFERENCES compile_run(run_id),
    -- SCHEMA_REVISION §3.2 — THE TWO LANES, ONE HUB TABLE (decision C: widen the FK
    -- and record the lane; never a second hub table, never a fabricated lemma).
    source_lane       TEXT NOT NULL DEFAULT 'prose',   -- 'prose' | 'tabular'
    source_record_id  TEXT REFERENCES source_record(record_id),
    -- THE LANE GUARD: exactly one lineage obligation per hub. A prose hub must have a
    -- predication and no record; a tabular hub must have a record and no predication.
    -- Neither both (a row from two sources — which to trust?) nor neither (an unsourced
    -- hub is the defect this schema exists to prevent).
    CHECK (
        (source_lane = 'prose'
            AND predication_id IS NOT NULL AND source_record_id IS NULL)
        OR
        (source_lane = 'tabular'
            AND predication_id IS NULL AND source_record_id IS NOT NULL)
    )
);

-- SCHEMA_REVISION §3.4 — what T02 actually froze. Read-only after T02, never emptied:
-- a frozen artifact like `document` is for prose, not a queue (the "second home" rule
-- applies to failed staging rows, not to the snapshot).
CREATE TABLE snapshot_source (
    snapshot_id      TEXT PRIMARY KEY REFERENCES document(document_id),
    source_id        TEXT NOT NULL,      -- descriptor's source.id, e.g. 'walmart_orders'
    table_name       TEXT NOT NULL,
    snapshot_strategy TEXT NOT NULL,     -- 'full' for v1 (incremental/cdc out of scope)
    row_count        INTEGER NOT NULL,
    schema_hash      TEXT NOT NULL,      -- sha256 of ordered column list: a mismatch
                     -- vs the descriptor is a schema-evolution event and blocks the run
    descriptor_path  TEXT NOT NULL,      -- which YAML produced this snapshot
    snapshot_at      TEXT NOT NULL
);

CREATE TABLE synapse_group (
    group_id          TEXT PRIMARY KEY,
    group_kind        TEXT NOT NULL REFERENCES group_kind_type(group_kind),
    stratum           TEXT NOT NULL REFERENCES stratum_type(stratum),
    organizing_reason TEXT NOT NULL,     -- C15: the ONE reason this group was opened.
                                         -- A validator checks non-empty. Without this
                                         -- column C15's guard is unenforceable.
    operator           TEXT,             -- conjunction|disjunction|NULL
    completion_status TEXT NOT NULL DEFAULT 'complete'
                      REFERENCES completion_status_type(completion_status),
    status            TEXT NOT NULL DEFAULT 'proposed',
    label             TEXT,
    parent_group_id   TEXT REFERENCES synapse_group(group_id),
    source_span_id    TEXT REFERENCES source_span(span_id),
    confidence        REAL NOT NULL DEFAULT 1.0
);

CREATE TABLE synapse_kind_type (
    synapse_kind TEXT PRIMARY KEY
);

CREATE TABLE synapse_participant (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    synapse_id         TEXT NOT NULL REFERENCES synapse(synapse_id),
    role_code          TEXT NOT NULL REFERENCES semantic_role_type(role_code),
    target_kind        TEXT NOT NULL REFERENCES target_kind_type(target_kind),
    target_resource_id TEXT NOT NULL,     -- class-table dispatch (see target_kind)
    ordinal            INTEGER NOT NULL DEFAULT 0,
    confidence         REAL NOT NULL DEFAULT 1.0,
    span_id            TEXT REFERENCES source_span(span_id),
    -- HISTORICAL NOTE: this column used to carry the nesting KIND
    -- (content|adjunct|modifier from stage-04's dep: ccomp->content,
    -- advcl->adjunct, relcl/acl->modifier) back when nesting was a CONTENT
    -- spoke on THIS table. Nesting is now the NESTED_IN join, so the nesting
    -- kind lives on `semantic_link.method` (round 58 migration) — the
    -- rehydrator reads it from there to pick the right connective ('that' for
    -- ccomp, none for relcl), because without it every nested clause got a
    -- 'that' prefix and broke "gave... that who was curator" (golden bug).
    -- Do NOT re-use this column for nesting; two homes for one fact is the
    -- exact defect errata #3 exists to prevent.
    method             TEXT,
    UNIQUE (synapse_id, role_code, target_resource_id, ordinal)
);

CREATE TABLE target_kind_type (
    target_kind TEXT PRIMARY KEY
);

CREATE TABLE term (
    term_id         TEXT PRIMARY KEY,
    canonical_id    TEXT UNIQUE,
        -- {lang}.{lemma}.{microgloss}.{pos}.{namespace}
    language_code   TEXT NOT NULL DEFAULT 'en',
    lemma           TEXT NOT NULL,
    microgloss      TEXT,
    part_of_speech  TEXT,
    definition      TEXT,               -- LLM-assigned sense definition (phase 1);
                                        -- the DISAMBIGUATOR + phase-2 synapedia
                                        -- search cue (Grounding_Tech_Spec)
    namespace       TEXT NOT NULL DEFAULT 'document' REFERENCES namespace(namespace),
    validation_status TEXT NOT NULL DEFAULT 'CANDIDATE',
    CHECK (canonical_id GLOB '*.*.*.*.*' OR canonical_id IS NULL)
);

CREATE TABLE validation_issue (
    issue_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id       TEXT REFERENCES compile_run(run_id),
    object_kind  TEXT NOT NULL,
    object_id    TEXT NOT NULL,
    rule         TEXT NOT NULL,
    severity     TEXT NOT NULL,          -- ERROR|WARNING|INFO
    message      TEXT NOT NULL,
    created_at   TEXT NOT NULL
);

```

## Full DDL, part 2 — the interpretation, claim, reference, grounding and scope tables

The 22 tables below exist in the live database and were missing from this document. They are the interpretation and adjudication layer: what a run understood, what it declined to decide, what a reference resolved to, and what a dictionary entry means. Restored here from the live schema so the "all 55" claim is true.

```sql
CREATE TABLE assertion_context (
    context_id TEXT PRIMARY KEY,
    interpretation_id TEXT REFERENCES interpretation(interpretation_id),
    context_kind TEXT NOT NULL,     -- narration|quotation|reported
    parent_context_id TEXT REFERENCES assertion_context(context_id),
    speaker_reference_id TEXT REFERENCES reference(reference_id),
    reporting_synapse_id TEXT REFERENCES synapse(synapse_id),
    source_span_id TEXT REFERENCES source_span(span_id)
);

CREATE TABLE claim (
    claim_id TEXT PRIMARY KEY,
    interpretation_id TEXT REFERENCES interpretation(interpretation_id),
    content_root_id TEXT,           -- the synapse (or group) carrying the content
    context_id TEXT REFERENCES assertion_context(context_id),
    readable_rendering TEXT,        -- an inspectable rendering (paper S8)
    extraction_status TEXT,         -- DRAFT|REFINED|SEALED
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE claim_evidence (
    claim_id TEXT NOT NULL REFERENCES claim(claim_id),
    evidence_id INTEGER NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (claim_id, evidence_id)
);

CREATE TABLE context_content (
    context_id TEXT NOT NULL REFERENCES assertion_context(context_id),
    content_object_id TEXT NOT NULL,
    PRIMARY KEY (context_id, content_object_id)
);

CREATE TABLE definition_support (
    definition_id TEXT NOT NULL REFERENCES dictionary_definition(definition_id),
    evidence_id INTEGER NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (definition_id, evidence_id)
);

CREATE TABLE dictionary_definition (
    definition_id TEXT PRIMARY KEY,
    entry_id TEXT NOT NULL REFERENCES dictionary_entry(entry_id),
    definition TEXT,                -- the full proposed meaning
    microgloss TEXT,                -- terse disambiguator carried in the canonical_id
    evidence_span_id TEXT REFERENCES source_span(span_id),
    status TEXT NOT NULL DEFAULT 'PROVISIONAL'
);

CREATE TABLE dictionary_entry (
    entry_id TEXT PRIMARY KEY,
    canonical_id TEXT,              -- iso_language.lemma.microgloss.pos.namespace
    interpretation_id TEXT REFERENCES interpretation(interpretation_id),
    normalized_lemma TEXT NOT NULL,
    language_code TEXT NOT NULL,
    part_of_speech TEXT,
    entry_kind TEXT,                -- word|entity|literal|...
    display_form TEXT,              -- the READABLE label (separate from machine lemma)
    namespace_code TEXT REFERENCES dictionary_namespace(namespace_code),
    origin_method TEXT,             -- how it was proposed (structural|llm|lookup)
    origin_run_id TEXT,
    status TEXT NOT NULL DEFAULT 'PROVISIONAL',   -- PROVISIONAL|ESTABLISHED
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE dictionary_form (
    form_id TEXT PRIMARY KEY,
    entry_id TEXT NOT NULL REFERENCES dictionary_entry(entry_id),
    surface_form TEXT NOT NULL,
    normalized_form TEXT,
    form_kind TEXT                  -- surface|alias|orthographic_variant
);

CREATE TABLE dictionary_namespace (
    namespace_code TEXT PRIMARY KEY,
    description TEXT,
    lifecycle TEXT                  -- prepared (read-only) | growing (on the fly)
);

CREATE TABLE dictionary_reconciliation (
    reconciliation_id TEXT PRIMARY KEY,
    entry_id TEXT NOT NULL REFERENCES dictionary_entry(entry_id),
    matched_entry_id TEXT,
    outcome TEXT,                   -- SAME_ENTITY|SAME_SENSE|BROADER|NARROWER|RELATED|NO_MATCH
    method TEXT,
    rationale TEXT,
    decided_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE interpretation (
    interpretation_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES document(document_id),
    snapshot_status TEXT NOT NULL DEFAULT 'DRAFT',   -- DRAFT|SEALED (spec S11)
    completion_status TEXT REFERENCES completion_status_type(completion_status),
    preparation_policy TEXT,        -- the DECLARED IR-P policy (broad|selective)
    coverage_mode TEXT,             -- mirrors source_selection.coverage_mode
    processor_version TEXT,
    sealed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE interpretation_gap (
    gap_id TEXT PRIMARY KEY,
    interpretation_id TEXT REFERENCES interpretation(interpretation_id),
    gap_kind TEXT NOT NULL,         -- legal_gap|unresolved|unassessed|partial
    subject_object_id TEXT,
    detail TEXT,
    source_span_id TEXT REFERENCES source_span(span_id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE quantifier_binding (
    binding_id TEXT PRIMARY KEY,
    scope_id TEXT REFERENCES scope_node(scope_id),
    quantifier_kind TEXT,
    bound_variable_id TEXT,
    restriction_object_id TEXT
);

CREATE TABLE reference (
    reference_id TEXT PRIMARY KEY,
    interpretation_id TEXT REFERENCES interpretation(interpretation_id),
    mention_id TEXT NOT NULL REFERENCES mention(mention_id),
    expected_kind TEXT,             -- what sort of thing is expected (entity/occurrence/content)
    surface_text TEXT,              -- the pronoun's own surface is RETAINED (AGENTS.md S12)
    features_json TEXT
);

CREATE TABLE reference_candidate (
    candidate_id TEXT PRIMARY KEY,
    reference_id TEXT NOT NULL REFERENCES reference(reference_id),
    target_object_id TEXT,
    score REAL,
    reasons TEXT
);

CREATE TABLE reference_resolution (
    reference_id TEXT PRIMARY KEY REFERENCES reference(reference_id),
    decision TEXT NOT NULL,         -- RESOLVED|AMBIGUOUS|UNRESOLVED|UNASSESSED
    selected_candidate_id TEXT REFERENCES reference_candidate(candidate_id),
    resolved_object_id TEXT,
    context_id TEXT,
    basis TEXT,
    decided_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE resolution_evidence (
    reference_id TEXT NOT NULL REFERENCES reference(reference_id),
    evidence_id INTEGER NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (reference_id, evidence_id)
);

CREATE TABLE scope_node (
    scope_id TEXT PRIMARY KEY,
    interpretation_id TEXT REFERENCES interpretation(interpretation_id),
    scope_kind TEXT NOT NULL,       -- NOT|POSSIBLE|NECESSARY|AND|OR|FOR_ALL|EXISTS
    parent_scope_id TEXT REFERENCES scope_node(scope_id),
    source_span_id TEXT REFERENCES source_span(span_id)
);

CREATE TABLE scope_operand (
    scope_id TEXT NOT NULL REFERENCES scope_node(scope_id),
    operand_object_id TEXT NOT NULL,
    ordinal INTEGER,
    PRIMARY KEY (scope_id, operand_object_id)
);

CREATE TABLE semantic_object (
    object_id TEXT PRIMARY KEY,
    interpretation_id TEXT REFERENCES interpretation(interpretation_id),
    object_kind TEXT NOT NULL,      -- ENTITY|CONCEPT|VALUE|ENTITY_SET|VARIABLE|SYNAPSE|GROUP|SCOPE|LINK
    entry_id TEXT REFERENCES dictionary_entry(entry_id),
    canonical_id TEXT,              -- denormalised copy for readability
    label TEXT
);

CREATE TABLE source_alignment (
    alignment_id TEXT PRIMARY KEY,
    interpretation_id TEXT REFERENCES interpretation(interpretation_id),
    derived_kind TEXT NOT NULL,     -- which view (ir_p|ir_e|ir_r|...)
    derived_span_id TEXT,
    derived_start INTEGER,
    derived_end INTEGER,
    original_span_id TEXT REFERENCES source_span(span_id),
    original_start INTEGER,
    original_end INTEGER,
    method TEXT,
    rationale TEXT
);

CREATE TABLE source_selection (
    selection_id TEXT PRIMARY KEY,
    interpretation_id TEXT REFERENCES interpretation(interpretation_id),
    document_id TEXT NOT NULL REFERENCES document(document_id),
    span_id TEXT REFERENCES source_span(span_id),
    start_char INTEGER NOT NULL,
    end_char INTEGER NOT NULL,
    decision TEXT NOT NULL,         -- retained | omitted
    reason TEXT,
    coverage_mode TEXT
);
```

## Full DDL, part 3 — the anchor key (CREATED, NOT YET USED)

The two tables below are specified in `PIPELINE.md` under "The five fields in the schema" and are reproduced here so the DDL is complete in one place. An earlier revision called them "SPECIFIED, NOT BUILT"; both now exist in `ums/db/ums.db` with their foreign keys intact. **Creating them took the table count from 55 to 57.** They remain **unused by the pipeline** — the writer does not exist yet. (2026-10-29: the count is now **58**, because the two closed-vocabulary tables were added below.)

**Why the anchor key exists.** "Bob gave his girlfriend Ava a small red very interesting book about astronomy" compresses six facts into twelve words. Burst it and you get six claims — and the phrase "a small red very interesting book about astronomy" was doing double duty: it compressed six things *and* it told you which six things belonged to the same object. Without the anchor key, "the book is red" and "the book is about astronomy" have no stored link to each other beyond sentence adjacency, which is a guess about reference. **The fused phrase is that link.**

```sql
CREATE TABLE fused_phrase (
    fused_phrase_id  TEXT PRIMARY KEY,
    document_id      TEXT NOT NULL REFERENCES document(document_id),
    source_span_id   TEXT NOT NULL REFERENCES source_span(span_id),
    phrase_text      TEXT NOT NULL,      -- the compressed string, as evidence
    phrase_subtype   TEXT NOT NULL,      -- modifier_fusion | appositive_fusion
    anchor_entity_id TEXT REFERENCES entity(entity_id),   -- NULL for appositive
    relation_type    TEXT NOT NULL,      -- attribute|topic|transfer|identifying_apposition
    burst_count      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE fused_phrase_modifier (
    fused_phrase_id  TEXT NOT NULL REFERENCES fused_phrase(fused_phrase_id),
    ordinal          INTEGER NOT NULL,      -- position inside the phrase, 1-based
    modifier_text    TEXT NOT NULL,         -- "small", "red", "very interesting"
    predication_id   TEXT REFERENCES predication(predication_id),  -- the burst claim
    carried          INTEGER NOT NULL DEFAULT 0,  -- 1 = not burst, stays on noun_phrase
    PRIMARY KEY (fused_phrase_id, ordinal)
);
```

**`carried = 1` is the "do not burst" branch.** "Around" in "around noon" gets a modifier row with `carried = 1` and no `predication_id`, because it stays on the TIME spoke's precision rather than becoming its own claim. That one column makes the carried-vs-burst distinction queryable instead of implicit.

**The burst claims need no new table.** Each is an ordinary `predication` + `synapse` row. What marks it as a burst product is its `fused_phrase_id`:

```sql
ALTER TABLE predication ADD COLUMN fused_phrase_id TEXT
    REFERENCES fused_phrase(fused_phrase_id);   -- NULL = not a burst product
```

**And the anchor key is a LINK.** Because `fused_phrase` is a structural node and `entity` is a node, the "unpacked_from" relation between them is a `semantic_link` row (family RELATE):

```text
semantic_link  fused_phrase:FP2 ──PART_OF──▶ entity:E_book   (family RELATE)
```

That makes "these four claims came from one phrase" a stored fact instead of an adjacency guess, and it is queryable as `SELECT * FROM semantic_link WHERE source_id = 'FP2'`.

## The two closed vocabularies, as tables

`PIPELINE.md` line 1831–1832 lists two vocabularies that were, until now, enforced only in Python: the CE-IR **marker → role** map and the four **relation types**. A list that lives in code is a list in one place only by accident — the prompt, the validator and the ledger can each drift, and nothing fails. Both are seeded tables now, so the closed set has the same single home as the fifteen roles.

```sql
CREATE TABLE role_marker_type (
    marker            TEXT PRIMARY KEY,   -- the CE-IR surface tag, e.g. 'agent', 'location-on'
    role_code         TEXT REFERENCES semantic_role_type(role_code),
                                          -- NULL only where the marker has NO role (companion)
    location_path     TEXT,              -- LOCATION markers: in | on
    temporal_relation TEXT,              -- TIME markers: DURING
    resolution        TEXT NOT NULL DEFAULT 'role'
                     -- role            = map to role_code
                     -- separate_claim  = no role; coordination or a separate claim
);
```

```sql
CREATE TABLE burst_relation_type (
    relation_type TEXT PRIMARY KEY,
    description   TEXT
);
```

**Why `role_marker_type` is a table and not three `if` branches.** The marker set is a *partial surface notation*: it marks nine of the fifteen roles and leaves five (THEME, EXPERIENCER, BENEFICIARY, MANNER, ATTRIBUTE) with no tag at all. That asymmetry is the fact the table has to carry, because it is the asymmetry that produces bugs — a reader who assumes "no marker means no role" silently drops the theme. Storing the markers that *do* exist, and the one marker that resolves to *no* role (`companion`), makes the gap explicit and queryable instead of implicit in code.

**Two meanings, two columns — never a third.** `location-inside` is not a role plus a separate concept; it is LOCATION *and* `path=in`. The table carries both cells because the participant row will carry both (`role_code=LOCATION`, `location_path='in'`) — one fact, written once. Do not add a "location_path_role" pseudo-role; the fifteen are closed.

**`companion` has no home, deliberately.** `X with Y` is either coordination (a group) or two claims. Storing a COMPANION role would invent a sixteenth role, which is a federation failure, not a feature. The row exists so the resolution is recorded rather than forgotten, and `resolution='separate_claim'` is the whole content of that decision.



## Indexes

```sql
CREATE INDEX ix_group_member_group ON group_member(group_id);
CREATE INDEX ix_link_source ON semantic_link(source_kind, source_id);
CREATE INDEX ix_link_target ON semantic_link(target_kind, target_id);
CREATE INDEX ix_mention_span ON mention(span_id);
CREATE INDEX ix_noun_phrase_doc ON noun_phrase(document_id);
CREATE INDEX ix_noun_phrase_entity ON noun_phrase(resolved_entity_id);
CREATE INDEX ix_participant_synapse ON synapse_participant(synapse_id);
CREATE INDEX ix_pred_parent ON predication(parent_predication_id);
CREATE INDEX ix_resolution_mention ON mention_resolution(mention_id);
CREATE INDEX ix_span_document ON source_span(document_id, start_char);
CREATE INDEX ix_synapse_parent ON synapse(parent_synapse_id);
CREATE UNIQUE INDEX ux_one_selected_entity_per_mention
    ON mention_resolution(mention_id)
    WHERE resolution_status = 'ACCEPTED';
```

## Key design decisions (why the shape is what it is)

- **`synapse` IS the hub** (AGENTS.md §7b-D1): one row per predicate
  instance, ALL verb dimensions as columns (tense/aspect/mood/voice/polarity/
  modality/person/number/finiteness/valency/transitivity). `predicate_occurrence`
  is staging that materializes the verb identity; `predication_argument` is
  staging that resolves onto `synapse_participant`.
- **Verb dims as columns vs a `SynapseQualifier(type,value)` table:** the
  architecture doc suggests a qualifier table; columns-per-dimension on the
  hub is also 3NF (each dimension is functionally dependent on `synapse_id`)
  and is the documented choice (AGENTS.md §7b-D1). Candidate for owner review.
- **The 15 roles are closed and stored bare** (no `HAS_` prefix). Retired
  roles fold on write (`RETIRED_ROLE_FOLDS` in init_db): STIMULUS->CAUSE,
  PURPOSE->REASON, VALUE->ATTRIBUTE, CONTENT->NESTED_IN.
- **Provenance is char offsets into the frozen source**, never token indices.
  A second parser (Stanza) can enrich features by offset without disturbing
  provenance — the two tokenizations coexist.
- **Additive migration:** new columns go through `ADDITIVE_COLUMNS` (self-
  healing ALTER TABLE on next init), so a column added after the DB exists
  still lands — the D95 bug class is closed by construction.
- **Nesting is the typed join `NESTED_IN`**, never a role: a proposition is a
  complete predication with its own hub, spokes, stance, and source span,
  connected parent->child. `synapse.parent_synapse_id` is a denormalized
  mirror that stage-07 validates against the join.

### Two lanes read this schema

This schema is the destination for **two** ingestion paths, and both write to the same tables. That is the design, not an accident.

| Lane | Source | Spec | Lineage obligation |
|---|---|---|---|
| **Prose** | documents, articles, transcripts | `PIPELINE.md` | `source_span` into a frozen document |
| **Tabular** | upstream transactional databases | `TABULAR_PIPELINE_SPEC.md` | `source_span` of kind `record`, into a frozen snapshot |

**They converge at stage 06.** The prose lane reaches a resolved `synapse` through stages 01→04→06; the tabular lane reaches the same place through T01 snapshot→T02 map→06. Both produce a hub with participants carrying roles from the closed fifteen. Neither lane invents linguistic structure the source never had — the tabular lane does not fabricate a lemma or a predicate kind to satisfy the parser's staging tier.

**What this means for schema changes:** a change proposed for one lane must be checked against the other. A column added for prose reasons can break the tabular intake without anything failing, because there is no guard that runs the other lane. **This is the same "built is not used" failure the document warns about, one layer up.**

**The two obligations are different and both are enforced.** The book's P-29 card states it: *"prose-derived claims require source spans. Structured-derived claims require source record and field lineage."* A prose claim without a span fails. A record-sourced claim without field lineage fails. They are not the same check.

**The tabular lane's span requirement is a convention; its hub requirement is a schema change.** `synapse.source_span_id` is `NOT NULL`, and a database row has no character offsets. The tabular lane satisfies the span by writing a synthetic `source_span` row with `span_kind = 'record'` and `offset_space = 'record'`. Because `span_kind` is free text with no FK constraint, **the span needs no new column** — but the convention must be followed or the insert fails.

**The hub does need one, and an earlier revision of this section said otherwise.** `synapse.predication_id` is `NOT NULL`, and `predication.predicate_id` requires a `predicate_occurrence` row whose `lemma` is `NOT NULL`. A tabular row has no lemma. So reaching the ledger **forces a fabricated lemma** — the exact "invent structure to fill a gap" failure L6 forbids. The alternative, making `source_span_id` nullable, was rightly rejected: "no span" would then mean both "tabular" and "the prose compiler failed to record one," which are different defects that should not look the same. The same argument applies to `predication_id`, and the revision answers it the same way — not by nulling the column, but by making the null *declared* and *guarded*.

**`SCHEMA_REVISION.md` carries the changes:** `synapse.source_lane` (which lane produced the hub), `synapse.source_record_id` (the tabular lineage obligation), a `CHECK` permitting exactly one lineage obligation per hub, the `source_record` and `snapshot_source` tables, and `source_span.offset_space`. Every change is additive or widening; nothing is dropped. **Read the revision before implementing the tabular lane.**

---

## Open questions for review

*These are the genuine difficulties we are stuck on. We would value a
pressure-test on the shape rather than on individual columns.*

### Q1. Verb dimensions: columns on the hub, or a `SynapseQualifier` table?

The architecture spec sketches a separate `SynapseQualifier(synapse_id,
qualifier_type, qualifier_value, source_span_id, confidence)` table. We instead
put every verb dimension as a **column on `synapse`** (`tense`, `aspect`, `mood`,
`voice`, `polarity`, `modality`, `person`, `grammatical_number`, `finiteness`,
`valency`, `transitivity`).

- **Our reasoning:** each dimension is functionally dependent on `synapse_id`, so
  columns-per-dimension *is* 3NF; it makes every dimension queryable with a
  simple `WHERE tense = ?` and no self-join; and the set of dimensions is small
  and stable (~11), so the column count is bounded.
- **The tension:** a qualifier table is extensible (add a dimension without
  `ALTER TABLE`), keeps the hub narrow, and lets a dimension carry its own
  `source_span_id` + `confidence`. Columns force `NULL` for "dimension not
  present in this language / not determined" and cannot carry per-dimension
  provenance.
- **Question:** at ~11 dimensions with additive-migration tooling, is the column
  choice sound, or should we migrate to a qualifier table before more dimensions
  accrete? If we migrate, how do we keep `WHERE tense = ?` cheap?

### Q2. Staging tables: a clean 2-tier design, or a missing home?

Three tables are **transient staging** that materialize onto live tables:
`predication` -> `synapse`, `predicate_occurrence` -> the verb identity (dims
live on `synapse`), `predication_argument` -> `synapse_participant`.

- **Our reasoning:** stage 04 produces *syntactic candidates*; stage 06 resolves
  them into *official roles*. Candidate-vs-resolved is a real distinction, so
  two tiers are honest. Staging tables are never queried by consumers.
- **The tension:** the staging tables are always empty after a run in our
  occupancy audit (they hold no meaning once materialized). Is a table that is
  always empty a *home*, or dead weight? Should resolved roles be written once
  with a `method`/`status` column instead of copied to a second table?
- **Question:** is the two-tier candidate->resolved pattern a clean normalization
  (raw parse vs resolved semantics), or are we duplicating rows for no gain?

### Q3. Provenance: char offsets + a second parser — sound, or fragile?

Every record carries `document_id` + `start_char`/`end_char` into the **frozen
source** (never token indices). We enrich features (quantifier, mood, degree)
with a *second parser* (Stanza) whose tokenization differs from spaCy's, keyed
**by char offset**.

- **Our reasoning:** char offsets into frozen text are parser-independent, so two
  parsers can coexist; measured offsets matched the source 13/13 exactly.
- **The tension:** if the two parsers disagree on where a token starts/ends, the
  offset key silently misses. And a single span (`start,end`) cannot express a
  *discontinuous* or *re-ordered* correspondence.
- **Question:** is offset-keyed cross-parser enrichment robust, or should we pin
  one parser as authoritative and treat the second as advisory? Is there a case
  where offsets fail that our 13/13 sample did not exercise?

### Q4. Empty / always-empty tables — dead code or future home?

`evidence`, `mention_resolution`, `term`, `validation_issue` are declared but
empty in every fixture. `predication_argument` is always empty post-run.

- **Question:** should we (a) populate them, (b) drop them until needed, or
  (c) document them as reserved? An empty table in a "lossless ledger" invites
  the reader to assume coverage that does not exist.

### Q5. The `Synapse` grain: is one-row-per-predication right for coordination?

One Synapse = one predicate instance. But "Maria opened the window and sat down"
is two predications (`OPEN` + `SIT_DOWN`) grouped by `synapse_group`. And "Ava
gave Ben a book" is one predication with three spokes.

- **Question:** is the predication grain (not clause, not sentence) the right
  atomic unit? Where does it break — light-verb constructions ("take a walk"),
  serial verbs, or gapping ("Ava left and Ben, too")?

### Q6. 3NF purism vs the denormalized mirror

`synapse.parent_synapse_id` is a **denormalized mirror** of the `NESTED_IN` join
(validated by stage 07 so they cannot diverge). Same for `synapse_participant.span_id`
pointing at the NP's span.

- **Question:** is a validated denormalized mirror acceptable, or should
  consumers always join through `semantic_link`? We added the mirror because
  walking the join for every "parent of this claim" query was the hot path — but
  two sources of truth (even validated) are a known risk.

### Q7. What does "loss of meaning" mean for the schema?

The whole system exists to detect meaning loss on round-trip. `semantic_adequacy`
polices *discrimination* (different meanings -> different shapes); the round-trip
evaluator polices *preservation* (stored -> comes back).

- **Question:** is there a shape-level property the schema is *structurally
  incapable* of expressing — something a rehydrator could not rebuild no matter
  how well we populate columns? (e.g. scope of a quantifier over two negations,
  focus/topic structure, or a discontinuous constituent.) That class of gap is
  invisible to occupancy auditing because no column would be "empty" — the
  column simply should not be a column.

---
