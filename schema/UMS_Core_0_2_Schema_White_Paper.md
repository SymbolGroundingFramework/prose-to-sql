# The UMS Claim-Centered Schema
## Core 0.2: Grounded Identities, Synapses, Composition, Evidence and Interpretation Snapshots

Document revision: 1.0, 8 October 2026.
Implementation described: UMS Core 0.2 SQLite candidate, published in the preceding conversation.
Status: implementation white paper, not a new schema release or a final/golden certificate.

> **Historical design record — 8 October 2026.** This paper predates the schema this
> repository ships: it describes 45 tables and 237 columns, where `big_picture_docs/SCHEMA.md`
> builds 60 and 416. Eleven of its table names do not exist in the build — five renamed, six
> concepts never created. Read it for the reasoning — the typed-object registry in §5 and the
> worked path in §11 — not for the DDL.

## Abstract

UMS Core 0.2 provides a relational implementation of the claim-centered SGF workflow. Forty-five tables and 237 columns distinguish source versions, preparation runs, aligned selections, dictionary identities and definition revisions, mention/reference assessments, noun-phrase interpretation, predication occurrences, local frames, recursive groups, scoped operators, typed semantic links, assertion contexts, claim indexes and evidence. Canonical identifiers bind semantic meanings; internal object identifiers address occurrences and snapshot-local bindings. The schema supports a provisional-first grounding workflow and records optional later reconciliation without destructive rebinding. Explicit batch closure protects interpretation-local rows and selected evidence relationships.

This paper describes the published implementation and its boundaries. It does not equate successful structural storage with correct language interpretation, sufficient source coverage, external truth or faithful graph export. The preceding implementation receipt reports successful installation and 29 direct SQLite checks. This paper does not independently rerun that receipt or certify complete Version 1 semantic coverage.

## 1. Place in the architecture

```text
Original source
 -> preparation and aligned working views
 -> provisional grounding and Claim IR
 -> Synapse/composition compilation
 -> optional established-dictionary reconciliation
 -> validated UMS interpretation
 -> declared graph and other projections
```

The companion workflow paper explains the stages and IR views. This paper explains where their content lives. It is not an instruction to produce forty-five independent conceptual objects for every sentence. Most tables are small subtype, membership, role-binding or provenance relations.

The design is a normalized relational candidate. This paper does not certify formal third normal form for every table; that requires a functional-dependency audit. Neither a table count nor a FK test is a semantic-completeness proof.

## 2. Three kinds of identity

| Identity | What it identifies |
|---|---|
| Dictionary canonical ID | A defined semantic entity, concept, predicate sense or other lexical meaning |
| Definition ID | One immutable revision of that meaning's definition |
| Occurrence/binding ID | A particular Synapse, set, scope, group, link or interpretation-local binding |

The canonical display name is not any of these identities. Alias strings and pronouns remain source mentions or candidate lookup forms. Values use typed representation, with grounded units/concepts where needed. Structural grammar codes such as AGENT and NOT belong to the controlled profile contract rather than requiring an invented lexical entry for every schema label.

The canonical-ID grammar has five lowercase components. Its lemma is separate from human-readable canonical_form. The source specification permits orthographic variants to share an identity but does not permit destructive normalization to conflate different things. [file:1137]

## 3. Source, run and derived-view records

Document identifies the source. SourceVersion preserves immutable wording. SourceSpan addresses a zero-based, half-open character interval. Runs and interpretations bind to exact source versions, so older offsets are not assumed valid in a rewritten version.

IngestionRun records processor/version, policy/version, coverage mode and available model/prompt metadata. It may store one working_text view. SourceSelection partitions the original source into retained/omitted segments with reasons. SourceAlignment maps a derived-view interval to original evidence. The six logical IR views in the workflow paper need not become six independent SQL text stores; their content can be represented by these records, diagnostic artifacts and the native semantic tables.

Run closure rejects incomplete character coverage or illegal modification. Character accounting is not semantic coverage: a processor can retain all text while still fail to extract an important claim. Selection and entailment require separate validation.

## 4. Provisional and established dictionaries

