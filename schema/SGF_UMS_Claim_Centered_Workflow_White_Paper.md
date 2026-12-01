# From Original Prose to Grounded Knowledge
## The Claim-Centered SGF–UMS Workflow

Document revision: 1.0, 8 October 2026.
Architecture snapshot: the claim-centered workflow developed in the conversation; companion implementation description: UMS Core 0.2.
Status: architectural white paper. This document does not declare the implementation universally complete or golden.

> **Historical design record — 8 October 2026.** This paper predates the pipeline this
> repository ships: its six intermediate views do not map one-to-one onto the stage list, and
> it grounds dictionaries before claims where the build grounds after materialisation. Read it
> for the reasoning — attribution, scope, and the refusal to invent — which is argued well here.

## Abstract

The Symbol Grounding Framework (SGF) and Universal Meaning Substrate (UMS) separate prose presentation from explicit, source-grounded semantic representation. An immutable source is prepared according to a declared coverage policy. Assessed aliases can be rendered using canonical surface forms, and resolved pronouns can be rendered using their referents. These readable intermediate views retain alignment to the original source. Semantic entities, concepts, predicates and other lexical components are bound to dynamically created provisional dictionary definitions and canonical identifiers. Claim extraction and decomposition produce a Claim IR that preserves attribution, scope, quantity, time, dependencies and unresolved interpretation. Semantic compilation expresses this content using Synapses, role-bound participants, recursive SynapseGroups, scope and typed links. Optional later reconciliation binds provisional definitions to compatible public or private dictionary entries or admits supported new entries into a private dictionary. Validation and relational materialization produce a UMS interpretation from which declared knowledge-graph and other projections are derived.

The contribution of this reframe is a clearer compiler interface, not a promise that summarization removes semantic complexity. The source remains evidence; the IR remains an interpretation; dictionary reconciliation is not truth verification; and graph export is a projection rather than a replacement for the canonical substrate.

## 1. What we are building

UMS is the semantic storage substrate. SGF is the interpretation and compilation discipline that supplies structured content to it. The immediate prose workflow targets text-only edited material and claim-centered representations. Source adapters may later handle other genres. Structured upstream records can use compatible mappings without an artificial prose detour; a universal transactional mapping has not been certified by this paper.

The user-facing explanation is:

> Preserve the original. Select substantive content. Make references explicit where justified. Define the intended meanings. Extract source-grounded claims. Compile their structure. Store the interpretation. Project it for a purpose.

Nothing in that sequence makes an extracted assertion an established real-world fact.

## 2. The end-to-end workflow

```text
Original source + immutable source version
    ↓
Preparation and coverage selection
    ↓
IR-P: prepared, aligned source view
    ↓
Entity/alias assessment
    ↓
IR-E: canonical-surface working view
    ↓
Pronoun and other reference assessment
    ↓
IR-R: reference-explicit working view
    ↓
Provisional definitions and canonical-ID bindings
    ↓
IR-G: grounded annotations and dictionary
    ↓
Claim extraction, refinement and decomposition
    ↓
IR-C: source-grounded Claim IR
    ↓
Synapse and composition compilation
    ↓
IR-S: structured semantic representation
    ↓
Optional established-dictionary reconciliation
    ↓
Validation and UMS materialization
    ↓
Declared graph, query and readable projections
```

The IR names are explanatory names for this paper, not new independent storage systems. They are aligned views and records in one interpretation bundle. A processor may generate several in one pass. Early preparation can propose claim candidates; final claim refinement occurs after enough reference and grounding context is available. Dictionary reconciliation can occur before or after draft materialization, but acceptance and adopted bindings must be explicit.

This is a staged architecture, not a rigid one-way algorithm. A quotation context can clarify a reference. A dictionary candidate can change a sense assessment. A later source correction can require a new interpretation. Ground early and refine iteratively.

## 3. Stage zero: preserve source and provenance

Store the original text without destructive replacement. Record an immutable version, a document identity, and character spans. Source offsets and derived-view offsets are different coordinate spaces. A rewritten sentence must not be assigned original offsets merely because it conveys similar content.

Capture processor/version, preparation policy/version, coverage mode and available model/prompt metadata. Source fidelity, interpretation completeness, external truth and operational acceptance are distinct dimensions.

The original source is not discarded when the normalized view becomes easier to read or process. The semantic compiler can return to it throughout the pipeline.

## 4. IR-P: preparation and claim-candidate distillation

Preparation removes expendable presentation or consolidates repetition under a declared policy. Dense edited prose ordinarily receives broad coverage; conversational material may receive selective extraction. Genre is a routing hint, not proof that a passage is substantive or disposable.

Retain attribution, uncertainty, negation, conditions, exceptions, measurements and the context needed by references. Before aggressive removal, inspect the original for dependencies. A question, denial or correction may supply necessary meaning despite its apparent lack of standalone factual content.

Record retained and omitted source spans with reasons. Preparation is not a license to delete every sentence outside a guessed thesis. A selective result is not presented as an exhaustive source compilation.

IR-P can contain preliminary claim candidates. They are not yet necessarily decontextualized, grounded, or ready for materialization.

## 5. IR-E: alias assessment and canonical-surface rendering

Detect mentions and candidate identity clusters. Where supported, map aliases and descriptions to a chosen formal canonical display form. If no official or sufficiently supported formal name is available, retain a document-local referent rather than inventing one.

A canonical surface form is not the canonical semantic identity. It is a preferred readable label. Other people or objects can share that label. The identity assessment must remain explicit.

For example, an invented source might use “Dr. Mira Sen,” “Dr. Sen,” and “Sen.” When those mentions are assessed as the same person, the working view can print “Dr. Mira Sen” in their place. Its mention map records each original span and the assessment behind the rewrite.

Alias strings are lookup candidates, not universal substitution rules. A surname that refers to one person in one passage can refer to another in a later passage.

## 6. IR-R: reference resolution without forced certainty

Assess pronouns and other referring expressions using original context, speaker frames, nearby mentions and semantic structure. Expand only resolved references. Outcomes are RESOLVED, AMBIGUOUS, UNRESOLVED or UNASSESSED.

```text
Resolved:
    “She inspected it.”
    -> “Dr. Mira Sen inspected the LR-7 prototype sensor.”

Ambiguous:
    “Sen spoke with Ortiz after she inspected the sensor.”
    -> Inspector candidates: Sen or Ortiz; no selected referent.
```

The second case does not become a confidently named inspection simply to eliminate a pronoun. An unresolved reference is not an entity named “she.” A quoted “I” depends on its speaker context. A grammatical dummy such as “it” in a weather expression is not automatically a thing in the world.

References also target occurrences and content. “The maneuver” can select one predication occurrence; “that explanation” can select a qualified causal expression. Expanding names alone cannot handle those references.

The reference-explicit prose is a derived diagnostic view. The resolution records are authoritative for the working interpretation, and the source remains its evidence.

## 7. IR-G: provisional dictionary grounding

As semantic items are encountered, an LLM can propose their contextual meaning. Each adopted proposal creates or selects a defined entry in the provisional dictionary. Dictionary creation is dynamic; it need not wait for an established public entry.

A provisional entry includes canonical form, normalized lemma, microgloss, language, part of speech or kind, namespace, definition, origin method/run, supporting evidence and status. Multiple interpretations can remain candidate bindings.

The project's canonical-ID grammar is:

```text
iso_language.lemma.microgloss.part_of_speech.namespace
```

Its machine components are lowercase. The readable display name is separate from the normalized machine lemma. Orthographic variants may share an identity; different meanings must not be collapsed by lossy normalization. [file:1137]

Illustrative provisional entries:

```text
en.dr_mira_sen.fictional_director.noun.document
en.lr_7.prototype_sensor.noun.document
en.bank.water_land_edge.noun.document
en.bank.aeronautic_maneuver.verb.document
```

These examples are document-local proposed definitions, not claims that a public repository already contains those records. The full definition establishes the proposed meaning; the microgloss supplies a terse disambiguator.

“Ground everything” means every adopted lexical meaning and semantic identity has a defined binding. It does not mean assign lexical dictionary entries to every punctuation mark, schema key or occurrence UUID. Numeric literals use typed values; units and lexical concepts are grounded. Occurrence IDs identify particular structures and point to their grounded predicate definitions.

An LLM-generated identifier without a definition is not grounding. A syntactically valid ID without adequate evidence can still be an incorrect interpretation.

## 8. IR-C: source-grounded claims

A claim record contains an inspectable rendering, structured content or a content-root reference, source support, assertion context, interpretation status and explicit dependencies where needed.

Decomposition separates assertions without detaching their modifiers or shared occurrences. Birth year and birth place qualify one birth occurrence; they do not require several different birth events. A claim can span source sentences, and a source sentence can contain several claims.

A collection retains distinct source occurrences even if a deduplicated view groups equivalent propositions. Assertion attribution remains separate from real-world verification. A claim can be faithfully extracted and false.

Important relationships include support, challenge, qualification, correction and withdrawal. Do not infer support merely because two claims occur near each other. Group packaging does not imply logical conjunction.

## 9. IR-S: Synapses and composition

A Synapse represents one predicate-centered predication: required predicate identity, role-bound participants, local frame, source realization and provenance. Its hub is a predicate, usually a verb; a visible verb token is not required. The supplied hub specification distinguishes copular BE, existential EXIST, pseudo-copulas, passive auxiliaries, event nouns and licensed recovery. [file:1142]

The closed fifteen roles are AGENT, PATIENT, THEME, EXPERIENCER, RECIPIENT, BENEFICIARY, TIME, LOCATION, SOURCE, DESTINATION, MANNER, INSTRUMENT, CAUSE, REASON, ATTRIBUTE. Embedded content uses NESTEDIN, not a CONTENT role. [file:1143]