DictionaryNamespace distinguishes PUBLIC, PRIVATE and PROVISIONAL. DictionaryEntry stores canonical ID, normalized lemma, display form, microgloss, language, POS and entry kind. DictionaryDefinition stores immutable definition revisions and origin method/run. DictionaryForm permits multiple spellings and candidate aliases to refer to one entry.

Canonical-ID guards reject illegal component characters and disagreement between an ID and the fields it encodes. They do not establish that the sense was selected correctly. LLM_INFERENCE definitions require a run with model provenance. Adequate support is still required before an interpretation closes.

DefinitionSupport records the specific selected evidence edge in one interpretation. Reading live global evidence links is not the method for reconstructing a historical snapshot.

DictionaryReconciliation records optional later mappings. Accepted mappings require a provisional source and an accepted PUBLIC/PRIVATE target. SAME_ENTITY requires entity definitions; SAME_SENSE requires compatible nonentity kinds. BROADER/NARROWER/RELATED do not authorize identity substitution. The equivalent_dictionary_binding view exposes only accepted equivalence mappings.

A governed new private entry is represented by a new entry/definition plus its support and mapping. No trigger implements real dictionary retrieval, duplicate adjudication or semantic-equivalence reasoning. These are compiler/validator responsibilities.

## 5. Typed semantic-object registry

SemanticObject has exactly one declared kind and a matching subtype: ENTITY, CONCEPT, VALUE, ENTITY_SET, VARIABLE, SYNAPSE, GROUP, SCOPE or LINK. Fixed discriminator FKs prevent wrong subtype kinds; structural closure checks missing subtypes.

Entity and Concept pin compatible definitions. LiteralValue carries a type and representation. EntitySet can record an exact or bounded count without creating fabricated named members. SetMember records known membership. Variable identifies a binder-linked reference rather than an invented real-world entity.

This registry is an integrity device, not a replacement for semantic distinctions. An ENTITY_SET is not a SynapseGroup: one groups referents; the other groups content.

## 6. Mentions, references and participants

Mention preserves the original expression. Reference records an interpretation position and expected kind. ReferenceCandidate lists typed destinations. ReferenceResolution selects an assessment and can name an assertion context. ResolutionEvidence supplies its support.

RESOLVED chooses one candidate. AMBIGUOUS retains at least two. UNRESOLVED and UNASSESSED select none. A new interpretation creates new decision rows rather than mutating a closed interpretation. DictionaryForm does not turn a pronoun or surname into a permanent global equivalence.

NounPhrase separates head concept from referent and preserves source determiner, grammatical number, quantity, definiteness, reference mode and distribution. Quantity distinguishes exact, approximate, bounded, range and vague values. Typed units and numeric forms require semantic compatibility validation beyond storage fields.

Full possessive, deictic, comparative and proportional-quantifier contracts are not implemented merely because a reference_mode field can hold text. Those remain acceptance work.

## 7. Synapse, roles and predicate ownership

A Synapse is one grounded predicate occurrence. SynapseParticipant connects it to a NounPhrase through a closed role or records an explicit gap. PredicateRealization retains original expression, source span, lemma, agreement and recovery basis. PredicationFrame stores local tense/anchor, grammatical aspect, mood, voice, polarity, modality/source, stance, evidentiality, reality status and illocution.

The governing source says predicate identity is required, but a visible verb token is optional. Copular BE plus ATTRIBUTE is not existential EXIST; a passive auxiliary does not become the event predicate; a licensed fragment or event nominal can still instantiate a Synapse. [file:1142]

Stored roles are AGENT, PATIENT, THEME, EXPERIENCER, RECIPIENT, BENEFICIARY, TIME, LOCATION, SOURCE, DESTINATION, MANNER, INSTRUMENT, CAUSE, REASON, ATTRIBUTE. Embedded content is reached by NESTEDIN, not a CONTENT role. [file:1143]

The supplied feature-history document distinguishes identity, situation semantics, surface realization and local frame, and warns against invented larger axis counts. This implementation does not claim to recover the exact historical forty-one-feature or ten-axis inventory. Approval of the complete inventory remains a release gate. [file:1154]

NULL means unknown/unmarked where specified, not automatic present tense or timeless truth. Agreement number is not collection cardinality. Lexical situation type is not grammatical aspect. Shared scope is not copied independently into each hub.

## 8. Composition