POINT binds participants. CONTAIN creates recursive groups. LINK expresses typed relationships. Explicit scope preserves negation, possibility and other operators. A group of groups requires no new table per level. A qualifier's semantic scope determines whether it belongs locally or on a larger scope structure. Predicate identity, situation semantics, surface realization and local frame are distinct owners, not one undifferentiated feature bag. [file:1154]

A claim may be represented by one Synapse or a composed structure. The Claim IR and Synapse representation are therefore different levels of one interpretation, not rival meaning stores.

## 10. Later dictionary reconciliation: optional lookup, mandatory defined meaning

A local-only compile may retain adequately supported provisional/private definitions. Established lookup is optional according to the profile or deployment policy. Defined bindings are not optional.

When reconciliation is enabled, retrieve candidates from Synapedia and applicable private dictionaries in a declared priority order. A spelling match is insufficient. Compare identity, intended sense, definition, kind and context.

Outcomes are a compatible established match, a supported new private entry, or unresolved candidate interpretations. New private entries require duplicate/conflict checks and evidence. No match does not itself prove that an LLM definition should be accepted.

SAME_ENTITY and SAME_SENSE can support equivalent bindings when justified. BROADER, NARROWER and RELATED remain relationships; they do not authorize identity substitution. Preserve the mapping decision and earlier definition pins. Reconciliation does not silently rewrite a closed interpretation.

## 11. Validation and materialization

Validation has several boundaries: original-to-working-view fidelity; source-to-claim fidelity and coverage; claim-to-semantic-structure fidelity; dictionary compatibility; and projection fidelity.

Database constraints check shape, ownership and referential integrity. Semantic validation checks the source-licensed roles, scope, references, quantities, time and composition. External verification assesses truth; it is not performed merely by creating a dictionary entry or sealing a snapshot.

Materialization can assemble a draft interpretation while the compiler works. Accepted closure follows validation. PARTIAL retains explicit unresolved requirements; COMPLETE must not be obtained by guessing missing anchors or referents.

## 12. Graph projection

UMS is the canonical semantic substrate. An RDF or property-graph export is a declared projection with a purpose and loss policy. Exporters must preserve—or explicitly disclose omission of—identity, attribution, scope, evidence, time and quantities.

A report of a possible cause must not become an unqualified CAUSES edge. A compact query view can be useful without replacing the contextual canonical representation. Graph answers should be checked against source-supported acceptance questions.

## 13. Complete invented walkthrough

Original:

> Okay, let me back up. Dr. Mira Sen directs Lumen Research Laboratory, or LRL. The lab tested a prototype called LR-7. Anyway, Dr. Sen said it might not operate. “I have not confirmed that prediction,” she added. That's basically it.

IR-P removes conversational framing but retains the laboratory alias, prototype description, reporting and uncertainty.

IR-E expands assessed aliases: LRL and the lab become Lumen Research Laboratory; Dr. Sen becomes Dr. Mira Sen.

IR-R expands the device reference `it` to LR-7 and the quoted `I` to its speaker. `She` in the reporting clause resolves to Sen. The prediction reference targets the specific possible-nonoperation content, not the predicate word operate.

IR-G defines provisional identities and the relevant predicate senses. It preserves uncertainty; no public match is assumed.

IR-C contains the directorship claim, laboratory testing claim, Sen's reported possibility, and Sen's reported non-confirmation. Each has source support.

IR-S encodes:

```text
SAY(Sen) --NESTEDIN--> POSSIBLE(NOT(OPERATE(LR-7)))
SAY(Sen) --NESTEDIN--> NOT(CONFIRM(Sen, that content))
```

This readable shorthand abbreviates grounded participants and explicit links. The original source is not altered, and the claim about non-confirmation remains attributed to Sen.

## 14. Relationship to the current implementation

Core 0.2 provides ingestion_run, selection and alignment records; dictionary entries/definitions/forms/reconciliation; references; claim roots; Synapses; groups/scopes/links; evidence; explicit gaps; and closed interpretation snapshots.

The implementation receipt in the preceding conversation reports successful SQLite installation and 29 direct checks. This paper does not rerun that artifact or extend the receipt to corpus interpretation quality.

The remaining acceptance work includes full semantic validation, approved feature inventory, richer quantitative/temporal/comparison/exception/reference semantics, real-document coverage and faithful graph export. The workflow is converged as an architectural baseline. The implementation is not yet a final universal schema.

## Conclusion

The claim-centered reframe provides an intelligible entrance to UMS without abandoning dictionary grounding or compositional meaning. Prepared prose, normalized names, reference-explicit views, provisional dictionary annotations, Claim IRs and Synapse structures are coordinated layers. Each makes interpretation more explicit while preserving its relationship to the source.

The durable principle is: simplify presentation, not the qualifications that make the content mean what it means.