The three mechanisms are POINT, CONTAIN and LINK. Groups organize content with an explicit reason and ordering. Membership can recursively target another group. Multiple membership is allowed. CLAIM_COLLECTION is packaging, not implicit AND.

NESTEDIN is a typed semantic link from outer Synapse to inner Synapse, Group or Scope. PRECEDES is distinct from CAUSES. Retraction/supersession links preserve their targets. Links have their own object IDs so they can be qualified by an operator.

ScopeNode/ScopeOperand expresses NOT, POSSIBLE, NECESSARY, CAN, AND, OR, FOR_ALL and EXISTS. QuantifierBinding associates variable and concept restrictor; the scope operand supplies the body. Structural arity and binder checks are not a complete quantifier semantics.

StructuralEdge combines group, scope and NESTEDIN edges. Cycle guards operate across those edge kinds. Independent discourse/reference relationships are not blanket-forbidden because they form cycles.

## 9. Claims, context and evidence

Claim indexes structured content by content_root_id. Readable_rendering is not the authoritative meaning payload. Extraction status is not a truth Boolean. Separate source occurrences remain attributable even if a downstream deduplicated view groups their contents.

AssertionContext distinguishes narration, quotation and reported presentation. It can identify speaker, reporting occurrence and source span. ContextContent records content presentation. This storage permits correct attribution; the full validator/exporter must prevent a reported child from becoming a narrator fact.

Evidence is interpretation-local, with source span or rationale and method. ClaimEvidence, DefinitionSupport and ResolutionEvidence freeze particular supporting relationships. Admission checks require original source evidence for non-rejected claims, selected support for adopted definitions, and evidence for assessed references.

An evidence row's presence does not prove it is adequate. A whole-document span can pass a structural check while being unhelpfully broad. Source entailment remains a separate review task.

## 10. Batch snapshots and gaps

Interpretation records run, source version, optional parent, profile, construction status and resolution status. Its local content is assembled while DRAFT. Only controlled DRAFT-to-SEALED closure is allowed. History rows reject updates/deletes; closed owners reject child insertion.

A later interpretation creates new local bindings and decisions, reusing immutable dictionary definitions and source records as appropriate. This prioritizes intelligible closure over cross-revision semantic-node deduplication. The schema is not a migration of the earlier PostgreSQL design.

InterpretationGap records required unresolved anchors, scope, predicate selection, quantity, alignment and other positions. COMPLETE rejects explicit open gaps and unresolved references/participant positions. PARTIAL preserves them. Unmarked tense alone need not be a gap.

The compiler must recognize and record required gaps. The database cannot discover every missing interpretation from the source. SEALED means structural closure under these checks, not a complete semantic or truth certificate.

## 11. Worked path through the tables

Invented source:

> Dr. Mira Sen said that LR-7 might not operate.

1. SourceVersion stores exact text; SourceSpan identifies supporting wording.
2. IngestionRun, Selection and Alignment record preparation and configuration.
3. Provisional dictionary entries define Sen, LR-7, SAY and OPERATE.
4. Entity bindings and supported references identify participants.
5. SAY and OPERATE are Synapses with source realizations.
6. OPERATE remains reported content. NOT scopes it; POSSIBLE scopes NOT.
7. NESTEDIN joins SAY to the scoped content.
8. Claim indexes the reporting root, context and source support.
9. Closure checks support, decisions, subtypes and scope structure.
10. Projection preserves attribution and possibility rather than exporting unqualified device failure.

The final graph-export step is an acceptance target, not a completed exporter delivered by the DDL.

## 12. Implementation status

The preceding Core 0.2 receipt reports successful installation in SQLite and 29 direct checks, including canonical grammar/component rejection, display/lemma separation, compatible and incompatible mappings, selection closure, evidence admission, explicit gap handling, snapshot immutability and structural cycles. This white paper describes that receipt rather than rerunning it.

Still open: full semantic validator, approved feature inventory, real-document extraction coverage, richer time/quantity/quantification/comparison/exception/participant contracts, dictionary lookup/private-admission processes and faithful graph projections. Their absence means Core 0.2 cannot honestly be called the final final Version 1 schema.

## 13. Complete schema inventory

The following inventory transcribes the published Core 0.2 table/column contract from the conversation. It is not a regenerated DDL or an independent audit of that SQL file. The 45 table names and 237 column names are included to make the paper concrete; precise types, nullability, keys, constraints, indexes and triggers belong to the companion DDL and CSV release.

### `document`

Source document identity.

```text
document_id
title
source_kind
```

### `source_version`

Immutable original wording.

```text
source_version_id
document_id
parent_source_version_id
source_text
```

### `source_span`

Original zero-based half-open character range.

```text
span_id
source_version_id
start_offset
end_offset
```

### `ingestion_run`

Preparation/extraction configuration and closure.

```text
run_id
source_version_id
processor_id
processor_version
policy_id
policy_version
coverage_mode
model_id
model_version
prompt_version
working_text
status
```

### `source_selection`

Explicit retained/omitted source partition.

```text
selection_id
run_id
span_id
decision
reason
```

### `source_alignment`

Derived working-view range mapped to source.

```text
alignment_id
run_id
view_start
view_end
source_span_id
alignment_kind
basis
```

### `dictionary_namespace`

Registered public/private/provisional namespace.

```text
namespace_id
namespace_name
namespace_kind
```

### `dictionary_entry`

Canonical semantic identity; machine lemma separate from display.

```text
entry_id
canonical_id
namespace_id
language_code
canonical_form
normalized_lemma
microgloss
part_of_speech
entry_kind
```

### `dictionary_form`

Candidate alias or variant forms for an entry.

```text
form_id
entry_id
surface_form
language_code
form_kind
source_version_id
```

### `dictionary_definition`

Pinned immutable meaning revision and origin.

```text
definition_id
entry_id
entry_kind
revision_number
definition_text
definition_status
origin_method
origin_run_id
supersedes_definition_id
```

### `interpretation`

Explicit batch semantic snapshot.

```text
interpretation_id
run_id
source_version_id
parent_interpretation_id
profile_code
status
resolution_status
```

### `semantic_object`

Typed registry of snapshot-local structures/bindings.

```text
object_id
interpretation_id
object_kind
```

### `entity`

Particular referent bound to ENTITY definition.

```text
object_id
object_kind
definition_id
definition_kind
```

### `concept`

Concept bound to CONCEPT definition.

```text
object_id
object_kind
definition_id
definition_kind
```

### `literal_value`

Typed value; units pinned where applicable.

```text
object_id
object_kind
value_type
lexical_value
unit_definition_id
```

### `entity_set`

Referent set, including stated unenumerated cardinality.

```text
object_id
object_kind
head_definition_id
cardinality_operator
cardinality_value
exhaustiveness
```

### `set_member`

Known membership; does not fabricate unnamed members.

```text
set_id
member_entity_id
```

### `variable`

Quantifier-bound referent.

```text
object_id
object_kind
binder_scope_id
```

### `mention`

Original mention including aliases/pronouns.

```text
mention_id
interpretation_id
span_id
mention_kind
```

### `reference`

Typed reference position.

```text
reference_id
interpretation_id
mention_id
expected_kind
```

### `reference_candidate`

Candidate destination.

```text
candidate_id
reference_id
target_object_id
```

### `reference_resolution`

Selected snapshot decision and applicable context.

```text
reference_id
decision
selected_candidate_id
context_id
basis
```

### `quantity`

Exact/bounded/range/approximate/vague quantity.

```text
quantity_id
interpretation_id
quantity_kind
lower_value
upper_value
unit_definition_id
source_form
```

### `noun_phrase`

Nominal participant semantics.

```text
noun_phrase_id
interpretation_id
mention_id
head_definition_id
reference_id
quantity_id
determiner_form
grammatical_number
definiteness
reference_mode
distribution
```

### `thematic_role`

Closed fifteen-role grammar.

```text
role_code
description
```

### `synapse`

Required grounded predicate occurrence.

```text
object_id
object_kind
predicate_definition_id
predicate_kind
situation_type
hub_family
```

### `synapse_participant`

POINT: role to participant or explicit gap.

```text
participant_id
synapse_id
role_code
position
noun_phrase_id
gap_reason
```

### `predication_frame`

Local qualifiers; unknown/unmarked values stay NULL.

```text
synapse_id
tense_relation
temporal_anchor_reference_id
grammatical_aspect
mood
voice
polarity
modality
modality_source_reference_id
assertion_status
evidentiality
reality_status
illocution
```

### `predicate_realization`

Source predicate realization, agreement and recovery.

```text
realization_id
synapse_id
span_id
surface_form
lemma
realization_kind
finiteness
agreement_person
agreement_number
recovery_basis
```

### `synapse_group`

CONTAIN: recursive content organization.

```text
object_id
object_kind
group_kind
ordering
group_reason
```

### `group_member`

Membership and group-relative order.

```text
group_id
member_object_id
ordinal
```

### `scope_node`

Addressable semantic operator.

```text
object_id
object_kind
operator_code
operator_source_reference_id
```

### `scope_operand`

Ordered operator operand.

```text
scope_id
operand_position
operand_object_id
```

### `quantifier_binding`

Binder/restrictor; body supplied through scope operand.

```text
scope_id
variable_id
restrictor_definition_id
```

### `link_type`

Seeded composition relation vocabulary.

```text
link_code
family
description
```

### `semantic_link`

LINK: typed relationship including NESTEDIN.

```text
object_id
object_kind
link_code
source_object_id
target_object_id
method
```

### `assertion_context`

Narration, quotation or reported presentation.

```text
context_id
interpretation_id
context_kind
parent_context_id
speaker_reference_id
reporting_synapse_id
source_span_id
```

### `context_content`

Content presented in a context.

```text
context_id
content_object_id
```

### `claim`

Claim IR index over semantic content roots.

```text
claim_id
interpretation_id
content_root_id
context_id
readable_rendering
extraction_status
```

### `evidence`

Snapshot-local support/rationale.

```text
evidence_id
interpretation_id
span_id
method
rationale
```

### `claim_evidence`

Specific claim/support edge.

```text
claim_id
evidence_id
```

### `definition_support`

Selected definition/support edge.

```text
interpretation_id
definition_id
evidence_id
```

### `resolution_evidence`

Specific reference-assessment/support edge.

```text
reference_id
evidence_id
```

### `dictionary_reconciliation`

Later dictionary mapping with type and evidence.

```text
reconciliation_id
interpretation_id
provisional_definition_id
established_definition_id
mapping_kind
decision
evidence_id
```

### `interpretation_gap`

Explicit required unresolved interpretation.

```text
gap_id
interpretation_id
gap_kind
object_id
reference_id
span_id
reason
status
resolution_evidence_id
```

## 14. Views and operational boundaries

| View | Purpose |
|---|---|
| structural_edge | Group/scope/nesting adjacency for structural checks |
| used_definition | Definitions adopted by a snapshot and requiring support |
| equivalent_dictionary_binding | Accepted identity/sense equivalences, excluding broader/related mappings |

The physical script enables foreign keys; every later SQLite connection must enable them too. Use controlled transactions and protect write/trigger permissions. Historical deletion and arbitrary correction are not supported as administrative shortcuts.

The design can later add operational validation receipts, provenance manifests or deployment coordination where needed. Those extensions should not change dictionary identity or compositional meaning. Privacy/retention obligations also require a declared deployment policy; append-only history is not itself that policy.

## 15. What would make this final?

A final Version 1 release needs a declared scope and complete requirement-to-test traceability. Every mandatory pattern must have encoding, validation, positive/negative fixtures, reconstruction and faithful projection. Genuine source ambiguity can produce a valid partial interpretation; an unsupported promised pattern is a release defect.

The final release package must synchronize full DDL, column dictionary and Markdown documentation. It must distinguish database guards, semantic validation and external verification. Table count and passing a controlled fixture are not sufficient acceptance criteria.

This paper establishes an implementation baseline, not another architectural redesign. The next schema revision should close identified contracts and demonstrate them; it should not rename the same ideas or add infrastructure merely to look more complete.

## Conclusion

The claim-centered reframe is implemented as an explicit interface over grounded Synapses and composition, not as a flat list of unverifiable text strings. Source, interpretation, identity, occurrence, context, evidence and projection remain distinct. This makes the system inspectable and supports bounded simplification without silent semantic loss.

Core 0.2 is the current concrete candidate. Its remaining work must be completed before describing it as final.
