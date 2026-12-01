# SGF: The Pipeline — Prose → 3NF Ledger → Prose

*What we actually build, how meaning flows through it, and where the design is still open. The owner's design docs are the authority. The code in `code/` is the old system: it did not work, and this document replaces it. Some snippets are worth borrowing; the modules are not the standard.*

*Revision 2026-10-26: integrates the **bursting contract** — language as compression, decompression into atomic claims, and the anchor key that carries fused-phrase binding across the sentence boundary.*

---

## Abstract

**Thesis.** Natural language compresses. A sentence like "Bob gave his girlfriend Ava a small red very interesting book about astronomy" packs six facts into twelve words because speech is expensive. A relational database cannot store compressed prose — 3NF forbids it. So the pipeline's job is to **decompress prose into atomic claims, store them in normal form, and re-compress them into fluent prose on the way out** — then measure whether the round trip lost anything.

**The wager.** A claim is the right grain of meaning: smaller than a sentence (a sentence holds several claims), larger than a word (a word names no participants). Store every claim as a *predication* — one verb hub, its participants bound to fifteen closed thematic roles — and the meaning is fully addressable, queryable, and correctable.

**The discipline.** Python does accounting (segmentation, parsing, offsets, validation, SQL). An LLM does language knowledge (sense disambiguation, attachment, role adjudication, prose realization) and nothing else. Where neither can decide honestly, the pipeline emits a **legal gap** rather than a guess. A gap that is named can be closed; a gap papered over with a default corrupts every query downstream.

**The proof.** Every stage's output is frozen and stored with its lineage. The rehydrator reads the ledger and **never the source text**, so a round-trip score means something: if the rehydrated prose loses a claim the source asserted, the compile was wrong — and the lineage says which stage dropped it.

**What "done" means.** A ledger where every meaning the source asserted is a row, every row traces to a span, every uncertain decision is marked as uncertain, and rehydration from the ledger alone reproduces the meaning without reproducing the wording.

---

## The axioms — the seven things this model assumes

Everything in this document follows from seven statements. They are assumptions, not theorems: nothing proves them, and a coder who rejects one should stop and say so, because the rest of the design is built on them. They are stated *before* the argument because an unstated axiom gets violated silently — and every one of these has already been violated once in this project's history.

The set is deliberately short. An axiom that is an instance of another axiom dilutes the set and invites contradiction. Where a claim was a corollary, it is written as a corollary.

### A1 — Verbs are action or stative. Nothing privileges action.

A verb hub may be *give* (an event) or *be* (a state). Both are hubs. The pipeline must not treat action as the default and stative as the exception.

*The ambiguity this resolves:* the documentation's diagrams showed only action verbs as hubs, so an LLM reading them inferred that "Bob is cold" had no hub and dropped the claim. The schema already seeds `state`, `property`, and `existence` in `synapse_kind_type`; the diagrams did not show them. Fixing the diagram is the fix.

### A2 — Predication asserts; entity refers. Only the predication can be true or false.

A predication is a claim: "Bob gave Ava a book" is either true or false. An entity is a thing that can be pointed at: *Bob* is neither true nor false, it simply denotes. A document's meaning lives in its predications; its entities are the participants those predications bind.

*Corollary A2a — An entity is a point, not a cluster.* The "star" you see when you join many claims to one entity is a *query result*, not a stored structure. The entity row is one row. Its apparent richness is the set of predications pointing at it. Do not build a second object to hold "everything about Bob."

*Corollary A2b — Compression is decompressed.* If only predications assert, and a sentence asserts several things, then a sentence must yield several predications. This is why bursting exists. It is not a formatting preference; it follows from A2.

*The ambiguity this resolves:* whether an entity "contains" its claims. It does not. It is the target of them.

#### The atomic-unit test — how you know a predication is the right grain

A2 says a predication asserts. It does not yet say *how large* a predication should be, and without that, "burst the sentence" is advice rather than a criterion. The criterion is one sentence, and it settles every burst decision the pipeline makes:

> **A thing is atomic if it is the smallest thing that can be wrong on its own.** Not the smallest thing. *Wrong on its own.*

Smallness is not the criterion, and chasing it produces a different and worse answer. The test is whether you can point at the unit and say "this could be false while its neighbours stay true." Run it against the five candidate grains:

| Candidate unit | Can it be wrong on its own? | What bursting to it costs |
|---|---|---|
| **Word** | No. "gave" is neither true nor false; a word asserts nothing. | Nothing to burst — but also nothing to check. A word cannot carry a claim, so it cannot lose one. |
| **Clause** | Yes. "Bob gave Ava a book" is false if he sold it. | **This is the grain.** It can be wrong, and it is wrong about exactly one thing. |
| **Sentence of three clauses** | Partly. "Bob gave Ava a book, and he was late, and she was pleased" is false if *any* conjunct fails — so a false sentence hides which conjunct lied. | Two sound claims held hostage by one bad one. The score cannot say which. |
| **Paragraph** | Only by accident. A paragraph is false only when every sentence in it is false. | Every claim held hostage by every other claim. Round-trip loses the ability to attribute loss. |
| **Document** | Almost never. A document is a set of claims and is "false" only in the sense that all of them are. | The whole point of provenance, gone. |

The table is the argument for A2's corollary, and it is worth reading from the bottom up. **Every grain larger than the clause fails for the same reason**: it cannot be wrong about one thing, so when it comes back changed, nothing tells you *what* changed. That is not a formatting preference — it is the difference between a score that localizes loss and a score that only detects it.

The corollary runs the other way too, and it is the reason bursting is not a licence to over-split. **Every grain smaller than the clause cannot be wrong at all**, so bursting below the clause does not buy precision — it buys a row that can never fail a check. A ledger of word rows would round-trip at 100% and mean nothing. That is the same defect the "green is not the same as correct" argument names elsewhere in the project: an assertion that cannot fail is not a test.

*So the criterion in practice:* when a burst decision is genuinely contested, do not ask "is this one fact or two?" Ask "**if I keep this fused, which two claims would share a single truth value?**" If the answer is "none — they fail independently," keep it fused. If the answer is "the first could be false while the second is true," burst it. The fused phrase's anchor key (§"The anchor key — document-scoped, phrase-scoped") is what preserves the binding when you do.

*What this criterion does not decide:* it does not tell you whether "his girlfriend Ava" is one claim or two. Identity (*Ava is his girlfriend*) and possession (*Ava is his*) fail together in ordinary usage — if she stops being his girlfriend, the possession usually goes too — so the honest answer is that this case is a judgment call and the anchor key records the ambiguity rather than resolving it. That is why the burst decision is L8-safe (§"L8-safe framing — the burst decision is LLM judgment"): the test narrows the question to something a model can answer, but it does not eliminate the judgment.

### A3 — One referent, many surfaces. Every mention binds to one entity.

A person appears as "Rev. Dr. Martin Luther King, Jr.," "Dr. King," "MLK," "the civil rights leader," and "he." That is one referent and five surfaces. Every surface — proper name, alias, title form, definite noun phrase, pronoun — resolves to one entity row. Unresolved mentions are marked unresolved; they are never left as bare tokens.

*The ambiguity this resolves:* whether "Beethoven" and "Ludwig van Beethoven" are one entity or two. In the last measured run they were **two entities with two canonical IDs** — 57 entities for 57 surfaces, a 1:1 alias table. That is the alias-map defect, and A3 is the statement it violates.

### A4 — A specific instance is an entity, named or not.

"Bob's car" is not any car. It is one particular car, and it gets its own entity row even though it has no proper name. The same applies to "the book Bob gave Ava" and "the house on the corner."

*The ambiguity this resolves:* whether unnamed referents live in the ledger at all. They do. `entity.canonical_label` is NOT NULL and can hold "Bob's car"; `mention_kind` includes `NOMINAL` for exactly this case.

*The tension worth knowing:* an unnamed entity is often identified *by a claim about it* — "Bob's car" is that car *because it is Bob's*. So the entity row can be thin (just a label) while its identity lives in the claims pointing at it. That is A2a working, not a contradiction. It also means **the concept/instance distinction matters**: "car" as a kind and "Bob's car" as an instance are different rows, joined by `INSTANCE_OF`. In the last run all 57 entities sat in namespace `document` with no `INSTANCE_OF` edge — the distinction exists in the schema and was not used.

### A5 — Existence is presupposed by reference. Emit `EXISTENCE` only when existence is the claim.

When you say "Bob gave Ava a book," you have already committed that Bob exists by referring to him. Emitting "Bob exists" as a separate claim is redundant, and worse, unfalsifiable: the sentence does not say it, it presupposes it. Do not emit existential claims for referring expressions.

But "A house exists" / "There is a house" *is* a real existence claim — there is no prior referent to presuppose; the sentence introduces the thing and asserts its existence in one move. That is when `EXISTENCE` earns its row.

*The ambiguity this resolves:* whether bursting should produce "Bob exists. Ava exists. A book exists." alongside "Bob gave Ava a book." It should not. This is a Kant/Frege position — existence is not an ordinary predicate — and it is the reason the pipeline's deconstruction does not degenerate into an infinite regress of existence claims.

### A6 — Every canonical ID names its kind, not just its word.

`en.bank.financial_institution.noun.wordnet` says *bank*, a noun, in WordNet's sense. It does not say whether the bank is an *Artifact*, an *Organization*, or a *Place* — and that matters, because an organization can be an AGENT and a place cannot. The ID's namespace carries the sort, so role assignment has something to check against.

*The ambiguity this resolves:* whether "can a bank be an AGENT?" has an answer. Without the sort it does not. With it, the answer is "yes if the sort is Organization, no if it is Place." This is the *only* piece of upper ontology this design needs — a small closed sort vocabulary on the dictionary layer. See "Ontology: what we need and what we refuse" below.

### A7 — Meaning survives round-trip; surface form may differ.

If the tabular form loses a salient feature the source asserted, the deconstruction was wrong. If rehydration reproduces the meaning in different words, the round trip succeeded. Word choice is not the test; claim survival is.

*The ambiguity this resolves:* how to score fidelity. The evaluator measures it — and when it disagrees with intuition, the evaluator wins. This is the only axiom that is *testable*, and that is why the whole project's evidence rests on it.

### What the axioms deliberately do not say

- **Nothing about ontology layers.** A6 gives the sort tag; it does not license an upper-ontology import. See below.
- **Nothing about "a predication is always a verb."** Some hubs are stative (`BE`, `HAVE`), some are existential (`EXIST`). A1 covers the range; A2 covers the assertion. The hub is whatever carries the claim.
- **Nothing about world knowledge.** "Bob is human; humans are male or female" is dictionary knowledge, not a document claim. A2's distinction between predication and entity is the *reason* world knowledge stays out of the ledger: putting it in makes the document's claims indistinguishable from things the document never said.

### Is this an axiom set or a constitution?

Both — but the difference matters for how strictly it binds.

**Axioms** (this section) are *assumptions about what meaning is*. They are not up for a vote; they are what you accept when you accept the model. Reject A2 and you are not building this system; you are building an entity-centric graph and should go do that instead.

**Laws** (see *The laws* later in this document) are *operational constraints that follow from the axioms*. The sixteen structural laws, the seven non-entailment laws, the closed vocabularies — these are enforceable, testable, and each one traces back to an axiom or a measurement. A law can be added or retired when evidence changes; an axiom cannot.

So the doc has both sections, and they are not redundant: the axioms say *what the model is*, the laws say *what the code must not do*. A coder who understands only the laws will produce conforming rows that violate the model. A coder who understands only the axioms will not know what to type. Both sections exist for that reason.

### Does this require a DDL change?

**No — not from the axioms.** Every axiom above is either already supported by the schema or already documented in it:

| Axiom | Schema support | Status |
|---|---|---|
| A1 verbs are action or stative | `synapse_kind_type` seeds `state`, `property`, `existence` | present, **unpopulated** |
| A2 predication asserts, entity refers | `synapse` vs `entity` | present |
| A2a entity is a point | `entity` row + POINT joins | present |
| A3 one referent many surfaces | `entity_alias.alias_kind`, `mention_resolution` | present, **1:1 in practice** |
| A4 instance is an entity | `entity.canonical_label` NOT NULL, `mention_kind` has `NOMINAL` | present |
| A5 existence presupposed | `EXISTENCE` kind seeded | present |
| A6 ID names its kind | canonical ID has namespace; sort is not in the ID | **partial — needs the sort tag** |
| A7 meaning survives round-trip | the round-trip evaluator | present |

The gaps are **population gaps**, not schema gaps: stative kinds seeded and never used; alias table 1:1; `reference_mode` NULL on 43/43 entities; `INSTANCE_OF` never emitted. Those are pipeline defects and are tracked in the implementation plan. The only genuinely additive proposal from this discussion is three nullable columns (`entity.sort`, `synapse.state_persistence`, `synapse.presentational`), and that is a **minor, additive migration** — same risk profile as the `negation_scope_start/end` columns added in round 28. No table moves, no join is added, no layer is introduced.

### Ontology: what we need and what we refuse

The word "ontology" does three jobs, and only one of them requires anything from us.

| Job | What it is | Status |
|---|---|---|
| **Lexical semantics** | Word senses and their relations — "calico cat" is a kind of "feline" | **Already have it.** WordNet *is* a taxonomy; its hypernym edge is your `IS_INSTANCE_OF`. Do not duplicate it — dereference it through the canonical ID pointer. |
| **Upper ontology** | The top-level furniture — Entity, Event, State, Agent, Artifact, Location | **Refuse the import; keep the tag.** Adopting BFO or SUMO means adopting *their* commitments (BFO's continuant/occurrent split is not your predication/entity split), and reconciling them costs more than it returns. A 12-value closed `sort` vocabulary covers the need. |
| **Domain ontology** | Field-specific structure — "disease IS_A condition" for medicine | **Out of scope.** Domain users bring their own. |

**The layer stack, cleaned up.** "Dictionary layer (tbox) and knowledge layer (abox)" is nearly right; the third layer is small enough to be a column, not a layer:

| Layer | Holds | In this system |
|---|---|---|
| Lexical | words, senses, synonyms, hypernyms | `synapedia.db` (read-only), private dictionaries |
| Sort | the 12-value kind tag | one nullable column — **not a layer** |
| Knowledge | the document's claims | `synapse`, `entity`, `document` |
| World knowledge | "Bob is human" | **deliberately absent** |

**The rule that keeps them apart: the ledger records what the document asserts; the dictionary records what the world knows.** A document's claim "Bob is a doctor" belongs in the ledger. "Doctors are humans" belongs in the dictionary. Merging them produces a ledger you cannot audit, because you can no longer tell what the source actually said. This is also why **grounding is optional and upgrade-only** — see "GROUNDING" below: it changes a namespace, never a claim.

**Answer to "do we need existential statements / ontology? strongly, mildly, or optional?"** — *Mildly, and not in version one.* The pipeline's job is to record what a document asserts, and the fifteen-role grammar already assigns roles without needing to know whether Bob is an `Agent` in BFO's sense. The one real need is A6's sort tag: "can this thing be an AGENT?" needs a category to answer. That is one column. Everything beyond it is optional, and adopting an upper ontology now would be over-engineering — you would be reconciling two vocabularies before you had measured a single benefit.

#### Five words that get used for one thing — and which one this document means

The layer stack above is correct, but "layer" is not the only word this document uses loosely. Five words are routinely used for five different jobs, and in this document the word **"ledger"** is used for at least three of them. That collision matters because a reader who hears "ledger" and thinks "graph" will query the wrong store, and the wrong store cannot answer the question they are asking — it will return a confident row instead.

| Word | The job it actually does | The one question only it answers | Failure mode when it stands in for another |
|---|---|---|---|
| **Semantic layer** | The meaning representation — what a claim *is*, before storage | What does this mean, stripped of wording? | Treated as storage: you get a schema that stores structure and cannot say what was asserted. |
| **Ontology** | The vocabulary and its commitments — the sorts and their relations | What kinds of thing exist here, and how do they relate? | Treated as the ledger: you get entailment where you wanted record-keeping (see "Ontology: what we need and what we refuse"). |
| **Graph** | A projection — nodes and edges built *from* the ledger | What is near what? | Treated as canonical: you lose stance, negation, and correction, and the loss is silent. |
| **Retrieval** | Candidate generation — finding things that might answer | What might be relevant? | Treated as evidence: nearness is not satisfaction. A close match is a *candidate*, and a candidate is a different kind of object from an answer — evidence carries a source, an authority, and a time, and similarity carries none of the three. See "What the ranking cannot do" in the neighbouring retrieval essay; this document has no such section. |
| **Ledger** | The record — what was asserted, by whom, on what standing, with what gaps | **What did this system believe, and when did it stop believing it?** | Treated as a graph: you get the current value and lose the change history. |

The ledger's question is the one that separates it from all four others, and it is a *pair* of questions: what did this system believe, **and when did it stop**. A store that can answer the first and not the second is not a ledger — it is a table that silently overwrites. That is the whole reason the ledger keeps its rows instead of updating them.

**Where "ledger" is used loosely in this document, and what each use means:**

- "The 3NF ledger" (the abstract, the one-sentence version) — **the whole store**: `synapse`, `entity`, `document`, and the provenance columns. This is the canonical sense.
- "The ledger's MEANING only" (the rehydration prompt, L9) — **the rows the rehydrator reads**: predications and their participants, *not* the source text. The contrast there is meaning-vs-wording, not ledger-vs-graph.
- "The ledger is the source of truth" (L9) — **the canonical store, as against any projection**. The contrast there is ledger-vs-projection, and it is the projection asymmetry (Law 12).

Read those three as distinct and the document is consistent. Read "ledger" as one thing throughout and you will build a projection into the canonical store's place — which is the one mistake this design most explicitly forbids.

### Corollary from the essays: what predication-centricity costs

The attached essays state the costs plainly, and they belong here because a design document that states only the gains is a sales document. These are real and unavoidable:

1. **Property-graph traversal ergonomics are genuinely better and are lost.** "Show me everything connected to Bob" is one hop in Neo4j and a join in a claim ledger.
2. **The tool ecosystem assumes nodes and edges.** Claim nodes change algorithm behaviour; graph embeddings on claim nodes measure something different.
3. **Onboarding cost.** "Where is the customer?" has no node answer — the answer is "here are the claims that mention the customer."
4. **Node-count inflation.** Claim-node graphs produce more rows than entity graphs.
5. **Over-reification risk.** Everything-is-a-node is as unhelpful as everything-is-a-triple.

The ledger accepts these costs because the payoff is elsewhere: **stance, negation, provenance, and correction all have addresses in a claim ledger and have none in an entity graph.** You cannot recover "the document reported X" from an entity graph without guessing. That trade — losing traversal convenience to gain auditability — is the deliberate part of the design, and the essays confirm the pipeline has measured it correctly.

**Corollary from the essays: the projection asymmetry.** *Entity → predication is lossy to undo; predication → entity is a projection.* So the ledger is canonical and any graph you build from it is a projection that must declare what it dropped (Law 12). Do not store an entity graph as a peer of the ledger.

### One consequence worth stating plainly: what this project is mapping

The essays name it, and it is worth saying without hedging. This project is not building another knowledge graph. It is mapping a structural fact about meaning:

> **Meaning has two irreducible units — the claim and the referent — and most systems collapse them into one.**

Triple stores collapse both into edges (everything is a relation; there are no claims). Entity-centric graphs collapse both into nodes (everything is a thing; assertions are properties). Both lose something the other keeps. The claim ledger keeps both as first-class: predications assert and can be corrected, entities refer and can be identified — and the join between them is what makes the whole thing auditable.

That is the finding. It is not new in linguistics; it *is* unusual in information engineering, where "the knowledge graph" has meant node-and-edge for twenty years. A7's round-trip test is what makes the finding checkable rather than rhetorical: if the two units are genuinely irreducible, no projection into either one alone should survive the round trip — and measuring where each projection loses meaning is how you prove it.

### The downstream KG lane — planned, scoped, not yet built

**Nothing in this document builds a graph.** The 3NF ledger is the product. But the plan after the UMS is finished is concrete, and a coder should know what's coming so they don't design against it:

| Phase | What gets built | What it produces |
|---|---|---|
| **UMS** (this document) | The prose → 3NF ledger → prose pipeline | The canonical store |
| **Projection lane** (next) | Python scripts that read the ledger and emit graph load scripts | Cypher for Neo4j, SPARQL for Stardog, Turtle for RDF stores |
| **Pattern layer** (with the projection lane) | The KG design patterns applied to the projections | Governed graph outputs |

**What this means for the coder working on the UMS:** the projections are *generated from* the ledger. Nothing in the ledger should be shaped to suit Neo4j's or Stardog's convenience, because the projection script's job is to bridge that gap — and if the ledger bends toward a graph, the projection has nothing to project *from*. This is the projection asymmetry in operational form.

#### Six laws that stop a projection becoming a second compiler

A projection lane fails the moment either side starts holding meaning the other does not — and it fails *socially*: someone has a deadline and a thin graph that "looks right." These six keep that failure from looking like a feature.

1. **One compile hash.** Both stores publish the same `compile_id` and source version. When the ledger changes, both rebuild. **Hand-synchronising nodes is not a process.**
2. **Writeback is off.** Bloom, Explorer, Studio, a Cypher snippet, a SPARQL `UPDATE` — none of them patch SQL. **A graph edit is a sketch. New claims are new source.**
3. **Manifest.** Every projection declares its profile name, its omission list, its compile hash, and the words "not canonical." **A missing manifest is a ship-blocker.**
4. **Click-through.** Every thin edge clicks through to the Synapse row it was projected from, so a reader can always get from the convenience back to the claim.
5. **Inference stays inside a profile.** If a reasoner materialises extra triples on top of a projection, those triples do **not** load back into the ledger or into another projection. **Reasoning is a view of a view.**
6. **One identity spine.** Entity IDs, synapse IDs, group IDs, and span IDs are the ledger's IDs. **A second namespace is a second system.**

These are boring on purpose, and that is the point: the interesting failure mode is never technical. It is a deadline and a graph that looks right.

**What it means for the design patterns review:** the Pattern Atlas (30 patterns, 6 families) was written *before* this document's axioms. Three points need revisiting when we get there:

1. **The atlas permits direct edges** ("a direct edge is appropriate for settled, simple relations" — `design_patterns.txt:1063`). Our design refuses them: everything is a predication. Either the atlas's position needs amending for our projections, or the projection layer needs an explicit "collapsed edge" declaration when it flattens claims into edges — which is exactly what Law 12's "declare what it dropped" demands.
2. **The atlas expects candidate→accepted transitions with receipts** (P-16 Authority Reference, P-22 Transition Receipt). We have candidate *state* (`lifecycle_status`) but no transition receipt table. That gap will show up when the projection layer needs to say "this graph edge came from an accepted claim, not a candidate."
3. **The atlas's Scale-6 walkthroughs assume a projection layer exists.** They do not, yet. The walkthroughs are correct as targets and wrong as descriptions of the current system.

**Do not revise the design patterns now.** They are downstream, and revising them before the projection lane exists means revising against a system that doesn't exist. Note the three points, finish the UMS, then review the atlas with the projection code in hand.

### Why the fifteen are closed — the honest framing

`docs/history/canon-pivot.md` states this better than this document did, and it matters because a coder who thinks the list is *proven* will defend it dogmatically instead of folding a hard case into a second hub:

> Thematic roles have been argued since Gruber and Fillmore. Dowty's proto-roles were a response to the mess: many arguments are mixtures, and no small list carves the world cleanly. That argument is correct, and it is not a reason to leave the inventory open. Canon treats the fifteen as **a convention held fixed**. The experiment claimed for that inventory is modest and empirical. Clauses that seemed to need a sixteenth role could be rebuilt from the existing spokes, a second hub, or a group. **Canon adopts the result as a freeze, not as a proof.** Implementers who disagree should write the disagreement into the lexicon entry for the verb, as a forced choice between patient and theme, and keep the grammar still.

**What this means in practice:** when a clause resists the fifteen, the first move is **rebuild it** — a second hub, a group, or a path attribute on LOCATION — not "add a sixteenth." Only if rebuilding fails do you write the disagreement into the lexicon entry. The grammar stays still. That is the discipline the closure buys, and it is a *convention*, not a theorem. Say so plainly when someone asks.

### Vocabulary disambiguation lives elsewhere

`big_picture_docs/canonical-glossary.md` is a different table from this one — it declares **which spelling wins** when two documents disagree (`Synapse` vs `proposition`, `CONTENT` vs `NESTED_IN`, `HAS_AGENT` vs `AGENT`), with a retired-vocabulary fold table. This glossary *defines*; that glossary *arbitrates*. Read it when you hit a term spelled two ways. Authority order when documents conflict is in `big_picture_docs/agent-errata.md`.

---

## How to read this document

**If you are implementing:** read *The axioms* first — seven statements, five minutes, and the rest of the document is downstream of them. Then *Abstract* → *The one-sentence version* → *One sentence, all the way through* (the walk-through). The walk-through shows every stage doing its job on one sentence; the sections after it give each stage its rules. Then *The laws* for what must not change, and *The FAQ* for the questions this document does not answer inline.

**If you are reviewing the design:** read *Abstract* → *Language is compression* → *The composing grammar* → *The laws*. The first three are the argument; the laws are the constraints that follow from it.

**If you are debugging:** read *Where we are and what's open*, then *The FAQ*'s "how do I know which stage dropped this" answer. The lineage section is the tool.

**When this document and the old code disagree, this document wins.** The old system did not work — it drifted into English-language knowledge in Python against repeated instructions, and it is being replaced rather than repaired. Some snippets are worth borrowing. The modules are not the standard, and a disagreement is not a reason to change the design.

---

## The one-sentence version

**SGF is a lossless compiler for claims.** Prose in → a normalized 3NF SQLite ledger of *predications* out → back to prose → **compared against the input to detect meaning loss**. If the rehydrated text loses meaning the source asserted, the compile was wrong.

---

## Language is compression — and bursting is decompression

The founding insight for this revision: **natural language is a compression algorithm.** "Bob gave his girlfriend Ava a small red very interesting book about astronomy" is one fused string encoding six facts in ~12 words. Speech is expensive — time, breath, audience patience — so the fusion is not a defect. It is the whole point of saying things as sentences.

The 3NF ledger *forbids* fusion: every fact its own row, every row its own key. So the sentence must explode:

```text
"Bob gave his girlfriend Ava a small red very interesting book about astronomy"
    → "Bob gave Ava a book."              (gave: Bob, Ava, book)
    → "Ava is Bob's girlfriend."          (the fused "his girlfriend Ava")
    → "The book is small."                (size)
    → "The book is red."                  (colour)
    → "The book is very interesting."     (author's judgment — stance, not a bare fact)
    → "The book is about astronomy."      (topic)
```

The computer does not get tired. The human writer compresses because 12 words beat 40. The computer can write all six rows and be **more faithful, not less**. The explosion is the *right* representation; the compression was a concession to the human.

### The gain and the loss are the same move

Bursting into independent sentences buys atomicity — queryable, joinable, 3NF-clean synapses — and pays with an **anchor that has to be re-established downstream**.

In the compressed sentence, "red" is anchored to "book" by **next-word adjacency** — the string's own layout. Burst it into "The book is red." and "red" is now anchored to "the book" by **next-sentence adjacency** — the paragraph's order. The binding did not disappear; it **migrated** from a strong signal (words in one string) to a weak one (sentences in a paragraph). "The book is red." does not *say* it is the same book as the previous sentence — it *assumes* it. Adjacency is a guess about reference, and guesses are where ambiguity lives.

**The architectural answer: carry the anchor across the move.** The fused phrase is what grouped the four attribute claims onto one entity. Store that grouping as a key, so downstream reads "same book" as a stored fact, not an adjacency guess.

### The four burst relation types — plus the nest case, which is not a burst type

A fused phrase hides distinct relation types. Collapsing them into one generic "related-to" edge loses exactly what the compression carried:

| Fused phrase | Relation type | Atomic form |
|---|---|---|
| "his girlfriend Ava" | **identifying apposition** — "Ava" names "his girlfriend" | `Ava = Bob's girlfriend` (a *relation*, not an alias key) |
| "gave ... a book" | **transfer event** — the verb hub | `gave(Bob, Ava, book)` |
| "small red very interesting" | **attribute predication** — each a predicate on the same node | `size(book, small)`, `colour(book, red)`, `quality(book, very interesting)` |
| "about astronomy" | **topic relation** | `topic(book, astronomy)` |

**Four burst types, and that is the closed list.** A relative clause is *not* a fifth:

| "Bob, who gave Ava a book, left" | **not a burst type — it is `NESTED_IN` with `method = relcl`** | `gave(Bob, Ava, book)` as a nest under Bob's description |

The reason matters. A relative clause already has a home in the grammar: the `NESTED_IN` join with its `method` field recording the clause kind. Giving it a burst-specific label would create a second name for a stored join — the "two homes for one fact" defect. So when the burst decision meets a relative clause, it emits the burst claim **and** the `NESTED_IN` edge, and the relation type it records is the nest's, not a burst-specific one.

The burst stage must tag each claim with its relation type. "Identifying apposition" is the most dangerous — it looks like an assertion and must not be treated as one, because it is a *relation* between two entities, not a modifier on one.

### The burst contract — what downstream receives

Downstream does **not** receive "two blobs" (pre-burst sentence and post-burst claims). That still makes the LLM infer the mapping from word overlap — the guess we are trying to eliminate. Downstream receives five fields per claim:

```text
{ claim_text, fused_phrase, anchor_entity, relation_type, modifier_ordinals }
```

- **claim_text** — the atomic claim.
- **fused_phrase** — the compressed string this claim unpacked from. Shown as *labeled evidence*, never as the primary read. It is the anchor, not the thing to read from.
- **anchor_entity** — the noun the fused phrase modifies. "A small red very interesting book about astronomy" anchors to *book*. "His girlfriend Ava" anchors to *nothing* — it is a relation, not an alias.
- **relation_type** — one of the five above. This is part of what the compression carried; dropping it is a lossy decompression.
- **modifier_ordinals** — the modifier's position inside the fused phrase ("small" is first, "red" second). Stored, not inferred from claim order — claim order may be reordered and must not lose "which modifier was first."

**Two fused-phrase subtypes — the contract must carry which one it is:**

- **Modifier-fusion** — "a small red very interesting book about astronomy." The anchor is the head noun (*book*); the modifiers attach to it. `anchor_entity = book`, `relation_type = attribute` for each modifier, `modifier_ordinals` order them.
- **Appositive-fusion** — "his girlfriend Ava." The anchor is the *named referent* (*Ava*); "his girlfriend" is a relation to Bob, not a modifier of Ava. `anchor_entity = Ava`, `relation_type = identifying apposition`, and the claim is `Ava = Bob's girlfriend` — a *relation between two entities*, not an attribute on one. The appositive case must NOT be treated as a modifier-fusion with `anchor_entity = Ava` and "his girlfriend" as an attribute; that would store "Ava is a girlfriend" as a property when the sentence says "Ava is Bob's girlfriend."

The subtype is a field in the contract (`fusion_kind = modifier | appositive`), because the downstream treatment differs: modifier-fusion claims are attribute predications on one anchor; appositive-fusion claims are relation predications between two entities. Getting this wrong is the "one generic edge" flattening in its most direct form.

### The anchor key — document-scoped, phrase-scoped

The anchor key is not a phrase string. It is a small structure:

```text
{ document_id, fused_phrase_id, anchor_entity, modifier_ordinals, burst_claim_ids }
```

The alias map stores `fused_phrase_id → anchor_entity` as one of its alias relationships. That row replaces adjacency as the anchor. It is the same "ONE map" the canonicalization design calls for (entities + all aliases including definite descriptions and pronouns), and the fused phrase is simply one more alias surface.

**Two fused phrases, one anchor — the map groups entities, not claims.** "Bob gave Ava a red book. The book about astronomy was red." has two fused phrases ("a red book," "the book about astronomy") both anchoring to the same entity *book*. The alias map records *both* `fused_phrase_id`s pointing at *book*. But the two "red" claims stay **separate claim rows** with separate provenance — the map says "these phrases name the same thing," the claim store keeps both assertions. Collapsing the claims into one would be the "one generic edge" flattening; the map's job is only to group the *nodes*, not the *predicates*.

**Why "show both" alone is insufficient:** showing both versions lets *this* LLM call see the anchor. But prompts are rebuilt constantly; the anchor vanishes when the fused phrase is not carried. The stored alias key survives every rebuild. So: **the alias key is the architecture; "show both" is the prompt convenience that rides on top of it.**

### L8-safe framing — the burst decision is LLM judgment

A four-test *discriminator in Python* that decides "burst this appositive, don't burst that one" is a closed grammar decision table — exactly what L8 bans. The decision *what word to use* for tense, aspect, voice, mood, agreement, case, plurality, articles, connectives, prepositions, or word order must come from a batched LLM call. So:

- **Python proposes candidate fused spans** (structural: which phrases contain multiple modifier candidates, which are appositive, which are relative clauses) — this is accounting, not grammar.
- **The LLM decides** which candidates burst, into which claims, with which relation type.
- **Python validates** that no claim was dropped and that the anchor key is complete.

That keeps the burst decision as language knowledge in the LLM lane, where L8 and the owner's directive require it.

### No character-position stitching

L8's "do not depend on character position" and "do not store text snippets to stitch back together" both apply. The fused phrase is a **discrete labeled field keyed to the predication order**, not a character span to concatenate. The original sentence appears whole, as labeled evidence. Nothing in Python reconstructs the sentence from spans — the sentence is shown as a compression artifact, the binding is a stored key. That is the same discipline as the reverse lane's "hypothesize what the text read" framing: give the model the structure plus the evidence, do not make it guess.

**One deliberate exception: `modifier_ordinals` is an integer position, not a character offset.** "Small is first, red second" is an ordinal *within the fused phrase's modifier list* — the rehydrator needs it to rebuild "small red" vs "red small." It is NOT a character offset into the source string. The distinction matters: ordinals are recomputable from the phrase's own order and survive text rewriting; character offsets do not. So `modifier_ordinals` is safe under the "no character position" law as long as it stays an ordinal index into the modifier sequence, never a span into the document.

### What happens when the burst decision says "don't burst"

The LLM may judge that a phrase is not fusion — "the red book" is a definite description, not "the book is red." In that case:

- **No burst claims are emitted.** The fused phrase stays as a **modifier annotation on the `noun_phrase` row** — the attribute lives on the phrase, not as its own `BE` hub. "The red book" stays one noun phrase carrying `colour: red`.
- **No anchor key is stored** — there is nothing to anchor because no fusion was dissolved. The predication's provenance is the source sentence itself.
- **The relation type is recorded as `modifier_annotation`** on the noun phrase so downstream knows "red" here was a phrase modifier, not an asserted attribute. That distinction is what keeps "the red book" from being read as "the book is red."

This branch is important because it prevents bursting from manufacturing assertions — the "silent promotion" failure. A phrase modifier that bursts without its stance becomes an asserted claim; the "don't burst" branch is how the contract avoids that.

### A concrete prompt shape — so "show both" is implementable

The five fields imply a row format. The downstream prompt receives, per claim:

```text
[claim text] | [fused phrase, labeled as EVIDENCE] | [relation type] | [anchor entity] | [modifier ordinals]
```

Example row:

```text
The book is red. | "a small red very interesting book about astronomy" (EVIDENCE — the fused string this unpacked from) | attribute | book | [2]
```

The fused phrase is shown **once per fused-phrase group**, not repeated per claim — repeated per claim wastes tokens and invites the model to re-read the string as the primary source. The original sentence, when shown, appears as a labeled block above the rows: "here is the fused form this unpacked from," never as the thing to read from.

### Stance must survive bursting

"Very interesting" in "very interesting book" is the *author's judgment* — a stance-laden modifier. Burst "The book is very interesting" flat and you have manufactured an assertion. The fused phrase's burst must carry **stance** — "the author says the book is very interesting" — not "the book is very interesting." The handoff's §2 lists stance as a required card field; the burst contract must preserve it or it will silently promote judgments to facts. This is the deepest form of "ambiguity": bursting a *modifier* into an *assertion* changes meaning, not just anchor binding. **The destination is the `synapse` row's stance field** — the same field the existing verb-dimensions section describes. The burst contract does not invent a new place for stance; it routes the fused phrase's stance-laden modifier into the stance column the schema already has.

### The rehydration direction — rebuild the compression

Going back out (SQL → prose), the computer now *does* need to compress — it is writing for a human again. The anchor key must let the rehydrator **rebuild the fused phrase** from atomic claims: "small + red + very interesting + about astronomy + book" → "a small red very interesting book about astronomy." If the anchor key is "book" only, the rehydrator cannot know which four claims fuse into one phrase. So the rehydration prompt gets the anchor key *and* the modifier ordinals, so it can reassemble the compressed sentence a human would write. This is the reverse of "show both" — show the atomic claims *and* the fusion key.

### The compression ratio is a measurement, not a design choice

If the original sentence is 12 words and decompresses to 6 claims, and rehydration produces ~40 words when the source had 12, the evaluator's surface-similarity score penalizes the output — even though meaning is *more* preserved. This is a hypothesis to test against the last run's "meaning 0.0 / surface 0.80" split: read the meaning sub-scores in `11_round_trip.json` and check whether the evaluator is scoring *compression-shape agreement* rather than *meaning agreement*. If it is, the metric needs revisiting before "composite 0.5974" is trusted as a baseline to beat.

---

## Why this shape, not a triple or a sentence

A **word** is too small (`gave` doesn't identify the giver, receiver, thing, time, or stance). A **sentence** is too large (one sentence can hold several clauses and several claims). The correct grain is **one predication**.

The central picture is a **bicycle wheel**: the predicate is the hub, thematic-role spokes connect the hub to its participants, and the whole wheel is one claim.

```text
                      TIME: noon
                          |
                          |
   AGENT: Ava ───────── GIVE ──────── RECIPIENT: Ben
                          |
                          |
                     THEME: book
```

### The diagram is incomplete — read the hub and the spokes, not just the nodes

The wheel above is a **sketch**. It shows the hub and the role names, but it hides three things that carry most of the meaning, and this has caused real confusion when read literally:

**1. The hub carries verb dimensions.** Tense, aspect, voice, mood, modality, person, number, finiteness, valency, transitivity all live on the `synapse` row — the hub itself. "Ava might give Ben the book" is not a different wheel from "Ava gave Ben the book"; it is the same wheel with `modality = possibility` instead of `none`. The sketch draws none of these.

**2. The spoke carries the relation, not just the filler.** `TIME: noon` is under-specified: `at noon` (a point), `by noon` (a deadline), `until noon` (a duration) are different claims. The relation between the event and its TIME filler is a property of the *spoke*, stored on the participant edge — and the sketch shows the edge as a bare line. The schema has `temporal_relation` (`BEFORE|AFTER|DURING|OVERLAPS`) on the noun phrase for exactly this.

**3. The participant carries determiners and quantifiers.** "A book" vs "the book" vs "five books" vs "some books" vs "those books" is not lost — it lives on the `noun_phrase` row (`definiteness`, `determiner_surface`, `quantifier_kind`, `exhaustivity`, `cardinality_value`, `reference_mode`). Again the sketch draws only the head noun.

So when reading the wheel: **the node is the participant's identity; the edge is how it relates; the hub is the predicate and its dimensions.** A wheel drawn without edge labels or hub dimensions is a mnemonic, not the storage model.

This is not decoration — it is the storage model. Stored as an RDF triple (`Ava --gave--> book`) it loses Ben, noon, tense, modality, source wording, and stance unless arbitrary edge types are invented. Stored as a sentence string it is not queryable or correctable. So the event gets its own first-class identity:

```text
give_001 ──AGENT──────> Ava
give_001 ──RECIPIENT──> Ben
give_001 ──THEME──────> book
give_001 ──TIME───────> noon
```

In the DB: `synapse` row = the hub (predicate + all verb dimensions); `synapse_participant` rows = the spokes; `noun_phrase` rows = the nodes on the spokes (head lemma + determiners + quantifiers + the attaching preposition).

### Where do attributes hang off?

An attribute like "red," "small," "lengthy" does **not** attach to the wheel as a role. It attaches in one of two places, and the difference matters because one asserts a claim and the other does not:

**As a modifying adjective inside the phrase** — "the red book" — the attribute is a modifier on the `noun_phrase`. It is *not* asserted as a separate claim; it identifies which book. The noun phrase carries it.

**As its own predication** — "the book is red" — the attribute is a full wheel: `BE(THEME: book, ATTRIBUTE: red)`. It *is* asserted. This is the doc's own example above ("The stove is hot").

**Why the distinction matters:** "the red book" does not claim the book is red — it presupposes it to pick out the referent. "The book is red" claims it. Collapsing the two makes a modifier silently become an assertion, which is a meaning change. The schema keeps them apart: a phrase modifier lives on `noun_phrase`, an asserted attribute is an `ATTRIBUTE` role on its own `BE` hub.

**The bursting contract resolves this open question.** "Should every modifier also be extractable as a claim?" — **No.** The modifier stays on `noun_phrase` as the compressed form; bursting extracts it *as a separate claim* only when the burst decision (LLM judgment) determines the phrase's structure is fusion — i.e., when the modifier's assertion is genuinely part of what the sentence asserts. "The red book" is not "the book is red"; bursting "the red book" into "the book is red" manufactures an assertion. The burst decision must keep that distinction, which is why the relation type "attribute" and the stance field are part of the contract — the fused phrase "a small red very interesting book" carries "small red" as modifiers, and "very interesting" as a stance-laden judgment. Bursting "very interesting" without its stance is the silent-promotion failure.

---

## One sentence, all the way through — the complete walk-through

Everything above is described in pieces. This section follows a single source sentence through every stage, so the pieces can be seen as one machine. The sentence is chosen because it contains every hard case at once: a transfer event, an identifying apposition, a relative clause, stacked modifiers, an approximator, and a time expression.

```text
SOURCE (frozen at stage 02, never mutated):
  "Ava gave her very good friend Ben, who once proposed to her for marriage,
   a small red very interesting book about astronomy at around noon."
```

### Stage 02 — ingest: freeze the source

`ingest_document.py` hashes the text, writes the `document` row, and records the `source_span` rows (document → paragraph → sentence → clause). The sentence above gets one `span_id`. Every later stage cites this span. The original string is never rewritten — later stages only *filter* spans, so character offsets stay valid all the way to the end.

### Stage 02.5 — defluff: drop throat-clearing only

The defluffer asks one question per sentence: is this sentence *presentation* or *claim*? This sentence is all claim — there is no "as I said before," no "if I may take a minute." So it is **kept whole**, `retained=1, omitted=0`, with a one-line reason. Output artifact `01b_prepared.jsonl` carries the `prepared_view` with the sentence's span intact. For dense edited prose this stage is effectively a no-op that still records "we chose to keep everything" — that is the declared policy (`--coverage broad`), not a silent pass.

**Who answers the question: the LLM. This is not optional.** "Throat-clearing" sounds like a recognizable set of phrases, and that is the trap — a phrase list is the single most tempting thing to write here, and it is exactly what L8 forbids. Whether "as I was saying" is presentation or a claim depends on knowing the language and the context; no word list can decide it, because the same phrase is fluff in one paragraph and content in another. So:

- **Python proposes structurally only** — sentence boundaries, and candidate spans where a discourse marker *could* sit. Nothing more. It does not supply a phrase list, and it does not narrow the answer to a set of choices.
- **The LLM decides, with the question left open:** *"Does this sentence carry a claim, and if only part of it does, which part?"* The model must be free to mark a sentence as fluff when Python proposed nothing, and to mark a proposed span as claim.
- **Every decision names its decider.** The recorded reason carries the decider alongside the outcome (`kept:claim / decider:llm`, `dropped:presentation / decider:llm`). A decision row without a decider is unauditable, and "we dropped 40% of the text" is precisely the failure an unauditable row cannot catch.

This is the same split the LLM-vs-rules boundary table states: the question is a language question, so the LLM answers it, and Python only checks that an answer was recorded for every sentence.

**What downstream receives:** the prepared view as a *span filter* — the same offsets, minus the dropped spans. Nothing is re-parsed, so provenance never changes coordinate space.

### Stage 03 — alias map: who is in this sentence?

The entity alias map step finds mentions and groups them. It produces the "ONE map" — entities plus all their aliases:

```text
E_Ava      surfaces: ["Ava"]                                    canonical_label: Ava
E_Ben      surfaces: ["her very good friend Ben", "Ben", "who"]  canonical_label: Ben
E_book     surfaces: ["a small red very interesting book about astronomy",
                      "a book"]                                  canonical_label: book
E_astronomy surfaces: ["astronomy"]                              canonical_label: astronomy
E_noon     surfaces: ["around noon", "noon"]                     canonical_label: noon
```

And it writes the **anchor key**, one row per fused phrase:

```text
fused_phrase_id   anchor_entity   relation_type          modifier_ordinals   burst_claim_ids
FP1 (her very     E_Ben           identifying apposition  []                  [C2]
     good friend Ben)
FP2 (a small red  E_book          attribute predications  [1,2,3,4]           [C4,C5,C6,C7]
     very interesting
     book about astronomy)
FP3 (who once     E_Ben           relative-clause        []                  [C3]
     proposed...)                 attachment
FP4 (at around    E_noon          topic relation / time  []                  [] (carried)
     noon)
```

Note FP4: "at around noon" is **carried**, not burst — "around" is an approximator on the TIME spoke's precision, so it stays on the `noun_phrase` row's `temporal_relation` / precision columns. It gets no burst claim. That is the "don't burst" branch in action.

**Measured gap:** the current script groups by exact surface only, so "her very good friend Ben" and "Ben" are separate entities today. The anchor key cannot land until that map is rebuilt — which is why the doc's open list calls this out as a blocking gap.

### Stage 03.5 — reference resolution: "her" and "who"

`reference_resolver.py` resolves the pronouns against the alias map's candidates and returns `RESOLVED` / `AMBIGUOUS` / `UNRESOLVED` — never binding on proximity alone. "her" resolves to E_Ava; "who" resolves to E_Ben. Unresolved stays `NULL` rather than guessing — the legal-gap discipline.

### Stage 04 — predication extraction: the burst decision

This is where the sentence breaks apart. Stage 04 already has the clause tree (it built it), so the burst decision is its judgment on its own structure. Python proposes candidates; the LLM decides; the output carries the five-field contract.

**Proposed candidates:** FP1 (appositive), FP2 (stacked modifiers), FP3 (relative clause).

**LLM decision and emitted claims:**

```text
C1  Ava gave Ben a book at noon.        fused_phrase: (the whole sentence)
                                        anchor_entity: E_book   relation_type: transfer event
                                        modifier_ordinals: []
C2  Ben is Ava's very good friend.      fused_phrase: FP1
                                        anchor_entity: E_Ben    relation_type: identifying apposition
                                        modifier_ordinals: []
C3  Ben once proposed to Ava for        fused_phrase: FP3
    marriage.                           anchor_entity: E_Ben    relation_type: NESTED_IN (method=relcl)
                                        modifier_ordinals: []
                                        (a relative clause — emitted as the nest join, not a burst type)
C4  The book is small.                  fused_phrase: FP2
                                        anchor_entity: E_book   relation_type: attribute predication
                                        modifier_ordinals: [1]
C5  The book is red.                    fused_phrase: FP2
                                        anchor_entity: E_book   relation_type: attribute predication
                                        modifier_ordinals: [2]
C6  The book is very interesting.       fused_phrase: FP2
                                        anchor_entity: E_book   relation_type: attribute predication
                                        modifier_ordinals: [3]   stance: author judgment
C7  The book is about astronomy.        fused_phrase: FP2
                                        anchor_entity: E_book   relation_type: topic relation
                                        modifier_ordinals: [4]
```

And **carried, not burst:**

```text
"around" → precision on C1's TIME spoke (noun_phrase.temporal_relation)
"very good" → stays inside C2's participant phrase, not its own claim
```

Note what C6 carries: `stance: author judgment`. "Very interesting" is the writer's evaluation, not a fact. Bursting it flat would manufacture an assertion — so the stance travels with the claim and lands in the `synapse` row's stance field. That is the silent-promotion guard.

### Stage 04's output — what downstream actually receives

Not two blobs. A table where each claim knows its fused phrase, its anchor, its relation type, its modifier position:

```text
C1 | "Ava gave her very good friend Ben, who once proposed..." (EVIDENCE) | transfer event | E_book | []
C2 | "her very good friend Ben" (EVIDENCE)                                | identifying apposition | E_Ben | []
C3 | "who once proposed to her for marriage" (EVIDENCE)                   | NESTED_IN (method=relcl) | E_Ben | []
C4 | "a small red very interesting book about astronomy" (EVIDENCE)       | attribute predication | E_book | [1]
C5 | (same fused phrase, shown once per group)                            | attribute predication | E_book | [2]
C6 | (same)                                                                | attribute predication | E_book | [3]
C7 | (same)                                                                | topic relation | E_book | [4]
```

The fused phrase is shown once per group — repeating it per claim wastes tokens and invites re-reading the string as the primary source. The sentence appears as labeled evidence above the rows, never as the thing to read from.

### Stage 05 — composition: groups and links

The composition step receives seven predications. It opens groups only where C15 is nameable (boundary + type + order + parent), and emits typed links. Here:

- **No group.** These seven claims are packaging — they come from one sentence, not one procedure or one condition bundle. C15 cannot name four fields for an island, so they stay ungrouped and are ordered by `predicate_token_index`.
- **One NESTED_IN link** for C3, because "who once proposed" is a relative clause modifying Ben — its nesting kind is `modifier`, carried on `semantic_link.method`.
- **The anchor key as a LINK** for each fused phrase: `unpacked_from`, family RELATE, source = the fused phrase node, target = the anchor entity. That is how "these four claims came from one phrase" becomes a stored fact rather than an adjacency guess.

### Stage 06 — synapses: the wheels

> **STATUS: ILLUSTRATIVE.** The rows below are what the design should produce. This sentence has not been run through the pipeline; the role bindings and stance values shown are the intended output, not measured output. Verified code paths: the dep-arc candidate map and the three-tier role resolution (see "Role assignment" later in this document). Not verified: the stance assignment for C6.

The synapse step turns each predication into a hub-and-spoke card. The `synapse` row carries the hub and **all** verb dimensions:

```text
C1  hub GIVE   tense=past aspect=simple voice=active mood=indicative
               person=3 number=sing finiteness=finite valency=trivalent
               transitivity=ditransitive modality=none polarity=positive
               stance=asserted
C2  hub BE     tense=present ... stance=asserted  (copular, ATTRIBUTE role)
C4  hub BE     tense=present ... stance=asserted  (attribute: small)
C6  hub BE     tense=present ... stance=author judgment  ← the stance-laden one
C7  hub BE_ABOUT  tense=present ... stance=asserted  (topic relation)
```

And the spokes on `synapse_participant`, each pointing at a `noun_phrase` or `entity`:

```text
C1  AGENT → E_Ava   RECIPIENT → E_Ben   THEME → E_book   TIME → E_noon
C2  THEME → E_Ben   ATTRIBUTE → "Ava's very good friend" (the relation, not an alias)
C4  THEME → E_book  ATTRIBUTE → small
C5  THEME → E_book  ATTRIBUTE → red
C6  THEME → E_book  ATTRIBUTE → "very interesting"
C7  THEME → E_book  ATTRIBUTE → E_astronomy
```

**The C2 case is the identifying apposition and it is a real relation, not an alias key.** "Ben is Ava's very good friend" is `BE(Ben, Ava's friend)` — the ATTRIBUTE is the *description*, and the claim is an identity. Anchoring "her very good friend Ben" to E_Ben as an alias would say "this phrase just names Ben"; the claim says something *about* Ben. Both are true and they are different facts — the alias row groups the mention, the claim asserts the relationship. That distinction is why the doc insists on not flattening appositive-fusion into modifier-fusion.

**Where the attributes hang.** C4/C5/C6/C7 all have THEME = E_book and an ATTRIBUTE spoke. The book is one node; four claims point at it. That is exactly the answer to "do we need connections between the related synapses, or between the nodes?" — **neither is needed here, because the shared participant IS the connection.** Four synapses each bind E_book as THEME. A query "everything asserted about this book" is `SELECT * FROM synapse_participant WHERE target_resource_id = E_book AND role_code = 'THEME'`, then join back to the hub. No link table needed; the node is the join.

### Stage 07 — validate, then stage 08 — materialize

`validate_pipeline.py` runs the structural guards before commit. The ones that matter for this sentence: every participant's `target_resource_id` resolves to a row that exists; no synapse is its own ancestor; the anchor key's `burst_claim_ids` all name predications that exist; `parent_synapse_id` agrees with the NESTED_IN join or V7 raises.

The materialize step is the only writer. The seven synapses land as seven `synapse` rows plus their spokes; the anchor keys land as `semantic_link` rows; the `noun_phrase` rows carry the determiners ("a"), the approximator's precision on the TIME spoke, and the surface text the rehydrator will echo.

### Stage 08.5 — canonical ground: every node gets an ID

`canonical_ground.py` assigns a provisional canonical ID to every node — hub verbs and participants alike. `en.book.written_work.noun.provisional` for the book; `en.noon.midday.noun.provisional` for the time. Phase 2's dictionary funnel can upgrade some to `public`, but nothing is left without an ID. The `synapse.canonical_id` column is documented REQUIRED at provisional minimum.

### Stage 10 — rehydrate: hypothesize the original, do not parrot it

The rehydrate step reads the ledger — facts only, **no source text** — and is told: *given these structured claims, what would the original text plausibly have read? Make it fluid.*

It receives the anchor keys and the modifier ordinals, which is how it knows that C4, C5, C6, C7 fuse back into one noun phrase in that order. "Small (1) red (2) very interesting (3) about astronomy (4)" plus the anchor E_book becomes "a small red very interesting book about astronomy" — the compression rebuilt from the decompressed facts.

**What it does not receive:** the sentence. The rehydrator cannot recall "Ava gave her very good friend Ben…" because that string is not in its input. It sees seven wheels and an anchor key. It reconstructs a sentence. That is the difference between *reconstruction* and *parroting*, and it is the whole reason the ledger is the source of truth.

### Stage 13 — compare, and score the meaning

The round-trip step compares the rehydrated text against the frozen source and reports criticals. Three are relevant to this sentence:

- **`voice_flattened_passive_to_active`** — if the output says "he composed" where the ledger says the sonata was composed, the voice gate fires. This is the check that caught the real Pathétique error.
- **`participant_loss`** — fires when a participant named in the ledger is absent from the output. Note its measured false positive: it does a substring check, so "Ludwig van Beethoven (baptised 17 December 1770 – 26 March 1827" fails to match when the output legitimately spreads it across two sentences. The check needs to see the relocation, not the substring.
- **`tense_drift`** — fires when a past-tense claim comes back present. Its measured false positive is the bare participial adjunct: "Born in Bonn," carries no aux by construction, so there is no tense to drift. The `passive_aux_surface` ledger field distinguishes a genuine finite passive (`was soon patronized`) from a bare participle (`NULL` → no obligation).

### The full path in one line

```text
frozen sentence → defluff keeps it → alias map binds the actors → pronouns resolve
→ stage 04 bursts it into 7 claims with anchors and relation types → stage 05
writes the anchor keys as links → stage 06 makes 7 wheels over 4 shared entities
→ stage 08 commits → canonical IDs anchor every node → stage 10 hypothesizes the
sentence from the wheels alone → stage 13 measures whether meaning survived
```

### What the walk-through proves about the design

Three things become visible that the piecewise sections hide:

**The shared participant is the connection.** C4–C7 need no link between their synapses — they all bind E_book as THEME. The "do we need connections between related synapses or between nodes?" question answers itself: between nodes, always. A link between synapses is only needed when the *relation between two claims* carries meaning the claims do not — sequence, cause, nesting. "The book is red" and "the book is small" have no relation beyond sharing the book; adding a link would be inventing structure.

**The anchor key is load-bearing in both directions.** Going in, it says "these four claims came from one phrase" so downstream does not guess by adjacency. Coming out, it says "fuse these four in this order" so the rehydrator can rebuild the compression. One row, two jobs.

**The carried-vs-burst line is the correctness line.** FP4 ("around noon") carried; C6 ("very interesting") burst *with its stance*; C2 ("her very good friend") burst *as a relation, not an alias*. Every one of these is a place where bursting naively would have manufactured a false assertion or lost a real one. The five-field contract exists to make those three cases distinguishable.

---

## The fifteen thematic roles (closed)

Roles are **semantic**, not grammatical. Subject ≠ AGENT (`The stove is hot` has a subject and **no agent**). Direct object ≠ PATIENT (`The window was broken by wind` → window is PATIENT, wind is **CAUSE**).

Two families:

**Core (6):** `AGENT` · `PATIENT` · `THEME` · `EXPERIENCER` · `RECIPIENT` · `BENEFICIARY`

**Context (9):** `TIME` · `LOCATION` · `SOURCE` · `DESTINATION` · `MANNER` · `INSTRUMENT` · `CAUSE` · `REASON` · `ATTRIBUTE`

The inventory is **deliberately closed** — a federation rule: two systems that never met agree what an edge means. A sixteenth role returns integration cost to the square of the number of systems. If a meaning doesn't fit, it becomes another predication, a group, an attribute, or a lexicon sense — not a sixteenth tag. (Retired roles fold **on write**: STIMULUS→CAUSE, PURPOSE→REASON, VALUE→ATTRIBUTE, CONTENT→NESTED_IN.)

**A role never expresses composition.** Roles bind participants *inside* one predication; joins relate *complete predications*. See the composition grammar below.

---

## The Conservation Law of Meaning Transfer

Everything in this document that looks like a separate feature — canonical IDs, the private dictionary, the HFF envelope, AFP acts — is an instance of one law. It is worth stating first, because it explains *why* the pieces exist rather than just what they do.

> **Every crossing of meaning across a boundary requires exactly four components: a pivot, a bridge, a policy, and a proof.**

A boundary is any place meaning moves: between two sentences, two documents, two organizations, two machines.

| Component | What it is | What instantiates it here |
|---|---|---|
| **Pivot** | A shared reference both sides can resolve | The Core Lexicon, canonical IDs, the NSM prime floor |
| **Bridge** | A verifiable connection from the local term to the pivot | Micro-lexicon entries with `IS_A` tethers, the HFF envelope |
| **Policy** | Rules for what may be admitted | Validation gates, receiver authority frames, local policy |
| **Proof** | A record of the crossing | The ledger row, the proof trace, the gap report, the receipt |

**The law is diagnostic, and that is what makes it useful.** Remove one component and a specific, recognizable failure appears:

```text
no pivot   → grounding collapse      (the Semantic Web's open predicates: every
                                      system invents its own; nothing resolves)
no bridge  → isolation               (two systems that could agree but cannot
                                      find the shared ground between them)
no policy  → anarchy or paralysis    (a model that will accept anything, or a
                                      pipeline that stops at every question)
no proof   → amnesia                 (the crossing happened and nothing records
                                      it, so it cannot be audited or repeated)
```

**Read this as the reason the rest of the pipeline is shaped the way it is.** Grounding supplies the pivot. The private-lexicon-in-the-message rule supplies the bridge. Validation and authority supply the policy. The ledger supplies the proof. When a future change proposes removing one of those, the law tells you which failure you are proposing.

Two consequences worth holding onto:

- **The law is about *crossing*, not about storage.** A single document compiled and never sent crosses one boundary — sentence to row — and still needs all four. Proof is why every claim carries a span.
- **The four components do not substitute for each other.** A perfect pivot with no proof means an auditable failure later; a perfect proof with no pivot means you recorded a claim nobody else can resolve. Each one failing produces a *different* disease, so partial compliance looks healthy until you ask the diagnostic question.

---

## GROUNDING — from a provisional ID to a found one

**Grounding is the name for one optional step: take the provisional canonical ID every node already carries and try to match it against a dictionary.** Nothing in the pipeline depends on grounding succeeding. Provisional IDs are mandatory; *finding* the term is not. That distinction is the whole design, and the rest of this section is the detail behind it.

### Two obligations, and only one of them is optional

| | What happens | Optional? |
|---|---|---|
| **Assignment** | Every node gets a five-field canonical ID, `namespace = provisional` at minimum. | **No — mandatory.** A node without an ID is an incomplete compile. |
| **Grounding** | Search the dictionaries for that term. A hit upgrades the namespace to `public` or a private scope. A miss leaves the provisional ID in place. | **Yes — recommended, but optional.** |

The reason it is safe to make grounding optional is that it is **upgrade-only**. It never deletes, never rewrites the claim, never changes the meaning of a row. A pipeline run with grounding off produces a complete, honest ledger whose IDs say "we did not look this up." A run with grounding on produces the same ledger with some namespaces upgraded. That is a strictly additive relationship, so the step can be turned off for speed, for determinism in tests, or because no dictionary is configured — without degrading the output.

### What the public dictionary is

**Synapedia** is the public dictionary — the **Core Lexicon**. It is assembled automatically from three open sources, **about 7.4 million terms in total**:

| Source | What it contributes | Examples |
|---|---|---|
| **WordNet** | core vocabulary with sense distinctions — ~150,000 English words, hypernym/hyponym taxonomy | *work*, *help*, *think*, *genuflect*, *magnificent*, *wagon*, *domestic feline* |
| **Wikipedia** | world knowledge: named entities, scientific concepts, historical events | *Battle of Waterloo*, *Pacific Ocean*, *Julius Caesar* |
| **Wiktionary** | long-tail coverage across hundreds of languages — inflections and senses WordNet lacks | — |

So the public dictionary holds both kinds of thing a document mentions: **ordinary vocabulary** and **famous entities**. A document rarely explains either, because the reader is expected to know them — which is exactly why they belong in a shared dictionary and not in the per-document one.

**The floor that makes it terminate: the Prime Registry.** Every entry in the Core Lexicon traces an `IS_A` chain down to one of **~65 semantic primes** (Natural Semantic Metalanguage) plus NIST constants — a finite, versioned bedrock. Without that floor the definition chain never terminates and the system eventually guesses; with it, every definition bottoms out somewhere both parties can name. An entry that cannot reach a prime is marked `UNRESOLVED` and is barred from serving as a Core parent — that is a declared gap, not a fabricated floor.

**Synapedia is read-only and it does not grow.** Experiencing a new term in a corpus does not add that term to Synapedia. It is a fixed, prepared artifact. If a word is not there, it is not there — and the pipeline must not "learn" it into the public dictionary, because that would make the public dictionary a silent record of what this particular corpus has seen. Public means public: the same for every document.

**The dictionary is a parameter, not a constraint.** Synapedia is a *convenience* dictionary — a working starting point assembled in hours from published sources. An organization that already has its own dictionary may use it instead. What the design requires is a shared lexicon with canonical IDs and a finite floor, not this particular one.

### What the private dictionary is

Everything Synapedia will not have goes to a **private** dictionary, and it grows dynamically as the pipeline runs:

- **Names of people, places, and things that are not famous** — unique to this document or this corpus. "Aunt Ruth," a village, a company. These are real referents with no Wikipedia article.
- **Product catalog items** — SKUs and part numbers, e.g. `CX-8821`, "CX 8821 Router." A catalog row is a dictionary object, not a claim: "ship two CX-8821s" points a mention at the catalog row; it does not assert anything about the router.

**The private dictionary grows; the public one does not.** That is the asymmetry that makes grounding safe to run repeatedly: running it twice over the same corpus appends nothing new the second time, because the misses from run one are now hits in the private dictionary from run one.

#### The zones a term can occupy

A term does not simply succeed or fail grounding — it lands in one of **five zones**, and which zone it is in tells you whether it has an address and how long that address lasts:

| Zone | Has canonical ID? | Lifetime | Example |
|---|---|---|---|
| **Core** | **Yes** | Permanent | `en.bank.financial_institution.noun.synapedia_wordnet` |
| **Inferred** | **Yes** | Permanent after promotion | `en.titanium_torque_wrench.tool.noun.inferred` |
| **Custom** | **Yes** | Scoped to the document | `en.phils_diner.restaurant.noun.custom_20260512` |
| **Instance** | **No** | Document lifetime | `inst.doc_20260512.a1b2c3d4.person` |
| **Ghost** | **No** | 30 days | `ghost.a1b2c3d4` |

**Core** is permanent and shared. **Custom** is temporary and local. **Ghost** is the system saying *"I know this exists, but I do not yet know what it is"* — a handle for a mention that carries attributes but has no permanent anchor yet, held until evidence demands promotion.

**The Ghost's 30-day TTL is a commitment, not a suggestion.** A ghost that is not resolved within its window is **garbage-collected**, and the row goes away. That is deliberate: an unresolved mention that lives forever quietly becomes a permanent, unciteable object — the ghost zone would fill with things nobody resolved and nobody could resolve later. The deadline forces either evidence or deletion, and both are honest outcomes. It is also why a ghost carries a hash ID rather than a label: it is a placeholder for something the system cannot yet name, and giving it a name would be the fabrication the design refuses.

The **Instance** zone matters for the reason A4 gives: a specific thing — Tom's red house — is its own row even with no proper name, linked to the abstract concept by `IS_A`. Minting the instance keeps the shared dictionary pristine: *Tom's red house does not make the universal concept "house" red.*

#### Minting is a guarded operation, not a write

Minting — creating a new dictionary entry when nothing matched — is where a growing dictionary can run away. It goes through **one shared mint function** guarded by constraints, so that "the model proposed a new term" cannot become "the dictionary grew by 40,000 rows overnight." The guards exist because a model with write access to a dictionary will fill it with plausible entries that nothing checks, and each one makes the next match harder.

The discipline, stated as the pipeline's own summary of the architecture: **LLMs propose; gates dispose.** Every place the pipeline asks a model for a judgment, the model's output is a *proposal* that a deterministic gate accepts or rejects. The gate does the disposing. A model that both proposes and disposes has no gate, and that is the defect this document is written to prevent.

### The lookup order

Most authoritative and broadest first, then narrowing to the local:

```text
1. PUBLIC — Synapedia (read-only)
       WordNet senses · Wikipedia entities · Wiktionary variants
       hit → namespace = public
                    ↓ miss
2. PREPARED PRIVATE — business / industry / catalog dictionaries
       written in advance by humans; read, never auto-appended
       hit → namespace = private
                    ↓ miss
3. GROWING PRIVATE — document, then corpus dictionaries
       built by the pipeline as it runs
       hit → namespace = document or corpus
                    ↓ miss
4. MINT — the provisional ID becomes official, and the term is
       appended to the growing private dictionary so the next
       run finds it
```

**The first hit wins.** A later, narrower scope never overrides an earlier, broader one — an industry dictionary does not get to redefine a WordNet term. And **step 4 never writes to public**: an unknown term is minted into the private dictionary, never into Synapedia.

### Why grounding matters: two documents, and two organizations

Everything above describes *how* grounding works. This is *why anyone bothers*, and it is the whole point of the step.

**The same canonical ID means the same thing — in any document, in any organization.**

If two documents both cite `en.bank.financial_institution.noun.wordnet`, they cite **the same definition**, and that fact is checkable without either document being sent. Nothing needs to be re-explained, agreed in a meeting, or inferred. The ID *is* the agreement, and it was made once when the public dictionary was prepared.

That is the difference between sending someone prose and hoping they read it the way you did, and sending them a claim that carries its own definition. Within one organization it means two documents cannot silently disagree about what "customer" means. Between two organizations it means the alignment that normally takes an integration project to negotiate is already carried in the identifier — see the Stranger Rule below for the mechanism and the cost argument.

**Private terms travel with the message.** A private dictionary entry means nothing to the receiver on its own — "Aunt Ruth," `CX-8821`, an internal product code. So when a message depends on a term the receiver cannot resolve, **the sender includes that lexicon segment in the message**: the actual entry, with its tether back to a definition the receiver *can* resolve. The receiver follows the tether to a shared entry and the message resolves. Not a description of the term, not a paraphrase — the entry itself.

That is the rule stated as a constraint: **non-core meaning does not cross naked.** A receiver handed an unresolvable word has two bad options — guess, and produce a message it processed with a term it never had; or stop, and build a queue until somebody disables the check. Attaching the private segment costs the sender a few hundred bytes and buys the receiver the ability to be *wrong in a way that can be audited later*.

#### The Stranger Rule — what a shared dictionary actually buys

This is the concrete payoff, and it is worth stating precisely because it is the reason the whole grounding step exists.

**Two machines that have never met can communicate on first contact**, because both tether to the shared lexicon and the sender brings its own entries for terms the receiver will not have. The receiver follows the tethering links back to shared ground and resolves the meaning. **No prior agreement about the specific terms is needed.**

Here is the worked case. A supplier sends: *"The PB100 pump meets MIL-STD-810H."* The buyer looks up `en.pb100.water_pump_model.noun.custom` and finds nothing — of course, the buyer has never seen a PB100. But the message carries a micro-lexicon entry:

```text
en.pb100.water_pump_model.noun.custom
    subclass_of  en.water_pump.machine.noun.core
                       ↓ subclass_of
                 en.pump.machine.noun.core
                       ↓ subclass_of
                 en.machine.artifact.noun.core   ← found in the shared dictionary
```

The buyer follows the `IS_A` chain, each step a lookup against the shared lexicon, until it terminates at an entry **both parties have**. The message resolves. No prior agreement about "PB100" was needed, and no manual ontology mapping occurred.

**Why this is the whole point, in one number.** The ordinary approach is *pairwise*: every system maps to every other system, so N systems need on the order of **N² mappings**, and the cost of adding one partner grows with the size of the network. A shared pivot changes it to **N**: each system aligns to the lexicon *once*, and any two systems then communicate through it. That is the difference between an integration project per partner and an integration project per system.

**Depth is consequence-driven**, not uniform — a procurement match and a safety-critical match do not owe the same certainty:

| Level | Method | Use when |
|---|---|---|
| **L1** | Fingerprint / surface match on IDs and descriptions | Browsing, candidate generation, triage |
| **L2** | Direct ontology comparison (parents, parts, attributes, one level) | Standard procurement, non-critical supply chain |
| **L3** | Recursive decomposition until both sides hit shared entries or primes | Safety-critical parts, regulatory compliance, legal verification |

A full L3 match produces a **proof trace** — every decomposition step, every lookup, every comparison — rather than a similarity score. That is what makes it checkable by the other party.

#### The split is in grounding, not in data — get this right or the design reads wrong

The public/private distinction is **not** a split between two piles of rows. Both halves hold the same kind of thing. What differs is **what each can be asked to stand behind**:

| | Public (the Core Lexicon) | Private |
|---|---|---|
| **What it is** | Lemmas, senses, microglosses, canonical IDs, the prime floor | The predication that binds a public sense to a source: the claim, its holder, its span, its version, its basis |
| **Can be reproduced by anyone?** | **Yes.** Given the same snapshot and pipeline, any party rebuilds it and verifies its hashes — no central committee. | **No.** Reproducing it needs the transcript, the fold, and the reason the fold chose that sense. |
| **What it means to publish it** | A **promise**: "this identifier means this sense, for every reader who holds it, including readers who do not exist yet." | A **note** to this system. It can be revised, split, or abandoned without anybody outside being wrong. |
| **Does it grow at runtime?** | **Never.** | **Yes, freely.** |

**"Private" means not-published, and nothing more.** It is not encryption, not a rights regime, not access control. The corpus's own wording: a public identifier is *a commitment made to readers who are not present*; the private dictionary *has no promise in it*. So a wrong private grounding costs nobody but its holder — which is exactly why the private side may grow without review and the public side may not.

**Why the public side must never grow.** If a public identifier could be minted at runtime and a sense promoted, then every row that used that identifier yesterday becomes a row about something else — and *nothing in those rows changed*. The stored references still resolve, the queries still return rows, and the answers are simply about a different thing than they were. Growth makes the past unciteable, and a system whose past cannot be cited cannot be audited. This is the real reason for the read-only rule: not caution, but citation.

**Floating is a legitimate end state, not a defect.** A row floats when its content is not tethered to a canonical ID. It is not wrong, and a system full of floating rows works perfectly well for as long as you keep it. What it costs is **reach**: a floating row cannot be cited, cannot be disputed by somebody who does not share your dictionary, and cannot be compared with a row compiled elsewhere. So the honest instruction is *do not ground everything* — grounding all of it fills the dictionary with addresses that were guessed and never checked. Leave a term floating unless you intend to claim a public identifier for it.

**The tether has three parts**, and any one can be absent without the others: the **identifier** (the address), the **version** (which dictionary release the address means), and the **basis** (why this token denotes this sense here — the document, the convention, the person, the rule). Remove the version and you have a drifting address. Remove the basis and you have a bare address. All three together are a morning's work.

#### What actually crosses the wire

The protocol is specified elsewhere and this document does not restate it. Two obligations it places here:

- **Every object on the wire uses canonical IDs** from the shared lexicon or from a declared non-core lexicon. For non-core terms the sender includes either inline lexicon entries or references to external scoped lexicons with URI, version, hash, and signature.
- **A message that cannot be hydrated is semantically invalid for that receiver**, even if it is structurally perfect. The receiver must **refuse, quarantine, or request additional material** — never guess. Hydration is part of admissibility, not a post-processing step.

Two refinements worth holding onto:

- **Hydration is not belief.** Supplying the lexicon gets the receiver to a position where it *can* decide. It does not decide for it, and a hydrated message is not an agreed one. A system that conflates those has changed the meaning of its own boundary.
- **Ground the terms before judging the message.** At a boundary, term grounding runs *first*, because a well-formed instruction about a part the receiver cannot identify is still an instruction to do nothing sensible.

The full protocols are **HFF** (the bundle: envelope, integrity, freshness, the five security questions, admission dispositions) and **AFP** (the closed thirteen act types — `INFORM`, `ADVISE`, `REQUEST`, `QUERY`, `COMMAND`, `PROMISE`, `PROPOSE`, `ACCEPT`, `REFUSE`, `CANCEL`, `CONFIRM`, `ACK`, `ERROR` — plus authority and conversation state). AFP acts are illocutionary force, **not** SGF roles: `ACK` acknowledges receipt, not agreement, and the two are different acts precisely so a receiver cannot read one as the other. Authority is never implied by a signature; a `COMMAND` must validate against an authority frame under local policy.

What matters *here* is the single obligation all of that places on the pipeline: **the ledger must carry canonical IDs, not bare strings**, because an ID is the only thing that can be handed to another party and still mean what it meant here.

Grounding is optional for a single-document run. It stops being optional the moment a ledger leaves the building.

### Why the definition, not the lemma, drives the search

This is the detail that makes grounding work at all. Searching for the bare lemma `bank` returns both the financial institution and the river edge, and nothing in the string tells you which the document meant.

So the search key is the **sense-bearing definition** produced during provisional assignment. `en.bank.financial_institution.noun` carries the gloss "a place that stores money," and *that* is what gets searched. The microgloss is simultaneously the disambiguator and the retrieval key — one string does both jobs.

### What grounding is not

- **It is not part of the claim.** Grounding changes a namespace, never a role, a participant, or a verb dimension. A grounded ledger and an ungrounded ledger assert exactly the same things.
- **It is not a place where world knowledge enters the ledger.** The dictionary records what the world knows; the ledger records what the document asserted. Keeping them apart is what lets you audit the source. See "Ontology: what we need and what we refuse."
- **It is not a growth path for the public dictionary.** Synapedia does not learn from your corpus. Only the private scopes grow.
- **It is not required for every term.** Leaving a term floating is the correct state when you do not intend to claim a public identifier for it. Grounding everything fills the dictionary with addresses that were guessed and never checked. What floating costs is *reach*, not truth.
- **But it is not optional for a term that crosses a trust boundary.** This is the one place the "optional" framing has teeth. A term in a ledger exchanged with another party must either carry a canonical ID the receiver can hydrate, or travel with the lexicon segment that lets the receiver hydrate it. Otherwise the receiver faces the guess-or-stop choice that no protocol can resolve for it. The failure is silent — both sides report success while the meaning differs — which is why it has to be decided here rather than at the boundary.

> **Measured reality check:** Synapedia is **100% English** (one `language` value across all 7,663,951 rows). A non-English document structurally cannot match the public dictionary — it leans entirely on dynamically grown private dictionaries, which start empty. That is a real limitation, not a bug, and the honest output for a Spanish document is a ledger of provisional and document-scoped IDs.

---

## Canonical IDs: every node is anchored

Every node — hub verb, participant, entity — carries a **Canonical ID** whose form is:

```text
language.lemma.microgloss.part_of_speech.namespace
    en.bank.financial_institution.noun.wordnet
    en.bank.river_edge.noun.wiktionary
    en.impeller.rotating_pump_component.noun.synapedia
```

- **lemma** — the normalized dictionary form (wagons→wagon, helped→help). The *source surface form is preserved separately* in `mention.surface_text`; the ID is the stable anchor, not the spelling.
- **microgloss** — a short phrase distinguishing one sense from another (`bank` = financial vs river). **This is the disambiguator and the retrieval key.**
- **namespace** — `public` (Synapedia), `private`/`corpus`/`document` (growing dictionaries), `provisional` (assigned before lookup).

**Two-phase grounding** (built, `canonical_ground.py`):
1. **Phase 1 (LLM):** assign a *sense-bearing* provisional ID + a definition/gloss.
2. **Phase 2 (dictionary funnel):** the **definition** drives the Synapedia search — not the bare lemma, because bare lemma collapses polysemy (`bank` both senses match "bank"). FUNNEL = fragment lookup → embed to narrow → LLM final match. Falls through: **public → prepared private (business/industry/catalog) → growing private (document/corpus) → mint** (never public).

**Public vs private dictionaries, five scopes:**

| Scope | Lifecycle | Example |
|---|---|---|
| **PUBLIC** = Synapedia | prepared, read-only | WordNet senses, Wikipedia entities |
| 1. Document | **grows on the fly** | a name that appears once |
| 2. Corpus | **grows on the fly** | recurring people across docs |
| 3. Business | prepared in advance | "customer" vs "client" |
| 4. Industry | prepared in advance | legal/medical jargon |
| 5. Catalog | prepared in advance | SKU `CX-8821` |

Lookup order: most authoritative/broadest first. **NEVER write to Synapedia** (read-only); only growing dictionaries are appended to, dynamically.

> **Measured reality check:** Synapedia is **100% English** (one `language` value across all 7,663,951 rows). Non-English grounding structurally cannot match public — it leans on dynamically grown private dictionaries, currently grown empty.

### The alias map carries the anchor key

The canonicalization design (ONE map: entities + all aliases including definite descriptions and pronouns, LLM-chosen most-full FORMAL form, a DERIVED canonicalized text, canonical IDs assigned from that text, spokes carrying the canonical ID) is where the fused phrase's anchor key lives. The fused phrase is an alias surface — "a small red very interesting book about astronomy" aliases to the canonical entity "book," and "the book" and "it" alias to the same entity. The map's `fused_phrase_id → anchor_entity` relationship is the row that replaces next-sentence adjacency as the binding.

**Measured gap (handoff §6.0b):** the alias map groups by EXACT surface only, so each variant surface is its own entity; `canonical_label` is `sorted(surfaces)[0]` — an accident of spelling. Pronouns are resolved but never consumed by the spoke builder. The anchor key cannot land until this map is rebuilt to the "ONE map" design.

---

## The pipeline — the steps to build, in order

### The two lanes and the script list

The pipeline is **two lanes joined at one database**. Fifteen scripts total, plus the orchestrator. That is the whole build. Anything not on this list is not part of the pipeline.

**Lane 1 — prose → SQL. Twelve steps.** Reads a source text; writes the 3NF ledger.

| # | Script to write | Job | Reads | Writes |
|---|---|---|---|---|
| 01 | `schema` | Create the database: tables plus seeded closed vocabularies. Idempotent. | the companion DDL document | the database |
| 01.5 | `normalize` | Strip mechanical markup only: `<ref>` blocks and their contents, `{{templates}}`, `[edit]` links, table scaffolding. Deterministic — no LLM. Records what it removed. **Runs before 02**, because ingest freezes the coordinate space and every later stage filters spans over it. | raw source | normalized source + removal log |
| 02 | `ingest` | Freeze the source. Record document, paragraph, sentence, clause spans and a content hash. | source `.txt` | frozen source + spans |
| 02.5 | `defluff` | Drop presentation only, under a declared policy; record every decision. Produce claim text without restructuring. | frozen source | claim text + decisions |
| 03 | `alias_map` | Bind every mention to one entity; group all surfaces of a referent into one row. Write the anchor key. | frozen source | entities + aliases + anchor keys |
| 03.5 | `reference_resolve` | Resolve pronouns to `RESOLVED` / `AMBIGUOUS` / `UNRESOLVED`. Never bind on proximity. | alias map | pronoun outcomes |
| 04 | `burst` | Decompress the sentence into atomic claims; carry verb dimensions and clause nesting; land the five-field burst contract. | frozen source + claim text | atomic claims |
| 05 | `compose` | Open groups where C15 is nameable; emit typed links; write the anchor key as a LINK. | claims | groups + typed links |
| 06 | `synapses` | Turn each claim into a hub-and-spoke card; the model assigns the fifteen roles from the evidence packet; record the evidence and how each was decided. | claims + entities + composition | hub-and-spoke cards |
| 07 | `validate` | Run structural guards **before** commit. A violation blocks the commit. | synapses + database | validation result |
| 08 | `materialize` | Write the ledger. **The only writer.** Bound SQL into 3NF. | all prior artifacts | the 3NF ledger |
| 08.5 | `canonical_ground` | Give every node a canonical ID, provisional at minimum. Optional upgrade to official. | the ledger | canonical IDs |
| 09 | `inspect` | Query and report. Read-only. | the ledger | report |

**Lane 2 — SQL → prose. Three steps.** Reads the ledger; writes prose; scores the round trip.

| # | Script to write | Job | Reads | Writes |
|---|---|---|---|---|
| 10 | `rehydrate` | Realize every claim as prose in the target language's grammar. **Reads the ledger only — never the source** (L9). Loses no claim. | the ledger only | prose |
| 13 | `relation_map` | Classify each synapse; build the hierarchy. Read-only; absence does not gate the round trip. | the ledger | relations report |
| RT | `round_trip` | Compare rehydrated prose against the frozen source. Report critical loss as a **finding**. | prose + frozen source + ledger | score + findings |

**One orchestrator.** `run_pipeline` invokes the steps in order and records each exit code and timing. Its argument order *is* the step order. It is not a transformation and does not count as a step.

### Tabular sources — the second intake, and what this document does not build

The two lanes above compile **prose**. The UMS is meant to hold meaning from **both** prose and tabular sources — transactional systems, ERP and retail databases, CSV exports. This document specifies the prose lane. The tabular intake is a separate engine and it is **SPECIFIED, NOT BUILT** here. What follows is what a coder needs to know before building it, and the boundary of what the UMS does and does not do.

**Two companion documents specify the tabular lane.** `big_picture_docs/TABULAR_INTAKE.md` is the concept — what a row is, the entity-vs-event table mapping, the layer boundaries. `big_picture_docs/TABULAR_PIPELINE_SPEC.md` is the build — the three-tier architecture, the six stages, the YAML source descriptors, and where the two lanes converge. This section states enough that a coder reading only this document does not build the wrong thing. **Read both companions before writing tabular code.**

#### The claim being made — and the one being refused

The UMS is a **universal semantic layer that can compile, harmonize, and project structured operational records**. It is **not** a universal OLTP schema. Those are different claims and only the first one is true here.

The UMS does not model double-entry accounting, inventory reservations and allocations, partial fulfilment, tax calculation, ledger balances, entitlement calculation, multi-party contract obligations, supply-chain custody transfer, high-volume event streams, idempotency, or transactional isolation. It does not need to. **An operational system keeps its native transactional model; the UMS compiles what that system asserts.** The moment the UMS tries to *be* the operational schema, it inherits every one of those requirements and stops being a meaning layer.

#### A row is an assertion by a source system, not a fact

This is the whole of the tabular intake, and it is the same discipline as `assertion_status` in the prose lane.

```text
OLTP row:
  account_id           = A-1188
  available_balance    = 1200.00
  transaction_timestamp = T

UMS claim — not "the balance is $1,200", but:
  BankingCoreSystem asserted:
    available balance of account A-1188 was $1,200 at T,
    under ledger snapshot L and record version V.
```

**The row's value is a report, not a truth.** "Balance = 1200" is not a fact about the world; it is what one system computed, from one snapshot, under one set of rules, at one moment. Compile it as a fact and you have destroyed the five distinctions that make the number usable:

```text
the operational record      what the row said
the source-system assertion that a system said it
the current serving balance what a live query returns now
the audited ledger balance  what the books say after close
the customer-facing view    what a permissioned API shows
```

Those five are routinely different numbers. A ledger that collapses them into one is not more unified — it is less accurate, and wrong in a way no query will reveal.

#### Entity tables and event tables are not the same kind of thing

This is where predicate-centric design earns its keep on tabular data. In the source system, `customer` and `order` look identical — both are tables with rows and columns. **In a predicate-centric schema they are different kinds of object**, and the foreign keys are the join structure.

| Source table | What it actually is | Compiles to |
|---|---|---|
| `customer` | an entity and its attributes | entity rows; `name`, `email` become attribute claims |
| `product` | an entity | entity row |
| `order` | **an event** — "customer placed order" | a hub: predicate `placed`, AGENT = customer |
| `order_items` | **an event per line** — "order contains N of product" | a hub per row: `contains`, AGENT = order, PATIENT = product, QUANTITY |
| `shipment` | **an event** — "order shipped" | a hub: `shipped`, PATIENT = order, RECIPIENT |
| `returns` | **an event** — "customer returned item" | a hub: `returned`, AGENT = customer, PATIENT = item |

**The foreign key is a role slot.** `order_id` inside `order_items` is not merely a pointer — it fills the AGENT slot of a `contains` predication. That is why predicate-centric compilation of a relational database is mechanical rather than judgmental: the schema already tells you the predication and its participants, and the work is naming the verb each row implies.

#### The three cases that need care

**1. A table with no natural verb is a state, not an event.** `inventory` (current stock level) is not "the warehouse holds 40 units" as a timeless fact — it is a stative predication *as of a time*: "Warehouse W had 40 units of product P at time T." Compile it as an entity attribute and you lose the timestamp, which is the only thing that makes a stock level meaningful. Stative hubs are legal (`BE`, `HAVE`) — the failure is dropping the time.

**2. A current-state table and its history are two different claims.** If `customer` has a `current_address` column and there is also an `address_history` table, those are not redundant. The column is "the address as of now"; the history is "these addresses at these times." Compiling only the column loses the history; compiling both without distinction produces contradictions that look like defects.

**3. Grain is the hardest judgment and the schema does not state it.** One row of `order_items` is a line, not an order. Getting the grain wrong makes a hub hold five participants where the sentence had three. **The grain is the predication's arity**, so read the primary key: it tells you what one row is *about*, and therefore what one claim is.

#### Four layers, and which one the UMS is

Keeping the tabular intake honest means naming where each kind of data lives:

```text
Master data         canonical party, organization, account, asset,
                    product, location, agreement, identifier
Operational data    orders, events, measurements, transfers, encounters,
                    status changes — the source system's own model
Semantic records    claims, evidence, candidate identity, grounding,
                    findings, decisions — THE UMS
Projection data     graph edges, warehouse facts, RAG chunks, UI fields
```

**The UMS is the third layer.** It reads from the first two and writes to the fourth. It does not replace the operational system, and an operational canonical model — if an organization has one — sits beside it as a feeder, not inside it.

#### Is an intermediate operational layer worth building?

Sometimes. It earns its keep when **many** operational systems must be integrated and their records need reuse before semantic adjudication — high-volume, strongly transactional sources where compiling every row straight into claims would be both expensive and premature. It is over-engineering when there are one or two sources, because it becomes an oversized enterprise data model that duplicates what the UMS already does.

**The test that matters: can the layer be skipped?** A pipeline that cannot skip its intermediate layer has made that layer a home. And the failure is quiet — an intermediate layer that holds almost nothing still looks healthy, because the checks that count rows pass on an empty table. That is the "built is not used" failure above, one layer up.

#### What this means for the build

**Nothing in this section adds a script to the prose lane.** The tabular intake is a separate engine with its own entry point, its own fixtures (a retail schema: customer, product, order, order_items, shipment, returns), and its own round-trip obligation — compile a row to claims, rehydrate, and check the row is recoverable. **Do not build it in the first pass.** The prose lane is the harder problem and the one this document specifies; the tabular lane is mechanical by comparison and should follow it.


**About the numbering: 11 and 12 do not exist, and their absence is not a missing step.** The numbers are inherited artifact names from the design conversation; when steps were merged and dropped, the numbers were not reissued. So the sequence runs `09 → 10 → 13 → RT`. A coder counting scripts will find fifteen and should not go looking for an eleventh or twelfth. **Do not renumber** — existing artifact names in the old code's outputs cite these numbers, and renumbering would break the lineage mapping between this document and the fixtures already produced. If a future step is added between 10 and 13, it takes the next free number above 13 rather than filling the gap.

### The step contract — what each step MUST do

This is the pipeline as designed. Each step has a **MUST** (the invariant it owes the next step — non-negotiable), a **SHOULD** (the way we expect to satisfy the MUST, which a coder may improve on but must not silently drop), and a **WILL** (what we intend next, not what exists).

**Read this table as the specification, not as a description of any existing implementation.** The implementation is being written from scratch against this document. A script that does not satisfy its step's MUST is wrong and gets rewritten, not accommodated. Where old code and this document disagree, this document governs.

| # | Step | MUST — the invariant owed to the next step | SHOULD — the expected way | WILL — intent |
|---|---|---|---|---|
| **01** | **Schema** | A database whose shape matches the companion DDL document exactly. Seeded closed vocabularies present. Re-running is idempotent. | A single schema script; refuse a wrong-shape database rather than migrating it. | — |
| **01.5** | **Normalize markup** | Mechanical markup is removed **before** the coordinate space is frozen: `<ref>` blocks and their contents, `{{templates}}`, `[edit]` links, table scaffolding. Every removal is recorded. **No LLM decides this** — markup is not language. Runs before 02, because 02's offsets are what every later stage filters over. | A deterministic regex/template pass per markup dialect; refuse unknown template syntax rather than guessing. | Additional dialects (LaTeX, Markdown tables) as sources require. |
| **02** | **Ingest — freeze the source** | The source is immutable from this point. Every later stage addresses text by **offset into this frozen coordinate space**, never by re-parsing a derived string. The document's structure is recorded: document, paragraph, sentence, clause spans, plus a content hash. | One parser pass; structure as spans. | — |
| **02.5** | **Defluff** | Presentation is dropped **only** under a declared policy, and **every decision is recorded** — kept or dropped, with a reason. Claim text is produced without restructuring. Offsets survive: downstream reads this as a **span filter over the frozen source**, never as re-parsed text. | Python proposes; an LLM decides what is presentation vs. claim (L8). Dense edited prose should be effectively a no-op that still records "we kept everything." | — |
| **03** | **Entity alias map** | Every mention resolves to **one** entity candidate or an explicit gap. The map groups **all** surfaces of one referent — proper names, titles, definite descriptions, fused phrases — into one entity. The anchor key (`fused_phrase_id → anchor_entity`) lands here. Unresolved mentions are marked, never left as bare tokens. | The "ONE map" design: entities plus every alias, with the most-formal form chosen as the canonical label. | Rebuild: the old map grouped by exact surface only, producing a 1:1 table — that is the A3 defect and it must not survive. |
| **03.5** | **Reference resolution** | Every pronoun is `RESOLVED`, `AMBIGUOUS`, or `UNRESOLVED`. **Never bind on proximity alone.** An unresolved pronoun stays a gap; it is not guessed. | Structural candidates from the alias map narrow the field; an LLM judges the narrowed set. | Additive — a coder may build the pipeline without it, but the gap it leaves is real. |
| **04** | **Burst into claims** | The sentence is decompressed into atomic claims — each one the smallest thing that can be wrong on its own. Every claim carries its verb dimensions (tense, aspect, voice, mood, polarity, modality, person, number, finiteness, valency, transitivity) and its clause nesting (`parent_predication_id`, `nesting_relation`). The five-field burst contract (`claim_text`, `fused_phrase`, `anchor_entity`, `relation_type`, `modifier_ordinals`) lands here. **No claim may be silently dropped.** | Python proposes candidate fused spans from structure; the LLM decides which burst and into which claims; Python validates nothing was lost. Bursting lives **here** — not in its own stage — because the clause tree is built here. **CE-IR's hyphen-tagged form is emitted here** as part of the claim text, not as a separate artifact. | The five-field contract and the four-type relation vocabulary are **built** (ums, 2026-10-29) — the vocabulary is a closed seed table (`burst_relation_type`) that stage 04 reads at run time, so prompt and validator cannot disagree. Relative clauses emit `NESTED_IN` with the clause kind in `method`. |
| **05** | **Composition** | Groups open only where C15 is nameable — boundary, type, order, parent. Links are **typed**. Nesting is **not** re-derived: step 04 owns it. | Typed links for `NESTED_IN`, `PRECEDES`, `CAUSES`; the anchor key is written as a LINK. | — |
| **06** | **Synapses — hub and spokes** | Every claim becomes a hub-and-spoke card: the verb at the centre carrying all verb dimensions and stance, participants on the fifteen closed roles. **Every role records how it was decided** (`tierA_*`, `tierB_*`, `tierC_*` — provenance of the judgment, not authority of a layer). An ambiguous role is `UNRESOLVED` with possibilities listed — never a guess dressed as a decision. **A role outside the fifteen is a validation failure, never stored.** | Python supplies structural evidence (dep labels, NER labels) as facts about position; **the LLM assigns every role** from the closed fifteen. Tier names record how contested the case was. | — |
| **07** | **Validate — before commit** | Structural guards run **before** anything is written to the ledger. A violation blocks the commit; it is not reported after the fact. | Exit codes distinguish a crash from a validation gate (see "The exit-code contract"). | — |
| **08** | **Materialize** | **The only writer to the database.** Bound SQL into the 3NF ledger. Nothing else writes. Every row traces to a span. | One writer module; refuse partial commits. | — |
| **08.5** | **GROUNDING — canonical ID** | **Every node carries a canonical ID — provisional at minimum.** Nothing is left without one. **Assignment is mandatory; grounding is optional but recommended.** When grounding runs, the provisional ID is searched against the dictionaries in order — public Synapedia (read-only, ~7.4M terms from WordNet + Wikipedia + Wiktionary) → prepared private → growing private → mint. A hit upgrades the namespace; a miss leaves the provisional ID and appends the term to the growing private dictionary. **Public never grows; only private does.** | Provisional IDs assigned first (sense-bearing, with a definition); the optional lookup is upgrade-only — it never changes a claim, a role, or a dimension. | Off by default so tests stay deterministic; enable with `--funnel` / `--llm` for live runs. |
| **09** | **Inspect** | Read-only. Queries the ledger; never writes. | — | — |
| **10** | **Rehydrate** | Reads the **ledger only — never the source text** (L9). Produces prose expressing every claim, in the target language's grammar. **Loses no claim.** | One batched LLM call from facts-only records. Receives the anchor key and modifier ordinals so it can rebuild fused phrases from atomic claims. Python checks accounting. **A CE-IR rendering may accompany a claim as a reading aid; it is never an input to reproduce.** | The default lane. A deterministic renderer may exist for comparison but must not be built on. |
| **13** | **Relation map** | Read-only projection: classify each synapse and build the hierarchy. Its absence does not gate the round trip. | — | — |
| **RT** | **Round-trip evaluate** | Compares rehydrated against the **frozen source**. Reports critical loss as a **finding**, not a crash — a loss means the instrument worked. | Two instruments: preservation (did what we stored come back?) and discrimination (do different meanings get different shapes?). | — |

### The LLM-vs-rules boundary — what decides what, stage by stage

This section exists because the previous build failed in exactly one way: **Python was deciding language questions.** The codebase grew to 83 modules because each failure was answered by adding an English-specific rule — a word list, a regex, an `if/elif` chain — and each new rule collided with the ones before it. The system that resulted could not be fixed, only replaced. This section is the guard against repeating it.

The test for every stage is one question: **is this a language question or an accounting question?**

- A **language question** — does this word mean time or place? is this subject an agent or an experiencer? is this sentence presentation or claim? which of these readings is right? — is answered by an LLM. Always. No exceptions, no fallbacks that guess.
- An **accounting question** — did every claim survive? does this row point at a valid span? are the offsets monotonic? does the count match? — is answered by Python. Always. Python does not guess; it either verifies or raises.

The dividing line is not "how hard is it." It is **whether the answer requires knowing a language.** A question that needs English knowledge in the answer is a language question even when the answer is obvious to a human — that is precisely the kind of fact that got hard-coded 83 times.

Per stage:

| # | Step | The LLM decides (language) | Python merely checks (accounting) | Flag |
|---|---|---|---|---|
| **01** | Schema | *nothing* | Everything: table shapes match the DDL, closed vocabularies seeded, idempotent re-run. Pure accounting. | — |
| **02** | Ingest | *nothing* | Segmentation output, offsets, spans, content hash. spaCy/Stanza tokenize and tag; that is a model doing structure, not a word list. **Its output is an evidence packet carried inside the LLM prompt, not an artifact that decides roles** — labels are read as position, never as function. Label vocabularies differ per language (measured: TIGER in German, `obj`/`case` in Spanish), which is the second reason labels may not become roles. | — |
| **02.5** | Defluff | **What is presentation vs. claim** — "as I was saying," "if I may," "to put it another way" are only recognizable as fluff by knowing the language. The declared policy (`--coverage broad`) frames the question; the LLM answers it per sentence. | Every decision is recorded with a reason; the count reconciles; offsets survive as a span filter over the frozen source. Python checks the *bookkeeping of the decision*, never makes it. | **WATCH** — see F2 |
| **03** | Alias map | **Whether two surfaces are the same referent.** "Ludwig," "the young composer," "the aging symphonist," "Beethoven" — grouping them is a language-and-world question. Also the most-formal-form choice. Exact string hits are accounting; *deciding they name one thing* is judgment. | Exact surface match; candidate generation; the grouping row is written with every surface; unresolved mentions are marked rather than left as bare tokens. | — |
| **03.5** | Reference resolution | **Which entity a pronoun names.** "it" after two candidate antecedents is a language question. Python narrows candidates by structure (number, gender, recency as *evidence*, never as the answer); the LLM adjudicates within that narrowed set. | The outcome is one of three states; proximity alone never binds; unresolved stays a gap. | — |
| **04** | Burst | **Which candidates burst, into which claims, with which relation type.** The four-test discriminator describes *what the LLM should consider* — it is prompt text, not an algorithm. Verb dimensions (tense, aspect, voice, mood, modality, polarity, person, number) are read from the language. | Candidate fused spans proposed from structure; nothing lost — every source token accounted for; the five-field contract present on every claim. Python validates completeness, not correctness of the split. | — |
| **05** | Composition | **Whether C15 is nameable** — does this collection of claims form a unit with a boundary and a type? A world-ish grouping is a judgment. Nesting is *not* re-derived here; step 04 owns it. | Links are typed; nesting not duplicated; the anchor key is written as a LINK. | — |
| **06** | Synapses | **Every role that structure cannot settle.** AGENT vs THEME vs EXPERIENCER for "the stove is hot" or "Carter saw Cole leave" is a language question. Tier A proposes candidates from dep arcs — structure, legal. **Tier B as currently written is the problem: see F1.** | Tier A map application; ambiguity preserved as `UNRESOLVED` with possibilities; the `method` string records which tier decided. Python never silently collapses an ambiguous candidate. | **VIOLATION — F1** |
| **07** | Validate | *nothing* | Everything: structural guards run before commit; a violation blocks; exit codes distinguish crash from gate. Pure accounting. | — |
| **08** | Materialize | *nothing* | Everything: sole writer; bound SQL; every row traces to a span; refuse partial commits. Pure accounting. | — |
| **08.5** | Canonical ground | **The sense-bearing provisional ID and its gloss** — "bank" financial vs river is a language question; "book" as written work vs reserve is a language question. The lemma+POD+namespace *format* is accounting; choosing the microgloss is judgment. | Every node ends with an ID; format is five-field; namespace is one of the closed set. Python checks presence and shape, not sense. | — |
| **09** | Inspect | *nothing* | Everything: read-only; queries the ledger; never writes. Pure accounting. | — |
| **10** | Rehydrate | **All of it.** Every word — tense, aspect, voice, mood, agreement, articles, prepositions, word order, connectives — is the LLM's to choose, in the target language's grammar. "Hypothesize what the text read," never "reproduce this text." A deterministic renderer may exist *for comparison only* and must not be built on. | Claim accounting: no claim lost; every ledger row realized; the prompt boundary excludes the source (L9). Python checks *coverage*, never *wording*. | — |
| **13** | Relation map | **Classification of each synapse** into the hierarchy — is this causal or sequential? is this a taxonomy or a mereology? Read-only; absence does not gate. | Reads only; does not write. | — |
| **RT** | Round-trip | **Nothing.** The comparison is mechanical — did what we stored come back? Scoring may use embeddings, which are a model's judgment of similarity, but the *finding* is accounting. | Comparison against the frozen source; critical loss reported as a finding with exit 4, not a crash. | — |

**Read the "Python merely checks" column as the only legal work for Python in that stage.** If a coder finds themselves writing a table of English words in any of those columns, the design has been violated — stop and move the decision to the LLM lane. The previous build's failure mode was not malice; it was a coder hitting an ambiguous case and reaching for the nearest tool. The nearest tool is always a word list. That is the trap this column exists to name.

#### F1 — Stage 06's dep-arc map and "context rules" both encode grammar in Python

This is the most important finding in this section, because it is the exact defect that produced the 83-module build. The old design put role decisions in Python at two points, and both were defended as "structure."

**The dep-arc map.** The original design mapped parser labels straight to role candidates:

```text
nsubj     → AGENT_CANDIDATE
nsubjpass → PATIENT_CANDIDATE
dobj      → PATIENT_CANDIDATE
dative    → RECIPIENT_CANDIDATE
pobj      → THEME_CANDIDATE
```

and called it legal because "this is structure, not vocabulary." That defence is wrong. A dependency label tells you a token's **syntactic position**; a role tells you its **semantic function**; mapping one to the other is a grammatical assertion. Every row above fails on ordinary English:

- `dobj → PATIENT`: "the book cost me five dollars" — the book isn't damaged or created, it's a THEME.
- `dative → RECIPIENT`: "she baked him a cake" when it was never handed over — BENEFICIARY, not RECIPIENT. The document's own role definitions make this distinction explicit and the map collapsed it.
- `nsubj → AGENT`: "the stove is hot" — subject, no agent. The document says this in bold in the role section and the map contradicts it.
- `pobj → THEME`: depends entirely on what the preposition means — "with a knife" is INSTRUMENT, "at noon" is TIME.

Four out of five rows contradict role definitions stated elsewhere in this same document. That is the signature of a grammar rule: it looks tidy until you check it against the meaning.

**The "context rules" tier.** Three of its four rows were conditionals keyed on verb classifications — "AGENT_CANDIDATE + verb classified psych/perception → EXPERIENCER." The document elsewhere admits the classification is an LLM call (`classify_verb_semantics()` replaced the 22-word `EXPERIENCER_LEMMAS` list). Encoding the *answer* as a conditional while asking the model for the *classification* moves the rule up one level without removing it. The tell is in the `method` strings: `tierB_experiencer_llm` admits judgment; `tierB_stative_subject` and `tierB_active_subject` name no LLM and read as pure rules. They are the same kind of decision.

**Why this matters more than it looks.** These two blocks are small and plausible, and they are exactly what a coder will build first — the dep-arc map is the obvious way to get roles out of a parser, and "context rules" is the obvious way to clean up its misses. A coder who implements either one literally has written English grammar in Python, in the first week, with the document's apparent blessing. Then the long tail arrives: "the window broke" needs no agent, "the meeting lasted an hour" needs no patient, "he took offense" has an object that isn't a patient. Each fix is another condition. That is how 83 modules happened.

**The resolution — Python supplies evidence, the LLM names the role.**

- **Python reports structure as facts about position**, never as roles: *"this token is the subject of 'broke'"*, *"this token is a direct object"*, *"this token carries NER label GPE."* These are true statements about the parse that do not assert a meaning.
- **The LLM assigns each participant a role from the locked fifteen**, given the evidence packet, the claim text, and the role definitions. It may never invent a sixteenth — a role outside the canon is a validation failure.
- **The tiers survive as provenance, not authority.** A role assigned from a clean evidence packet is `tierA_*`; one that needed a second look is `tierB_*`; one not decided is `tierC_*`. Every tier denotes LLM judgment; the tier name says *how contested* the case was, which is what a query actually wants to know.
- **What Python keeps is genuinely mechanical:** enforcing that the returned role is in the closed set, that every participant got an outcome, and that `UNRESOLVED` carries its candidates. Counting, not reading.

The document's `method` strings should be read this way and the naming kept — but a coder must not read `tierA_map` as "Python decided this." It means "the evidence was clear when the model decided."

#### F2 — Stage 02.5's defluff needs its policy to name the LLM's authority

The row is correct — "Python proposes; an LLM decides what is presentation vs. claim (L8)" — but the word "proposes" needs pinning down, because a coder can read "propose" as "narrow the set so the LLM only chooses among my options," which reintroduces the defect in a subtler form. The old build's fluff detection was a list of phrases; if Python "proposes" candidate fluff spans from such a list, the LLM is being asked to ratify a word list's output rather than to read the sentence.

**The resolution:** Python's proposal is structural only — sentence boundaries and candidate spans where a discourse marker *could* sit. The question put to the LLM is open: **"Does this sentence carry a claim, and if only part of it does, which part?"** An LLM must be able to mark a sentence as fluff when Python proposed nothing, or as claim when Python's proposal said fluff. The recorded decision must name the decider, exactly as the `method` string does for roles. A defluff row with no decider named is unauditable, and an unauditable decision is how "we dropped 40% of the text" goes unnoticed.

---

### The exit-code contract — read this before treating a non-zero exit as a failure

A coder who does not know the difference between a crash and a finding will "fix" a correct result.

| Exit | Meaning | Does the run stop? |
|---|---|---|
| `0` | Step succeeded | no — continues |
| `1` | Execution error | **yes** — fail-fast |
| `2` | Execution error | **yes** — fail-fast |
| `3` | **Validation gated** — structural guards failed; nothing committed | **yes** — only validation may gate |
| `4` | **Critical semantic loss found** — the round trip lost meaning | **no.** This is the product working. Record it and complete the run. |

That last row is the one that costs people time. A round-trip loss means the instrument *found* something — it is the finding the whole pipeline exists to produce. Treating exit 4 as a crash and suppressing it is how a pipeline gets a green build and a broken ledger.

### How the lanes join — and the three rules that make the join honest

The script lists above give the order. These are the rules about the join itself, and each one is load-bearing:

**1. One step, one transformation. Never merge two transformations into one step.** A step that both extracts and resolves cannot be debugged, because a defect in either half looks the same from outside. When a step's job grows to include a second judgment, split it and give the new step its own artifact.

**2. The database is the only interface between the lanes.** Lane 1's last write is the ledger at step 08; Lane 2's first read is that same database at step 10. **Nothing else crosses.** No intermediate artifact is passed between the lanes, and the rehydrator does not receive the source text. That is L9, and it is what makes the round-trip score mean anything: if the rehydrator could see the source, it would be reading the answer rather than reconstructing it.

**3. Every step reads the previous step's artifact and writes its own.** A step may be run alone against the artifact before it, which is how you test one step without running the pipeline. A step that reads two artifacts must name both — that is a real dependency, not an accident.

### The burst decision — where it lives

**Bursting belongs to step 04, not its own step.** The reasoning is structural, and it does not depend on any existing module:

- The burst decision needs the clause tree. Step 04 builds the clause tree — nesting relations for complements, adjuncts, relative clauses, appositives. Bursting anywhere else means re-deriving structure that already exists.
- The burst decision is the *same judgment* as "is this phrase fusion or an aside" — which is what decides whether an aside carries the clause's negation. Splitting the two decisions puts one in each of two steps and lets them disagree.
- A standalone burst step would violate "one step, one transformation" by adding a transformation whose only job is to undo a previous step's fusion.

**What each step does with it:**

- **Step 04** proposes candidate fused spans from structural features (multiple modifiers on one head, appositive structures, relative clauses), the LLM decides which candidates burst and into which claims, and the output carries the five-field contract plus the anchor key.
- **Step 03's alias map** consumes the `fused_phrase_id → anchor_entity` keys and groups the entity variants. The map must exist *before* bursting so the anchor has a destination — which is why the "alias resolution before or after bursting" question matters and why the answer is *before*.
- **Step 05** consumes burst claims as ordinary predications and writes the anchor key as a LINK — the same path it uses for nesting.

**Do not split bursting into its own step.**

---

## Python counts; the LLM reads (L3)

Python + spaCy/Stanza do segmentation, POS/lemma/morph, dependency arcs, offsets, dates, exact alias hits, validation, SQL — **mechanical work**. **Every language question belongs to the LLM**: sense disambiguation, ambiguous attachment, causal-vs-sequential classification, role assignment, verb-dimension reading, prose realisation — batched (L5), Python validates and commits (L3), `LEGAL_GAP` when off (L6). **Never a word list (L8).**

The parser and the model are **two tracks inside a step, not two stages** (decided 2026-10-27; see "Why the parser runs alongside the LLM" below). The parser's output does not flow downstream as an artifact — it travels *inside the LLM prompt* as an evidence packet. Python keeps what must be deterministic (tokens, offsets, spans, POS, lemma, dep arcs); the model takes what requires reading the language. Neither corrects the other as a step, and the model may overrule the parse — that is the design, not a bug.

The name of this section used to be "Deterministic-first," and that name was the trap. "Deterministic first" reads as permission to decide in Python whatever looks easy, and almost every language question looks easy right up until you hit its long tail — "the book cost me five dollars," "she baked him a cake" that never arrived, "the stove is hot." A coder who treats the parser's `nsubj` label as an AGENT has written a grammar rule, and the old build wrote thousands of them this way. **The line is not "how hard is it" — it is "does the answer require knowing the language."** If it does, the model answers it; Python only counts, validates, and stores.

**What "evidence, not conclusion" means concretely.** Python tells the model: *this token is the subject of the verb 'broke'; this token carries the NER label GPE; this token is an indirect object.* Those are facts about the parse. Python does **not** tell the model: *this token is an AGENT.* That is a grammatical assertion, and a grammatical assertion in Python is the failure this document exists to prevent — in one language its exceptions are long, and across the languages this pipeline must serve it cannot be finished at all. The parser gives position; the model gives role.

### Why the parser runs alongside the LLM instead of feeding it as a stage (decided 2026-10-27)

> *Naming note:* "lane" already means the prose→SQL / SQL→prose build split (§"The two lanes and the script list"). Below, **"track"** means the parser-vs-model division inside a single step — two ways of producing evidence for the same decision, not two pipelines.

The pipeline needs a dependency parse. Three ways to get one were considered; this is the decision and the reason, so nobody re-litigates it without new evidence:

- **A — LLM only.** Rejected. Tokenization would cost inference per document when a deterministic tokenizer does it free and exactly. More decisively, **the LLM cannot reproduce character offsets reliably**, and every claim in this pipeline traces to a span in the frozen source. A span you cannot reproduce is lineage you cannot trust. The model still reads the text — it just does not own the coordinate space.
- **B — spaCy only.** Rejected. This is the 83-module build. It works only while dependency labels are read as roles, and §"Role assignment — evidence in tiers, the LLM names the role" shows why that is a grammar rule in Python. Label vocabularies also differ per language model, so B is a different set of rules per language.
- **C — both, on two tracks.** **Adopted.** Python runs the parser for *accounting*; the LLM reads for *meaning*. The tracks do not compete and neither corrects the other as a stage — the parser's output is an **evidence packet** that travels *inside the LLM prompt*, and the model's answer is authoritative for meaning.

**What each track owns:**

| Track | Owns | Why it is safe there |
|---|---|---|
| **Parser → Python** | Tokens, **character offsets**, sentence boundaries, POS tags, lemmas, morphological features, dependency arcs, NER labels | Mechanical and reproducible. Offsets must be deterministic or provenance collapses. |
| **LLM** | Role assignment, sense choice, ambiguous attachment, verb dimensions (tense/aspect/voice/mood/modality/polarity), causal-vs-sequential, prose realisation | Language questions with long tails. |

**The packet states position, never meaning.** For each claim's verb it lists which tokens are its subjects, objects, complements and prepositional objects, with NER labels where present — *"token 5 'broke' is the head; token 4 'wind' is its subject; token 6 'window' is its direct object."* That sentence is legal. *"token 4 is the AGENT"* is not. The model receives the packet, the claim text, and the fifteen role definitions, and assigns each participant from the closed set — or `UNRESOLVED` with candidates named. Python then checks only what accounting can check: every participant has an outcome, and the outcome is a member of the canon.

**The model may overrule the parse, and that is the point.** "I saw the man with the telescope" has an attachment the parser can get wrong; "which he composed" can be misread for voice. The packet is *evidence*, the model's reading is *authoritative*, and a model that consistently disagrees with the parser on one construction is telling you where that language's parser is weak — worth logging, never worth hard-coding.

### What the parser is good at, and what it is not (measured)

Because the parser now runs on the accounting track rather than as its own pipeline stage, its quality matters only there — but "accounting" is not "always correct," so the limits are recorded here. The roster is not the problem: the ~40 major languages are all covered (`code/language.py` maps 41 codes, `en` … `ko`). Depth varies per language, and these were measured on this codebase:

- **POS tagging — excellent.** spaCy's strongest task. It is also the safest to automate, because part of speech is genuinely syntactic: "book" as noun or verb is decidable from local context without knowing what the sentence means. A mis-tag usually costs nothing downstream. (Note the tag *labels* vary by model too — `en_core_web_sm` emits Penn Treebank tags like `VBD`/`NN`, `de_core_news_sm` emits TIGER tags like `VVFIN`, `es_core_news_sm` emits UD tags like `VERB`/`NOUN`. Always read `pos_`, the language-neutral coarse class, not `tag_`.)
- **Lemmatization — good, uneven by language.** English is genuinely good. But **`zh_core_web_sm` returns `lemma_ = ''` for every token** — measured, and it caused NULL `head_lemma` and a NOT-NULL failure in materialize. Chinese has no inflection to strip, so the surface *is* the lemma, and the fix is structural (fall back to surface text when the lemma is empty), not a word list. Agglutinative languages (Turkish, Finnish, Hungarian) remain where lemmatizers are weakest, since a lemma can sit several suffixes deep. Treat the lemma as a **lookup hint** the canonical-ID step corrects, not as truth.
- **Dependency labels — useful evidence, and the label scheme varies by model.** The label *vocabulary* is not the same across spaCy's models, so a rule keyed on one label name silently does nothing in another language. **Measured 2026-10-27** on five installed models with the same sentence shape ("the wind broke the window"):

  | Model | Labels emitted | Scheme |
  |---|---|---|
  | `en_core_web_sm` | `nsubj`, `dobj`, `dative`, `det`, `nummod` | pre-UD (CLEAR-style) — `dobj`/`dative`, not UD `obj`/`iobj` |
  | `de_core_news_sm` | `sb`, `oa`, `da`, `nk`, `mo` | TIGER — subject is `sb`, accusative object `oa` |
  | `es_core_news_sm` | `nsubj`, `obj`, `iobj`, `det` | UD |
  | `fr_core_news_sm` | `nsubj`, `obj`, `iobj`, `aux:tense`, `acl` | UD |
  | `zh_core_web_sm` | `nsubj`, `dobj`, `nmod:tmod`, `aux:asp` | mostly UD, but `dobj` is pre-UD |

  The consequence in the old build was real: English-keyed logic looking for an object found **none in German** (it looks for `dobj`, German emits `oa`) and **none in Spanish** (it looks for `dobj`, Spanish emits `obj`). In one measured case **every Spanish prepositional object was dropped from the ledger** because `obl` was not renamed to `pobj` — and the runs looked successful. **This is why labels may never become roles:** the vocabulary itself changes when the model changes, so a label→role map is a different set of grammar rules per language. Read labels as position; let the model decide function.
- **Morphological features — incomplete in both spaCy model sizes.** Neither `sm` nor `lg` emits `Mood` on verbs or `PronType` on determiners, which produced the one measured collision in `semantic_adequacy`: "All the students left" and "Some students left" compiled to **identical ledger shapes**. The columns exist so the LLM leg has somewhere to commit; until it does, a missing feature is a `LEGAL_GAP`, not a default.
- **NER — good and fast, imperfect.** Boundary errors on multi-word names and misses in unusual contexts. **The pipeline does not depend on it:** location and time come from prepositional structure plus the model's role assignment, so NER is optional evidence rather than a required input. Skipping it costs nothing and removes one more per-language vocabulary to maintain.

---

## Storing the IRs for traceability

Every stage artifact is stored so the pipeline can be debugged and analysed later — and so "verse 2:15 lost the 'flesh' distinction" can be traced to a specific stage rather than guessed.

For each stage artifact, the schema keeps:

- **The artifact itself**, keyed by document and stage, with its own ID so later stages can cite it.
- **The lineage edge** — which artifact this one was produced from. That is what makes loss traceable to a stage.
- **The span mapping** back to the frozen original. Defluff preserves original offsets by construction; each later stage should too, or the lineage is decoration.

**Do not store IRs as opaque JSON blobs in a single column.** If they are blobs, "do analysis later" becomes "parse blobs later," and the point of 3NF is lost. Store the structured parts as rows — claims, participants, tags — and keep the raw artifact only as the frozen evidence of what the stage actually emitted. The structure is what you query; the blob is what you audit against.

### The five fields in the schema — where each one actually lives

> **STATUS: BUILT (ums rebuild, 2026-10-29).** The `fused_phrase` and `fused_phrase_modifier` tables match this DDL column-for-column, and `predication.fused_phrase_id` landed the same day; 102/102 predications linked, 0 orphans.

The contract describes five fields. This is where each one lands; the DDL below is what was implemented against the tables that already exist.

**`claim_text`** — already exists as the predication's own text. It is the `predication` row plus its `synapse` row; no new column. The burst claim *is* a predication.

**`fused_phrase`** — the compressed string. This needs a row. It is not a character span (L8 forbids stitching), so it is a **structural node**:

```sql
CREATE TABLE fused_phrase (
    fused_phrase_id  TEXT PRIMARY KEY,
    document_id      TEXT NOT NULL REFERENCES document(document_id),
    source_span_id   TEXT NOT NULL REFERENCES source_span(span_id),
    phrase_text      TEXT NOT NULL,      -- the compressed string, as evidence
    phrase_subtype   TEXT NOT NULL,      -- modifier_fusion | appositive_fusion
    anchor_entity_id TEXT REFERENCES entity(entity_id),   -- NULL for appositive
    relation_type    TEXT NOT NULL,      -- the four closed types; NESTED_IN uses the join
    burst_count      INTEGER NOT NULL DEFAULT 0
);
```

**`anchor_entity`** — the FK above. For modifier-fusion it points at the head noun's entity. For appositive-fusion it points at the *named referent*, and the relation is emitted as its own claim — the column still points at Ava, but the claim is `Ava = Bob's girlfriend`, not "Ava has an attribute."

**`relation_type`** — the closed column above. Four values: `modifier_fusion` / `appositive_fusion` on `phrase_subtype`, and `attribute` / `topic` / `transfer` / `identifying_apposition` on the claim's own relation. Relative clauses do **not** get a burst type; they get a `semantic_link` row with `link_type = NESTED_IN` and `method = relcl`.

**`modifier_ordinals`** — an ordering row, one per modifier:

```sql
CREATE TABLE fused_phrase_modifier (
    fused_phrase_id  TEXT NOT NULL REFERENCES fused_phrase(fused_phrase_id),
    ordinal          INTEGER NOT NULL,      -- position inside the phrase, 1-based
    modifier_text    TEXT NOT NULL,         -- "small", "red", "very interesting"
    predication_id   TEXT REFERENCES predication(predication_id),  -- the burst claim
    carried          INTEGER NOT NULL DEFAULT 0,  -- 1 = not burst, stays on noun_phrase
    PRIMARY KEY (fused_phrase_id, ordinal)
);
```

`carried = 1` is the "don't burst" branch — "around" in "around noon" gets a row with `carried = 1` and no `predication_id`, because it stays on the TIME spoke's precision rather than becoming a claim. That single column is what makes the carried-vs-burst distinction queryable instead of implicit.

**The burst claims themselves** need no new table. Each burst claim is an ordinary `predication` + `synapse` row. What marks it as a burst product is its `fused_phrase_id` FK:

```sql
ALTER TABLE predication ADD COLUMN fused_phrase_id TEXT
    REFERENCES fused_phrase(fused_phrase_id);   -- NULL = not a burst product
```

**Why `fused_phrase` is its own table rather than a column on `predication`:** one fused phrase produces several claims (four in the walk-through's FP2), so the phrase must be the row and the claims the many side. A column on `predication` would duplicate the phrase string four times and lose "these four came from one phrase" — which is the whole point of the anchor.

**And the anchor key as a LINK.** Because `fused_phrase` is a structural node and `entity` is a node, the "unpacked_from" relation between them is a `semantic_link` row:

```text
semantic_link  fused_phrase:FP2 ──PART_OF──▶ entity:E_book   (family RELATE)
```

That is what makes "these four claims came from one phrase" a stored fact instead of an adjacency guess — and it is queryable as `SELECT * FROM semantic_link WHERE source_id = 'FP2'`.

### Role assignment — evidence in tiers, the LLM names the role

The role definitions above tell you *what each role means*. This tells you *how the pipeline arrives at one*.

**The governing rule first, because it decides everything below.** The fifteen role names are **locked canon**. The LLM chooses among them and may never invent a new one. It cannot return `EXPERIENCER_OR_BENEFICIARY` or `AGENT_SECONDARY` or a role named after the verb — a role that is not one of the fifteen is a validation failure, not an outcome. Python enforces this mechanically: the stored value must be a member of the closed set, or it is `UNRESOLVED`. That check is accounting and it is the only role check Python performs.

Within that closed set, **the LLM does the choosing.** The reason is the one that drives the whole document: deciding whether a noun phrase is an AGENT or a THEME is a language question — "the wind broke the window" and "the wind blew" put the same noun in the same syntactic slot with different roles — and language questions have long tails that deterministic rules cannot close. In one language, in one dialect, in one genre, the exceptions outnumber the rule. Across the languages this pipeline must serve, the rules cannot be finished at all. So the roles are named canonically and assigned by judgment.

**What Python supplies is evidence, not a decision.** The parser's dependency labels and the named-entity labels are facts about structure, and they are passed to the model as *evidence about this token's position* — never as a role. The distinction matters and the old design blurred it:

```text
LEGAL evidence (what Python reports):
  "this token is the subject of the verb 'broke'"
  "this token is a direct object"
  "this token is an indirect object"
  "this token is a copular complement"
  "this token carries the NER label GPE"

NOT LEGAL (what Python must not conclude):
  nsubj     → AGENT          ← grammatical assertion; fails on "the stove is hot"
  dobj      → PATIENT        ← fails on "the book cost me five dollars"
  dative    → RECIPIENT      ← fails on "she baked him a cake" when it never arrived
  pobj      → THEME          ← depends entirely on what the preposition means
```

Every row in that second block is a grammar rule in Python — the exact thing L8 bans and the exact thing the old build did. A subject is not an agent; a direct object is not a patient; an indirect object is a recipient until you know whether the thing was handed over. Those are language judgments, and they are the model's to make.

**So what does Python's "tier A" still do?** It assembles the evidence packet: for each claim's verb, which tokens are its subjects, objects, complements, and prepositional objects, with their NER labels where present. That is a *reading of the parse*, which is structure. The model receives that packet plus the fifteen role definitions and the claim's text, and assigns each participant a role from the closed set — or `UNRESOLVED` with candidates named.

**Tier B — the second judgment pass, on the residue.** After the model assigns roles, some remain genuinely ambiguous — "the stove is hot" resolves its subject as THEME or AGENT depending on whether you read "hot" as a property. The document previously called this tier "context rules" and wrote its rows as conditionals:

```text
AGENT_CANDIDATE + verb classified psych/perception  → EXPERIENCER  (conf 0.85)
AGENT_CANDIDATE + copular or stative predicate      → THEME        (conf 0.85)
AGENT_CANDIDATE + dynamic verb                      → AGENT        (conf 0.80)
THEME_CANDIDATE                                     → THEME        (conf 0.80)
```

**Three of those four rows are grammar rules**, and the document elsewhere admits it — the removed `EXPERIENCER_LEMMAS` list "was replaced by `classify_verb_semantics()` — one batched call... asking 'is this subject an EXPERIENCER rather than an AGENT?'" Asking the model is right; encoding the answer as a conditional is the same defect one level up. "Is this verb psych/perception?" "Is this predicate copular or stative?" "Is this verb dynamic?" are language questions with long tails — exactly what the model is for.

**The resolution:** Tier B is a second **LLM** pass, not a rules table. Its rows are questions put to the model, not conditionals Python evaluates:

```text
verb semantics:   "Is this verb's subject an EXPERIENCER (feels/senses) or an AGENT (acts)?"
predicate kind:   "Is this predicate stative/copular (a state) or dynamic (an action)?"
```

The answers land in the same closed vocabulary and carry confidence. **What Python keeps from Tier B is the part that is genuinely structural:** once the model says "stative," Python may record the downgrade. The *downgrade* is accounting; the *classification* is judgment.

**The tier names are about provenance, not authority.** A role resolved at tier A means "assigned from a clear evidence packet" — not "decided without the model." A role resolved at tier B means "assigned after a second look at a case the first pass left open." A role at tier C means "not decided, and we say so." Every role's `method` string records which pass assigned it, so a query can separate clean cases from contested ones. **No tier is a Python decision.** The naming survives because knowing *how confident* an assignment is matters; the old naming's implication that lower tiers are deterministic does not survive and should not be reproduced.

**Tier C — unresolved, honestly.** Anything ambiguous or unknown returns `role = None`, `status = "UNRESOLVED"`, with the possibilities listed:

```text
ambig *_OR_* candidate → UNRESOLVED  method=tierC_ambiguous  possibilities=[...]
unknown candidate      → UNRESOLVED  method=tierC_unknown    possibilities=[cand]
```

**The provenance trail.** Every resolved role carries its `method` string — `tierA_*`, `tierB_*`, `tierC_*`. That string records **how contested the assignment was**, not which layer decided: every tier denotes LLM judgment. A role at `tierA_*` was assigned from a clean evidence packet; one at `tierB_*` needed a second look; one at `tierC_*` was not decided and carries its candidates. A role resolved at `tierA_map` at 0.95 and one at `tierC_ambiguous` at 0.0 are not the same kind of fact, and the ledger says so. **What the string must not be read as:** "Python decided this." Python assembled the evidence and validated the answer's membership in the closed set; the model chose the role.

### The rehydration prompt — the actual text

The rehydration step's prompt is the real prompt. Its structure, in order:

**`<system>`** — "You are the grammar authority for a prose compiler. You receive facts extracted from a document and you write the words that express them. Python does the accounting. You do all language knowledge."

**`<big_picture>`** — states the ledger model and the boundary: *"The original document is NOT provided and must NOT be reconstructed: no stored text snippets exist, and character positions are not to be used for gluing."* Then: *"Your output is rendered from the ledger's MEANING only. It does not have to match the source's wording. It must be grammatical in the target language and must express every claim."*

**`<context>`** — the field glossary the model reads. Each claim arrives as a compact fact record:

```text
i          claim ordinal (document order; binding)
paragraph  stored paragraph ordinal; same ordinal = same paragraph
parent     ordinal of the claim this one nests inside, or -
nest       CONTENT | MODIFIER | ADJUNCT — the structural relation to the parent
voice      active | passive
verb_dim   tense/aspect/mood/person/number/polarity/modality as stored
roles      role codes bound to participant surfaces, in source order;
           a role may repeat (coordination)
text       the participant's surface exactly as the source wrote it — DATA, not to be re-derived
marker     a connective or clause marker the source printed verbatim, or -
```

Special role markers the prompt defines: `ADVERBIAL` marks an adverb or discourse aside that must go where the language puts it, **never in a subject slot**; `[joins-previous]` marks a part the source connected to the previous part with printed punctuation, and the model must render the two as ONE fact — with a measured failure recorded in the prompt itself: a date range printed with a dash came back as a comma list, which loses the range. "A comma is NOT a range."

**`<rules>`** — eleven numbered rules. The binding ones:

```text
R2  Express EVERY claim exactly once. No merging unless nested. No dropping. No adding.
R3  Keep document order. Claim i must not be stated after claim i+1.
R4  Group by paragraph ordinal.
R5  YOU choose every word: articles, determiners, case markers, prepositions,
    auxiliaries, tense and aspect marking, agreement, connectives, conjunctions,
    relative-clause attachment and word order. Follow the grammar of the target,
    not the order of the fields.
R6  Voice is binding. passive = PATIENT is subject, AGENT expressed however the
    target language expresses an agent.
R7  Polarity is binding. Never render a negated claim as affirmative.
R7b Tense AND aspect are binding — dropping the perfect and writing plain past is
    a MEANING LOSS, not a simplification. If the target cannot express the stored
    aspect, say so in the manifest's gaps list instead of silently flattening it.
R8  Participant text is copied verbatim. If case/agreement forces a change, mark it
    in the manifest's adjusted list.
R9  When a value is '-' or '?' and the grammar requires it, write [LEGAL_GAP] and
    record the field in gaps. Do NOT guess. A visible gap is correct output; an
    invented word is a defect.
R10 Nested claims: render the child inside its parent's sentence with the
    connective the target language requires. When the marker field is '-', the
    connective choice is YOURS. When it holds a printed string, prefer that string.
R11 No markdown fences. No commentary outside the answer tags.
```

**`<output_format>`** — a JSON manifest the pipeline validates against:

```json
{"sentences":[{"id":"s1","claims":[0,1],"paragraph":0,"text":"..."}],
 "unplaced":[{"claim":7,"reason":"..."}],
 "gaps":[{"claim":2,"field":"tense","note":"..."}],
 "adjusted":[{"claim":2,"surface":"...","why":"..."}]}
```

**The validation invariant:** *"No claim may be missing from BOTH sentences and unplaced."* That is how the pipeline proves rehydration dropped nothing — every claim ordinal must appear in exactly one sentence or in `unplaced` with a reason.

**`<sample>`** — one shape demonstration in an imaginary language `xx` that puts the verb last, marked explicitly: *"This sample is ONLY a shape demonstration. It is not data from your document and its wording must not be copied."* An example is not a grammar rule — it constrains no language — which is why an example is legal under L8 where a word list is not.

**What the prompt does not contain:** the source document. Not as text, not as snippets, not as character positions. The only input is the fact records. That is L9 enforced at the prompt boundary — and it is why the round-trip score means something.

**The `[LEGAL_GAP]` marker** is a single constant (`GAP = "[LEGAL_GAP]"`) used in the prompt *and* looked for by the evaluator and the LLM grader. A gap is therefore measurable, not silent — Law 12's "a lossy view declares what it dropped" implemented as a searchable string.

### The five fields — three failure modes to avoid

The burst contract's DDL exists to prevent three specific mistakes:

**Do not store the fused phrase as a character span.** A span invites stitching, and stitching breaks the moment the text is rewritten or translated. The phrase is a node with its own ID and its own text; the binding is the FK, not the offsets.

**Do not put `anchor_entity` on the claim as a role.** The anchor is not a thematic role — it does not bind a participant inside one predication. It is a LINK between the phrase and the entity. Putting it in `synapse_participant` would make "book" a participant of "The book is red," which it already is as THEME — two rows for one binding.

**Do not let the appositive case collapse into the modifier case.** "His girlfriend Ava" with `anchor_entity = Ava` and "his girlfriend" as an ATTRIBUTE would store "Ava is a girlfriend" — but the sentence says "Ava is *Bob's* girlfriend." The relation's other end is Bob, and dropping it loses a participant. The appositive must emit a claim whose participants are both Ava and Bob.

---

## Decomposing prose into predications

Example: **"Bob said that the stove is hot."** → two wheels, not one:

```text
SAY                              BE
  AGENT: Bob                       THEME: stove
  assertion_status: asserted       ATTRIBUTE: hot
                                   assertion_status: reported
              SAY ──NESTED_IN──> BE
```

The inner claim keeps its **own** hub, spokes, tense, polarity, stance, and source span. `NESTED_IN` prevents Bob's *reported* content from being promoted to an unqualified fact. Recursion is unbounded: `Bob said John told him Mary said the stove is hot` nests 4 deep.

The hub-selection rule (the `be` overload): bare copular → `BE`; existential *there be* → `EXIST`; progressive/passive *be* → the **lexical** verb is the hub (with aspect/voice set); pseudo-copula (*looks, seems, became*) → its own verb; omitted copula → recover `BE` only when the construction licenses it.

### The fused phrase and the nesting boundary

A relative clause ("Bob, who gave Ava a book, left") is a nesting case — the inner wheel attaches to Bob as a description, not as an independent event. It is **not** a fifth burst relation type; it is `NESTED_IN` with `method = relcl`, the join the grammar already has. The burst contract's job with a relative clause is to emit the burst claim *and* the nest edge, and to record the nest's method — not to invent a burst label for it. This is where the four-type contract meets the NESTED_IN grammar: the composition builder routes "who gave Ava a book" as a nesting edge rather than a flat predication.

---

## The composing grammar: from wheels to thoughts

One wheel is one predication. Human language is a *connected system* of wheels. **Three joins, and only three**:

| Join | What it does | Tables |
|---|---|---|
| **POINT** | A role-bearing participant attaches to one hub | `synapse_participant` → `noun_phrase`/`entity` |
| **CONTAIN** | A bounded collection with **one organizing reason** and source-relative order | `synapse_group` + `group_member` |
| **LINK** | Two independently meaningful predications/groups get a **typed relation** | `semantic_link` |

**LINK families** (from `roles_grammar.md`'s four families):
- **NESTING** — `NESTED_IN` (belief, report, denial, question, condition, quotation — the parent-child scope relation)
- **RELATE** — `PRECEDES`/`BEFORE`, `CAUSES`/`ENABLES`, `SUPPORTS`/`CONTRASTS_WITH`, `SAME_AS`, `PART_OF`, …
- **LIFECYCLE** — `RETRACTS`/`SUPERSEDES`/`REVISES` (correction is a **link**, never an overwrite of card 1)
- **CONTAIN** — groups (also reachable as a group family)

#### C13 — there is no fourth operator

**Every attachment this system is allowed to store is one of POINT, CONTAIN, or LINK.** This is a closed claim, not a description, and it is falsifiable in the useful way:

- If a structure seems to need a fourth operator, **the design is wrong** — say so rather than adding one.
- If it only needs another *link type* inside LINK (`INTERRUPTS`, `SUPERSEDES`), **add the type, not a join.**

The distinction matters because joins are structural — they change the tables, the queries, and the grammar every reader must learn. Link types are vocabulary — they extend a closed list without adding a second way to attach. A build that adds a join to handle one construction has multiplied the cost of every future query by one.

**POINT saturates one wheel and also nests.** Filling AGENT is POINT. Filling CONTENT with another wheel is *also* POINT. That is the Russian doll: the inner card is a participant of the outer card. So nesting is not a fourth join — it is POINT with a predication in the slot.

**CONTAIN** is one organizing reason plus source-relative order. Members may be Synapses *or* Groups — that is recursion without a new table per depth. A recipe, a quote-block of peers, an alternative set, a packaging section.

**LINK** is the leftover relatedness where both ends stay independently meaningful and queryable: precedes, supports, interrupts, supersedes.

**C14** — *"Bob said that P"* is **POINT** (`CONTENT`), never a CONTAIN of two peers and never only a LINK. This is the most common composition error, because reported speech *looks* like two things side by side. It is not: the saying is one wheel and the said is its participant.

**C15** — do not open a group unless you can name boundary, one reason, order, and parent. The four-condition test is stated in full under "C15 — when to open a group" below; it is referenced here rather than repeated because the join grammar and the group grammar must not drift apart.

#### How real prose jobs land on the three joins

This is the table to reach for when you have a construction and need to know which join it is. It is not a complete theory of language — it is the practical map, and the honest boundary is stated at the end.

| What the text is doing | Join | Typical store |
|---|---|---|
| Verb and its who / what / where | **POINT** | roles on one Synapse |
| That-clause, quote as noun, "saw him leave" | **POINT** | `CONTENT` |
| Measure, name, "the steps are Q" | **POINT** | `VALUE` → group or literal |
| And-coordination of peers under one saying | **CONTAIN** | conjunction group filling `CONTENT` |
| Recipe, numbered steps | **CONTAIN + LINK** | procedure + `PRECEDES` |
| Narrative "then" | **CONTAIN or LINK** | sequence + `PRECEDES`, **not** a procedure |
| Calendar "after Tuesday" | **LINK** | `BEFORE` / `AFTER` |
| Because / causing | **LINK or POINT** | `CAUSES` only if the source frames it; else a CAUSE/PURPOSE spoke |
| If / unless | **CONTAIN** | condition bundle |
| But / however | **LINK** | `CONTRASTS_WITH` |
| Evidence for a claim | **CONTAIN or LINK** | argument group / `SUPPORTS` |
| "Wait, I meant Mark" | **LINK** | `RETRACTS` / `SUPERSEDES` — **the first card stays** |
| Dinner interrupts the recipe telling | **LINK** | `INTERRUPTS` |
| Heading, list, speaker turn | **CONTAIN** | packaging group |
| The same card in a list *and* a recipe | **CONTAIN twice** | dual membership (C19) |
| "He" = Bob | **not a join** | entity resolution, or `LEGAL_GAP` |
| Two names for one person | **LINK or alias table** | `SAME_AS` / alias map |
| Chapter 12 theft, chapter 19 payoff | **CONTAIN + LINK** | one plot group + `RESUMES` |

**Three rows in that table are the ones coders get wrong**, and they are worth naming:

- **"Bob said that P" is POINT, not CONTAIN.** Reported speech looks like two peers and is one wheel with a participant.
- **Narrative "then" is not a procedure.** A story's sequence is order without a bounded membership; a recipe's is order *with* one. Both use `PRECEDES`, but only the recipe opens a group — and opening one for a narrative invents a boundary the source never drew.
- **"Wait, I meant Mark" does not replace the first card.** Correction is a link; the wrong version stays in the ledger with its `assertion_status`. Overwriting destroys the record of the correction, which is the whole reason the ledger is append-only.

**What this table does not try to be:** a full RST or PDTB discourse tree stored as intermediate representation. Beside-links may be *exported* as those pictures — that is a projection — but SQL stays the official copy. Persisting a discourse tree as the IR is errata #14, and the reason is that a tree is a reading of the text, not the text's structure.

### The anchor key as a LINK

The `fused_phrase_id → anchor_entity` relationship is a LINK — specifically a RELATE edge (`PART_OF` or a dedicated "unpacked_from" relation). It relates a fused phrase (a structural node) to the entity it modifies. That keeps it inside the three-join grammar rather than inventing a fourth join type. The anchor key is not a role (it does not bind a participant inside one predication) — it relates two complete nodes, which is what a LINK does.

### CE-IR and the burst contract are complementary layers, not competing

CE-IR hyphen-tags are *notation* — a compressed rendering of a sentence's structure. Burst claims are *ledger rows* — the decompressed atomic facts. They operate at different layers and compose: a hyphen-tagged fragment can still burst into claims, and its fused phrase is the anchor key for both. A hyphen tag is a *reading aid on the surface*; the anchor key is a *stored binding in the ledger*. Neither replaces the other, and a sentence carrying both should carry both — the CE-IR tag tells a reader how to group the fragments, the anchor key tells the spoke builder which entity the claims attach to. If a future stage must choose one representation as primary, the ledger row wins for storage and the CE-IR tag wins for human-readable rendering; they are the same facts in two notations.

### CE-IR has no stage of its own — where it actually lives

This needs saying plainly, because the document previously promised the opposite and left a coder stuck.

**CE-IR is not a stage, not a frozen artifact, and not a table.** It is a notation — a readable surface for structure the pipeline already captures. It is emitted and discarded within a run. Nobody speaks it, nothing stores it, and no exit code reports on it.

- **Forward lane: emitted by stage 04 (burst).** When the burst step decides which candidates burst and into which claims, the hyphen-tagged form is how it writes the structure it just decided — `bank-money`, `loc-inside house`, `past passive make-alive`. It rides along in the claim text stage 04 already produces. It does not get its own artifact, because the ledger rows *are* the facts and a tag is a rendering of them.
- **Reverse lane: consumed by stage 10 (rehydrate) as reading aid only.** The rehydrator receives the ledger's fact records. A CE-IR rendering of a claim, if shown to the model at all, is a hint about grouping — never an input the model must reproduce. The model's obligation is to express every claim in the target language's grammar, and "target-language CE-IR notation" is already settled in the open-list decisions: **English tags, target prose, always.**

**Why no separate stage.** A standalone CE-IR script would create a second name for facts the ledger already stores — the "two homes for one fact" defect this document rejects wherever it appears. The ledger row wins for storage; the CE-IR tag wins for human-readable rendering; they are the same facts in two notations. Building a stage to convert between them would be building a converter between a fact and its own paraphrase.

**What a coder should therefore build:** nothing named `clean_language.py`, and no stage 03.5-CE-IR. The hyphen-tagged form is a *formatting choice inside stages 04 and 10*, and the contract for it is the prompt text — the `SEGMENT_CONTRACT` and `REALIZE_CONTRACT` in the old code are the reference for the wording, not a script to copy. If a future need appears for a frozen CE-IR artifact — say, for human review of a document's structure — that is an **`inspect` output** (stage 09, read-only), not a pipeline stage. The next build does not include it.

### CE-IR worked examples — what the notation looks like on hard cases

CE-IR is a prototype surface. These examples show it doing its job: making tense, aspect, voice, reference, and attachment *inspectable*. They are drawn from the design conversation in `clean_language.md`, with the marker set reconciled to our fifteen roles (see the mapping below).

**Why CE-IR exists at all.** A sentence hides its own grammar. "You have been saved" hides a present copula plus a perfect passive participle. "In Christ" hides whether "in" means place, instrument, or sphere. CE-IR makes each hidden decision a visible token, so a reader — or a downstream stage — can see what the source asserted rather than inferring it from English idiom.

**Verbs never conjugate. Tense and aspect are separate particles:**

```text
I walk.            →  I present walk.
he walk.           →  he present walk.        (no agreement ending)
we walk.           →  we present walk.
I walked.          →  I past walk.
I will walk.       →  I future walk.
I am walking.      →  I present ongoing walk.
I was walking.     →  I past ongoing walk.
I have walked.     →  I past whole-event walk.   (or: result-state)
```

The copula follows the same rule — `I present be tired`, `they past be tired`. No irregular forms survive.

**Two rules the v1.0 sketch got wrong and draft 0.1 fixed:**

| Rule | v1.0 sketch said | Draft 0.1 says (authoritative) |
|---|---|---|
| Missing tense marker | "present tense is assumed" | **"absence of a tense marker does not silently mean present"** — unspecified stays unspecified |
| `past` particle | implies completion | **"`past` does not itself mean completed"** — completion is aspect, not tense |

This matters: "he walked to school every day" is past *habitual*, not past *whole-event*. Collapsing tense and aspect loses that.

**Aspect markers:**

```text
past + ongoing      →  event viewed in progress
past + whole-event  →  event viewed as a whole
past + habitual     →  repeated or customary
present + result-state  →  a state resulting from a prior event
```

**Voice with explicit roles:**

```text
Active:   God past make-alive patient we companion Christ.
Passive:  we past passive make-alive companion Christ agent God.
No agent: we past passive make-alive companion Christ.
```

The third line is the important one: **the source did not express an agent, so neither does the CE-IR.** "The translator must not insert an agent merely because one seems likely." That is the same discipline as the burst contract's "don't burst" branch — decline to add what the source did not say.

**Sense tags disambiguate polysemy:**

```text
bank-financial-institution
bank-river-land-edge
bank-aircraft-roll-maneuver
```

Three vocabulary items, not one word with three meanings. Bare `bank` is not allowed as a resolved content word. **A caveat the draft itself states:** "A token's spelling is a mnemonic; its definition establishes its meaning. A compound is not automatically unambiguous simply because it is long." `bank-money-storage` could still be a vault, a business, or an account service — the definition must distinguish them.

**Attachment made explicit — the telescope case:**

```text
I past see person-1.
person-1 past hold telescope-1.        ← I saw the person, who held a telescope

I past see person-1 means telescope-1.  ← I used a telescope to see the person
```

English's "I saw the person with a telescope" cannot distinguish these. CE-IR can, because the relation is a token. **Sense tags alone would not resolve it** — the attachment has to be stated.

**Negation scope in brackets:**

```text
not { all person arrive }     ← not everyone arrived
all person { not arrive }     ← nobody arrived
```

Two different claims that English's "all didn't arrive" blurs. Our `scope_node` / `scope_operand` / `quantifier_binding` tables store this; CE-IR's brackets are its readable form.

**Uncertainty as an operator, not a hedge:**

```text
unresolved-sense { sense-A | sense-B }
unresolved-reference { entity-A | clause-B }
unresolved-relation { means | sphere }
```

This is CE-IR's surface form of our `LEGAL_GAP`. The draft's argument: "the uncertainty operator has one defined meaning, even though the source interpretation remains open." That is exactly our position — a gap is a first-class outcome, not a failure to decide.

**Metaphor: two linked layers, never silent substitution:**

```text
image:          you past walk within sin.
interpretation: you past conduct-life within sin.
```

"A literary translation may preserve the image. An explanatory translation may use the interpretation. **An interpretation is not silently substituted for the source wording.**" This is the burst contract's stance discipline applied to figurative language.

### CE-IR role markers → our fifteen roles

The design conversation's markers are **twelve** and mix roles with locations. Ours are **fifteen** and closed. The mapping — a coder needs this or they will think there are two role systems:

| CE-IR marker | Our role | Note |
|---|---|---|
| `agent` | `AGENT` | direct |
| `patient` | `PATIENT` | direct |
| `recipient` | `RECIPIENT` | direct |
| `destination` | `DESTINATION` | direct |
| `source` | `SOURCE` | direct |
| `means` | `INSTRUMENT` | "means" and "cause" are NOT interchangeable — the draft says so explicitly |
| `cause` | `CAUSE` | direct |
| `purpose` | `REASON` | PURPOSE is retired into REASON |
| `companion` | *(no role)* | accompaniment is a coordination or a separate claim, not a role — it needs its own predication or a CONTAIN group |
| `location-inside` | `LOCATION` + `path=in` | the marker fuses role and path; ours separates them |
| `location-on` | `LOCATION` + `path=on` | same |
| `time-at` | `TIME` + `temporal_relation=DURING` | same fusion |
| *(not in the marker set)* | `THEME` | the marker set has no THEME — its absence is a gap in the sketch, not in our roles |
| *(not in the marker set)* | `EXPERIENCER` | same |
| *(not in the marker set)* | `BENEFICIARY` | same |
| *(not in the marker set)* | `MANNER` | same |
| *(not in the marker set)* | `ATTRIBUTE` | same |

**Three consequences a coder should know:**

1. **`companion` has no home in our fifteen**, and that is deliberate — "I went with Bob" is either a coordination (`I and Bob went`) or a separate claim. Do not invent a sixteenth role for it.
2. **The location markers fuse role with path.** CE-IR writes `loc-inside house`; our schema stores `LOCATION` on the participant edge plus `path=in` on the `noun_phrase`. Two columns, one meaning — do not add a third.
3. **THEME, EXPERIENCER, BENEFICIARY, MANNER, and ATTRIBUTE are missing from the marker set.** The sketch was written before the fifteen were closed. Our roles are the superset; the markers are a partial surface notation.

### What the Ephesians experiments establish — and do not

The document's own results table, carried here because it is the most honest statement of the method's status in any of our documents:

| Question | Result |
|---|---|
| Can we write readable, invariant intermediate forms? | **Yes** |
| Can Clean Koine and Clean English share one structure? | **Yes, by design** |
| Can tense, voice, reference, and attachment be made inspectable? | **Yes, in these worked examples** |
| Can uncertainty survive the intermediate stages? | **Yes, when explicitly represented** |
| Have we shown better accuracy than direct translation? | **No** |
| Have we established lossless translation? | **No** |
| Have we tested independent translators or repeated model runs? | **No** |

**"The demonstrated benefit is auditability: you can inspect where an interpretation entered the translation. Accuracy improvement remains a hypothesis to test."**

That sentence is the most important one in the document. It is also the same position `PIPELINE.md` takes: the round-trip score proves *preservation*, not *improvement*. CE-IR's demonstrated value is that you can see the decisions — not that it translates better.

### What the Ephesians run revealed about the honest-test problem

The document's own interrogation of its results is worth carrying, because it is a trap a coder will fall into:

**The trap.** When asked "are you using memorized knowledge of the target English verse, or honestly translating from Koine?", the document admits the risk plainly: a model asked to produce "natural English Ephesians 2:8" may reproduce a memorized published translation rather than derive it from the intermediate form. If the final generator can see the source, it repairs missing information from the source and conceals defects in the representation.

**The method's own answer:** *"For B and C, the final English generator should receive only the pivot—not the Greek. Otherwise, it could repair missing information from the source and conceal defects in the intermediate representation."*

**That is our L9, arrived at independently.** The rehydrator reads the ledger only. The design conversation reached the same conclusion from the translation side, and states the reason more sharply: **the source lets the model hide its defects.**

**And the honest caveat the document attaches:** the Ephesians run was "a worked translation performed here, not four independently executed model runs." It demonstrates the notation; it does not measure accuracy. Any claim that CE-IR improves translation quality is still a hypothesis.

### Two contradictions between `clean_language.md` and this document — resolved here

**Contradiction 1: the marker count.** The document's CE-IR markers are twelve; our stored roles are fifteen. **Resolution:** CE-IR's markers are a *surface notation* for the forward lane's readable form; the fifteen are the *stored* vocabulary. The mapping table above bridges them. A coder implementing CE-IR should emit the marker, then map to the role — never store the marker as a role.

**Contradiction 2: "Clean English" as a full language vs. CE-IR as a notation.** The document's v1.0 spec presents "Clean English" as a constructed language with its own grammar (rigid SVO, invariant roots). Our CE-IR is *not* a language — it is a transient representation between prose and the ledger. **Resolution:** we do not build a language. CE-IR is a notation, used and discarded within one pipeline run. Nobody speaks it. That is why our doc calls it CE-IR (intermediate representation) rather than "Clean English" — the naming avoids claiming a language where we only need a notation.

**And the document's strongest warning, which we should heed:** *"Your proposed language can support that experiment, but it needs defined relations, reference tracking, and explicit uncertainty—not just simplified English plus improvised hyphens."* Our fifteen roles are the defined relations; our reference tables are the reference tracking; our `LEGAL_GAP` is the explicit uncertainty. The document warns against exactly the failure mode of shipping hyphen tags and calling it done — and we have the three things it says are required.

### Sets and nesting — worked examples

**A set (CONTAIN), not a fake coordination of events:**
```text
"John and Mary left."
   E1 John   E2 Mary   S1 set (exhaustive: yes)
   P1 leave.1
   J1 member S1 E1
   J2 member S1 E2
   J3 fill P1 AGENT S1        ← ONE leaving, two people
```
Separate hubs would falsely claim *two* leavings.

**An ordered group vs an unordered group:**
```text
"She sat down and then ate."     → G1 relation=then,  ordinal 1,2  (order matters)
"She was tired and hungry."      → G2 relation=and,   ordinal none (swappable)
```
Order lives on **membership**, not on a role. Negation on the *group* negates the combination; negation on a *member* negates only that member.

**Nesting (the Russian dolls):**
```text
SAY_BOB ──NESTED_IN──> TELL_JOHN ──NESTED_IN──> SAY_MARY ──NESTED_IN──> BE_HOT
```
Every inner wheel stays independently queryable with its own stance/source/confidence. **No inner claim is silently promoted to a fact** — the no-silent-promotion rule is enforced by `assertion_status` (reported/denied/questioned/…) on the child, not by a CONTENT role.

### The key boundary

**Roles bind participants inside one predication. Joins relate complete predications.** A complete child Synapse is **never** a role filler (`RoleBinding.target_kind MUST NOT be Synapse/SynapseGroup`). This is the constitutional amendment (`roles_grammar.md`) that supersedes any doctrine treating embedded content as a CONTENT role.

---

## The feedback loop: rehydrate and compare for meaning loss

The compile is only as good as its check. Two instruments, both needed:

| Instrument | Question | Command |
|---|---|---|
| the round-trip evaluator | **Preservation** — did what we stored come back? | The round-trip step's evaluator; run it against a fixture. |
| `semantic_adequacy` | **Discrimination** — do sentences that MEAN differently get DIFFERENT ledger shapes? | `py -3.12 code\semantic_adequacy.py --llm` |

Why both: **a ledger that stores nothing round-trips perfectly** (preservation is blind to omissions), and **a ledger that conflates two meanings round-trips perfectly too** (both instruments miss it unless the *discrimination* metric asks the right question). `semantic_adequacy` reads the ledger only, uses **minimal pairs** from `test_files/semantic_pairs.txt`, prints **per-dimension occupancy**, and flags a green pair on an empty column as **CONFOUNDED** — because a pair can be "distinguished" for a reason unrelated to its dimension. `--plant` damages a copy to prove the instrument can fail.

**Current: 14/14 distinguished, 0 collisions.**

**The loop, cheap (~10s/cycle):** add pair → watch red → implement → watch green → confirm occupancy > 0 → extend `signature()` in the same edit → record.

### Testing that rehydration does not parrot the source

The rehydration boundary needs a test that proves it is real. **Give the rehydrator a ledger whose claims were deliberately perturbed** — change a role binding or drop a participant — and confirm the rehydrated text changes accordingly. If the output stays faithful to the original despite a broken ledger, the rehydrator is reading the source. That is the same logic as `semantic_adequacy --plant`, which damages a copy to prove the instrument can fail.

### Testing the anchor key survives bursting

The anchor-key design needs its own test: **take a source sentence with a multi-modifier fused phrase, burst it, and confirm every burst claim carries its `fused_phrase_id`, `anchor_entity`, `relation_type`, and `modifier_ordinals`.** Then perturb the alias map (change which entity "the book" anchors to) and confirm the rehydrated text changes accordingly — proving the rehydration is reading the anchor key, not the source's adjacency. This mirrors the `--plant` discipline: damage the key, prove the rehydrator notices.

**The test must use a synthetic fixture whose actors appear nowhere in the code.** Per the handoff's §11 rule: "a fix that makes it pass cannot have been fitted to it." A fixture about a town council, a plant, a water tower and a school — actors that appear in no code path — proves generality. A fixture about "the astronomy book" would prove nothing but that the test author liked the example. The same rule applies to the burst contract's prompt text: no named example may appear in a prompt or docstring (the handoff's §6.0 fixture-leakage defect). The contract describes the *shape* — five fields, two subtypes, four relation types — never a named phrase.

---

## Where we are and what's open

**Solid** (verified): 3NF graph integrity 1.0 on all fixtures · provenance 426/426 · 15-role closed grammar · the fast gate · the occupancy audit · `semantic_adequacy` 14/14 · P3 structural gaps complete (temporal, attachment, causal, comparative+base, location.path) · valency + transitivity landed.

**Prototype, not yet production:**

- **CE-IR inside stages 04 and 10.** *Resolved: it is not a stage.* The notation's contract exists as prompt text in `clean_language.py` (`SEGMENT_CONTRACT`, `REALIZE_CONTRACT`) and as an experiment in `clean_chain.py`. It is **not** to be rebuilt as a standalone script with its own frozen artifact — that would give one fact two homes. Stage 04 emits the hyphen-tagged form as part of the claim text it already produces; stage 10 receives it as a reading aid, never as an input to reproduce. See "CE-IR has no stage of its own" for the reasoning. **Worked examples of the notation on hard cases are in "CE-IR worked examples" earlier in this document** — drawn from `clean_language.md`, with the twelve markers mapped onto our fifteen roles.
- **The CE-IR markers in the reverse lane.** Same placement as the forward lane: consumed by stage 10 as a reading aid, not stored and not reproduced. "Target-language CE-IR notation" is already decided — **English tags, target prose, always.**
- **The tag-to-ID mapping table.** **BUILT 2026-10-29** — `role_marker_type(marker, role_code, location_path, temporal_relation, resolution)`, seeded with the twelve markers, DDL in SCHEMA.md, seeds in `ums/init_db.py`. `location_*` fuse role+path in two cells (one fact, one row); `companion` carries `role_code = NULL, resolution = 'separate_claim'` because it has no role. The five roles with no marker (THEME, EXPERIENCER, BENEFICIARY, MANNER, ATTRIBUTE) are the point of the table: the marker set is a partial notation, and the gap is now queryable rather than implicit.
- **The burst contract.** The five-field structure (`claim_text`, `fused_phrase`, `anchor_entity`, `relation_type`, `modifier_ordinals`) **is built** in the ums rebuild (stage 04 output + `fused_phrase`/`fused_phrase_modifier` tables + `predication.fused_phrase_id`). The relation-type vocabulary **is now seeded in the schema** as a closed list of four types (`burst_relation_type`), and stage 04 **reads the table** at run time instead of carrying its own tuple — so prompt and validator cannot disagree. `NESTED_IN` and `none` are sentinels appended by code, not rows: one is a join, the other is the absence of fusion. Relative clauses are emitted as `NESTED_IN` with the clause kind in `method` (built).

**Open** — each with the decision made here, so a coder is not left guessing. These are *decisions*, not questions awaiting an answer:

| Item | Decision | Why |
|---|---|---|
| **Layer 5 argument structure** — 7 of 9 missing (unergative/unaccusative, causativity, reflexivity, reciprocity, control, secondary predication) | **Deferred to v2, triggered by a measured round-trip failure.** Valency and transitivity already landed; reflexivity landed in round 6. The remaining refinements distinguish *kinds* of the same verb's participant list, and nothing measured yet shows meaning loss from their absence. | Building them speculatively adds columns with no test that would fail without them. When a fixture loses "the door opened" vs "he opened the door," that's the trigger. |
| **Axis 4 extras** — evidentiality, commitment, reality status, conditionality | **Evidentiality: add a column on `synapse` beside `stance`. Conditionality: already covered — document it.** Commitment and reality status: **deferred.** | Conditionality already has two homes in use: `condition_bundle` groups and the child's `assertion_status = conditional`. Evidentiality ("reportedly" vs "certainly") changes what the source asserted and rehydration must reproduce it. Commitment and reality status overlap stance and modality — adding them now creates two homes for one fact, the defect errata #3 exists to prevent. |
| **Layer 6 reference** — specificity, deixis, distribution, quantifier scope | **Quantifier scope only, and it already has tables:** `quantifier_kind`, `exhaustivity`, `scope_node`, `scope_operand`, `quantifier_binding`. Specificity and deixis: **defer to stage 03.5 coreference.** Add nothing. | The tables exist. Adding columns for problems coreference already solves creates a second resolution mechanism. |
| **The prose column is weak** (de 0.13, zh 0.24) | **Test before concluding.** Read the meaning sub-scores in `11_round_trip.json`. If meaning is high and surface is low, the instrument is scoring compression-shape agreement. | The compression-ratio suspicion: a correctly decompressed sentence rehydrates to more words than a compressed source, so surface similarity penalizes correctness. The score may be measuring the wrong thing. |
| **"Same meaning in different words"** — exact round-trip works; reworded-equivalent not demonstrated | **Not a defect — the next milestone.** Exact round-trip is one claim; reworded-equivalence (two surfaces compile to the same ledger) is a stronger, different claim. `semantic_adequacy`'s 14/14 on minimal pairs is the evidence it's close. | Calling it "broken" misdescribes it. It is the milestone after v1, and it is what minimal pairs measure. |
| **Hedging on provisional canonical IDs** | **Hedge in the ledger's status field, never in the prose.** Rehydrated prose prints the source's surface word; the row carries `namespace = provisional`. | "Possibly bank" is prose no source wrote. Hedging in prose manufactures uncertainty the source did not express; hedging in the status field records it honestly without corrupting the text. |
| **Target-language CE-IR notation** | **English tags, target prose — always.** | A per-language hyphen tag set is a third vocabulary per language. One English tag vocabulary across every pivot costs nothing in meaning. |
| **The burst decision's placement** | **Stage 04, on structural grounds** — it builds the clause tree, and the composition step must not duplicate nesting. Stage 05 consumes the burst claims and writes the anchor key as a LINK. | Structure answers this, not preference. |
| **The relation-type vocabulary** | **Four burst relation types, not five.** Identifying apposition · transfer event · attribute predication · topic relation. **"Relative-clause attachment" is not a fifth type — it is `NESTED_IN` with `method = relcl`.** | `sgf-roles-and-joins.md` §9 settles it: a relative clause is a nest, and the nest already exists. Giving it a burst-specific label would create a second name for a stored join. |
| **The four-test discriminator** | **Rejected as L8 bait.** The tests describe what the LLM should consider; they are not an algorithm Python should run. A future reader re-proposing them as an `if/elif` chain should be told no. | Evaluating "is it appositive? is it a relative clause?" in Python is a closed grammar decision table — exactly what L8 bans. |

---

## The laws — carried here so you do not need the source docs

These are the binding rules from `composition-of-predications.md` §7. They are restated so this document stands alone. A coder who violates one of these produces a ledger that round-trips but lies.

### The non-entailment laws (what a claim does NOT license)

```text
REPORTS(A, P)     ⊭  P          "Carter testified that she saw Cole leave" ≠ Cole left
BELIEVES(A, P)    ⊭  P          a belief is not a fact
MAY(P)            ⊭  P          possibility is not actuality
DENIES(A, P)      ⊭  NOT(P)     denial is not the opposite assertion
IF(P, Q)          ⊭  P, ⊭  Q    a conditional asserts neither branch
SUPPORTS(E, P)    ⊭  P          evidence is not proof
NEXT(P, Q)        ⊭  CAUSES(P, Q)  order is not causation
```

**Why these matter to a coder:** every one of them is a place where a naive implementation silently promotes something the source did not assert. The mechanism that prevents it is the child's own `assertion_status` (`reported`, `denied`, `questioned`, `conditional`, `hypothetical`) plus the `NESTED_IN` join. If you write "Bob said P" as one card with P on it, you have asserted P. That is the single most common defect in claim-extraction systems and the laws exist to stop it.

### The sixteen structural laws

```text
1   Every Synapse has a source span.
2   Every role has one controlled code and one target.
3   A card existing is not acceptance. Performatives are tagged acts.
4   NESTED_IN is the official nest. A role never holds a proposition;
    the child carries its own scope.
5   A group has one primary reason.
6   Membership is a DAG. Ordinals are group-relative.
7   Text order, story order, procedure order, and calendar order are different.
8   Cause is never written from "after" or "then" alone.
9   Leftovers stay stored (candidates, LEGAL_GAP, unfinished, unbounded).
10  Packaging and thought both survive; they may cross.
11  Every non-synthetic object has provenance.
12  A lossy view declares what it dropped.
13  Rehydration recovers claims, boxes, order, who put each claim forward,
    and what was left open.
14  An anti-oracle is a fixture. If the key marks LEGAL_GAP, a compile that
    binds is wrong. Presence tests are not enough.
15  A clause sitting in a noun slot is a Synapse (or quotation + Synapse),
    not a minted entity. Mint the string only as a nickname AFTER the inner
    card exists.
16  A modifier attaches to the smallest synapse, participant, group, or link
    whose interpretation it changes. Do not lift not / soooo / might onto
    the matrix card.
```

**Law 14 is the one that catches the worst bug class.** "An anti-oracle is a fixture" means: when a test case says "the right answer here is *I don't know*," a pipeline that produces an answer has failed — not succeeded. Presence tests ("did we emit a row?") are not enough; the test must check that a gap *stayed* a gap. That is why `LEGAL_GAP` and `AMBIGUOUS` are first-class outcomes, not errors.

**Law 16 is the one that catches the second-worst.** "Very interesting" in "a very interesting book" modifies the *book's* attribute, not the sentence's assertion. Lifting it onto the matrix card makes it sound like the whole sentence is an evaluation. The modifier stays on the smallest object it changes.

### The closed vocabularies — complete lists

**Group kinds** (`synapse_group.group_kind`):

```text
Packaging     document  section  paragraph  list  legal_section
              legal_clause  dialogue_turn
Discourse     quotation_block  sequence  procedure  timeline
              condition_bundle  alternative_set  contrast_set
              argument  evidence_bundle
World-ish     causal_chain          # only when framed or derived
Work-scale    series                # members are works or volumes
```

`sequence` = observed or narrative order. `procedure` = intended steps. **Do not call a cooking story a recipe** — a narrative of cooking is `sequence`, a recipe is `procedure`. This distinction is Law 7 in practice.

**Link types by family** (`semantic_link.link_type`):

```text
discourse    PRECEDES FOLLOWS SUPPORTS CHALLENGES CONTRADICTS ELABORATES
             EXEMPLIFIES SUMMARIZES RESTATES DEFINES CONTRASTS_WITH
             INTERRUPTS RESUMES TOPIC_SHIFTS_TO TOPIC_RETURNS_TO
composition  HAS_CONDITION HAS_CONSEQUENCE HAS_EXCEPTION HAS_ALTERNATIVE
             HAS_SCOPE  HAS_CONTENT(1)
causal       CAUSES CONTRIBUTES_TO ENABLES PREVENTS DEPENDS_ON
identity     SAME_AS POSSIBLY_SAME_AS DIFFERENT_FROM ALIAS_OF
part-whole   PART_OF HAS_PART MEMBER_OF INSTANCE_OF
revision     REVISES RETRACTS SUPERSEDES
temporal     BEFORE AFTER OVERLAPS DURING
spatial      ORIGIN DESTINATION INSIDE NEAR        # place, not nesting
```

(1) `HAS_CONTENT` is a query convenience ONLY — a view over `NESTED_IN`. The official nest is the join, never a role.

**Three distinctions the vocabularies enforce:**

- **Roles ≠ links.** A role fills a card's slot. A link relates two complete cards.
- **Group membership ≠ world `MEMBER_OF`.** Sitting in a paragraph group is packaging; being a member of an organization is a world fact.
- **`PRECEDES` ≠ `BEFORE` ≠ `CAUSES`.** `PRECEDES` is discourse order between claims; `BEFORE` is calendar order between times; `CAUSES` requires the source to frame causation. Law 8: order is not cause.

### The fifteen roles — definitions, not just names

The names alone are not enough to code against. These are the membership tests:

**AGENT** — performs or controls the event. *Ava gave Ben a book* → Ava. **Not every subject:** not the stove in *The stove is hot*, not the window in *The window broke*. Useful heuristic: the **volition test** — could the entity have chosen not to act? If not, it is not AGENT. (Thematic boundaries are "not always clear"; the test is a heuristic, not a theorem.)

**PATIENT** — undergoes change, damage, creation, destruction. *The wind broke the window* → the window. *They demolished the annex* → the annex.

**THEME** — located, moved, possessed, or described without change-of-state. *The stove is hot* → the stove. *Ava gave Ben a book* → the book. *The keys are on the hook* → the keys. **THEME vs PATIENT:** altered in makeup or existence → PATIENT; only located/possessed/attributed → THEME. When unsure, prefer THEME — do not invent damage the source did not state.

**RECIPIENT** — receives the theme, or is the licensed "to/for" endpoint of a transfer. *Ava gave Ben a book* → Ben. *She baked him a cake* → him (when handed over).

**BENEFICIARY** — the one the act happens **for**, distinct from the one it happens **to**. *She baked him a cake* → him is RECIPIENT when handed over, BENEFICIARY when made on his account and never delivered. "To whom" and "for whom" are different claims; folding loses which one the source licensed.

**EXPERIENCER** — sentient participant of perception, emotion, belief as an inner state. *Carter saw Cole leave* → Carter. *Maria is afraid* → Maria. Note the asymmetry: in *Carter saw Cole leave*, Cole-leaving is **not** this card's participant — it is a second card joined by `NESTED_IN`.

**TIME** — when: a date, clock time, a span, *tomorrow*, *for hours*.

**LOCATION** — where: place, region, container. *in New York*, *on the table*. Direction may also ride on the place as a path attribute; both are legal, **pick one home per spoke**:

```text
LEAVE   AGENT=Cole  SOURCE=Paris               ← endpoint as a participant
ARRIVE  AGENT=Cole  DESTINATION=Lyon
LEAVE   AGENT=Cole  LOCATION=Paris  path=from  ← direction as a property
ARRIVE  AGENT=Cole  LOCATION=Lyon   path=to
```

**SOURCE** — origin in a path relation: where something comes from. *The letters came from Paris* → Paris.
**DESTINATION** — endpoint in a path relation: where something goes. *The letters went to Lyon* → Lyon.

**MANNER** — how. *slowly*. *soooo* attaches to the claim it modifies — the inner SUPERIOR, not the outer STOP (Law 16).

**INSTRUMENT** — with what. *cut it with a knife* → the knife.

**CAUSE** — the trigger, the inanimate or non-volitional producer. *The wind broke the window* → the wind. Distinct from AGENT: the wind had no choice.
**REASON** — the intended aim or stated rationale. *She left because she was tired* → her tiredness. Purpose and reason are one socket; PURPOSE is retired into it.
**ATTRIBUTE** — what is measured, identified, or predicated of the theme. *The stove is hot* → hot. *The book is red* → red. VALUE is retired into it.

### The four retired roles — fold on write, never store

```text
STIMULUS → CAUSE        what provokes a state is a cause of it
PURPOSE  → REASON       intended aim and stated rationale are one socket
VALUE    → ATTRIBUTE    a measured value is an attribute of the predication
CONTENT  → NESTED_IN    the only one that leaves the role layer entirely
```

The retired-role fold table in the schema and the synapse step implements this. A coder encountering `HAS_STIMULUS` in older text maps it forward; the retired code never reaches `synapse_participant.role_code`.

### The nest mechanics — what a coder must implement

Nesting is the typed join `NESTED_IN` in `semantic_link`, parent → child. The inner object may be one Synapse **or** a whole Group. Two things travel with every nest edge:

- **the kind**, in the link's `method` field (`ccomp` / `xcomp` / `relcl` / `acl` / the reporting frame), so the rehydrator chooses the right connective back out. Without it every nested clause gets a "that" prefix and breaks "gave… that who was curator" (a measured golden bug).
- **the scope**, which is the child's own `assertion_status`. This is what stops an embedded claim being read as an unqualified fact.

```text
Bob said that the stove is hot.
  semantic_link   SAY ──NESTED_IN(method=ccomp)──▶ BE(stove, ATTRIBUTE=hot)
  SAY  AGENT=Bob                        asserted
  BE   THEME=stove ATTRIBUTE=hot        reported   ← the scope lives on the child
```

Same boxes if the wording is *The stove is hot, Bob said.* The join does not care which end the words put first.

**Recursion is unbounded and needs no table per depth:**

```text
A group member may be a Group.
A NESTED_IN target may be a Synapse or a Group.
```

That is every Russian doll — recipe-inside-a-saying, mini-plot-inside-a-chapter, volume-inside-a-series. Storage uses `parent_predication_id` (denormalized mirror for queries) and `synapse_group.parent_group_id`; the truth is always the join.

**Three layers, three different "inside"s — do not conflate:**

| Layer | Question | Inside means |
|---|---|---|
| A packaging | where on the page or in the turn? | heading, paragraph, list, speaker turn |
| B discourse | how do the claims hook? | quote, recipe, contrast, argument |
| C world | what of referents and events? | `he` = Bob; place as LOCATION with path |

Layer-B "inside" is a claim inside a claim — the `NESTED_IN` join. Layer-C "inside" is place — the LOCATION role with direction on a path attribute. **Not the same mechanism, not the same column.** Conflating them is how a location gets stored as a nested claim.

### C15 — when to open a group

Name all four or do not open it:

```text
boundary   what is in
type       the one reason
order      source-relative ordinals
target     what larger object this sits in, if any
```

**Minimum-sufficient-semantics:** compile only structure the source licenses. Do not invent a group, a CAUSES link, an entity, or a movie title to make the graph look finished. A lone predication stays ungrouped — C15 cannot name four fields for an island.

Three constraints on storage:
- **C18** — printed "2 / 7 / 11" never leak into stored ordinals. Ordinals are source-relative, not the source's own numbering.
- **C19** — membership is a DAG: one card may sit in a paragraph *and* a procedure. Dual membership is legal and correct.
- **C20** — containment and ordering are independent; links may cross groups.

#### Two shapes of membership — point through, or contain

C15 says a group has a boundary and members. It does not say **what kind of relation membership is**, and there are two legal shapes that return different answers to the same query. A coder must pick one deliberately, because both store cleanly and neither errors.

Take one relation: an insurer's assessment bears on a settlement. Three groups exist — the assessment, the claim file, the settlement. Two encodings:

```text
POINT THROUGH                              CONTAIN
  assessment ──▶ claim file ──▶ settlement    claim file
  the group is a step between two things        member: the assessment
                                                member: the settlement
```

**Point through**: the group exists only in the path. It has no members of its own and cannot have any, because its job is to be a step. **Contain**: the group is a first-class object with contents, and those two things are things it holds.

Now run the same traversal against both:

| Query | Point through | Contain |
|---|---|---|
| *What does the assessment bear on?* | 1 row: the settlement | 5 rows: everything in the file |

Neither answer is wrong — they answer different questions. The failure is that **the document may not say which shape it means**, and a pipeline that picks one silently has made a claim about the document that the document never made. That is the C15 discipline applied one level down: if you cannot say which shape, you cannot open the group.

**What this design does:** `synapse_group` + `group_member` is the **contain** shape — a group is a row, and membership is rows pointing into it. Point-through relations are **typed links** between complete predications, never group rows. So the two are different tables, not two settings of one table, and a coder cannot accidentally mix them. When a source genuinely reads as point-through ("the file stood between the assessment and the settlement"), that is a link chain, not a group.

### Path status — four values, never crushed together

```text
complete     closed in the source
unfinished   opened, not closed, could close
repaired     closed by a later correction
unbounded    designed not to close
```

A narrator leaving mid-recipe is **unfinished**. A serial's ongoing plot is **unbounded**. An episode that ends the series is **premise-preserving**. Plus `open_membership` — new volumes or pages may arrive — which is not the same as an unbounded plot. Crushing these four into "done / not done" loses what the source said about its own closure.

### The Canon-1 operator bundle

The predication language in `docs/history/canon-pivot.md` uses a `HAS_` prefix and a **two-join** model (fill / member). Our three joins supersede it. But its **operator bundle** is richer than what we currently store, and it is the checklist for what a synapse row should eventually carry:

```text
predicate    the verb (lemma or canonical id)
aspect       simple | progressive | perfect
tense        past | present | future
mood         indicative | imperative | conditional | subjunctive
modality     ability | possibility | necessity | obligation | permission
polarity     positive | negative
voice        active | passive
person       1 | 2 | 3
number       singular | plural
```

**What we store today:** all of the above on the `synapse` row, plus finiteness, valency, transitivity, reflexivity, stance, and the source's own surfaces (`modal_surface`, `marker_text`, `cc_marker`, `negation_surface`). The surfaces are what make rehydration lossless — the ledger records that the source said "might," not just `modality = possibility`.

**What we do not store from the bundle:** nothing critical. The Canon-1 bundle is fully covered. Its `HAS_` prefix convention and its fill/member pair are superseded — our roles are stored **bare** (`AGENT`, not `HAS_AGENT`), and its "member" join is our `CONTAIN`.

### The LLM laws (from `HANDOFF_LLM_TAKEOVER.md`)

These govern when an LLM may be called and what it may decide. They are the reason several decisions above look the way they do.

```text
L2b  A stage does one transformation. Do not merge stages.
L3   Python counts; the LLM reads. Python + spaCy/Stanza do segmentation, POS,
     lemma, morphology, dependency arcs, offsets, dates, exact alias hits,
     validation, and SQL — these are mechanical. Any question whose answer
     requires knowing the language (role assignment, sense choice, attachment,
     causal-vs-sequential, stative-vs-dynamic, prose realisation) belongs to
     the LLM. Python reports structure as EVIDENCE; it never concludes a
     meaning from structure. "Deterministic first" means deterministic FIRST,
     not deterministic FINAL — and no question that needs grammar knowledge
     is a Python question, however simple it looks.
L4   The LLM decides every language question, among the closed vocabularies.
     It chooses among the fifteen roles and may never invent one: a role
     outside the canon is a validation failure, not an outcome. Ambiguous
     attachment, sense disambiguation, causal-vs-sequential classification,
     role assignment, verb-dimension reading, and prose realisation are all
     its work.
L5   Batch the calls. One call per stage per document, not one per sentence.
L6   LEGAL_GAP when the LLM is off or uncertain. Never invent structure to
     fill a gap. A gap is a first-class outcome.
L8   Never a word list. Which word functions as cause vs concession vs
     condition is language knowledge with infinite paraphrases. Also: do not
     depend on character position; do not store text snippets to stitch back
     together. Use language-neutral sequence ordinals.
L9   The ledger is the source of truth. Rehydration reads the ledger only,
     never the source text.
```

**L8 is the law that shapes the most code.** Every place the pipeline wants a lookup table of English words — condition markers, reporting verbs, negation forms — is a place L8 forbids one. The replacement is always the same: spaCy/Stanza emit the *structural* evidence (the `mark` token, the dep label), and a batched LLM call classifies its *function* into our closed vocabulary. When the LLM is off, the answer is `LEGAL_GAP`, not a default guess.

**L9 is the law that makes the round trip honest.** If the rehydrator could see the source, every round-trip score would be meaningless — the model would be reading the answer. The rehydrator reads the ledger only. That is also why "hypothesize what the text read" is the instruction rather than "reproduce this text": if you tell a model to reproduce, it hunts for the text; if you tell it to hypothesize, its only input is the structure.

### The five legal gaps we accept as gaps

Measured, not assumed. These are places where the pipeline declines to guess:

| Gap | Why it stays a gap |
|---|---|
| `quantifier_kind` on determiners | neither `en_core_web_sm` nor `en_core_web_lg` emits UD `PronType` on determiners. The column exists so the LLM leg has somewhere to commit; today it is a measured 0/N |
| non-English public grounding | Synapedia is 100% English (one `language` value across 7,663,951 rows). Non-English leans on dynamically grown private dictionaries, currently grown empty |
| entity alias merging | stage 03 groups by exact surface only, so each variant surface is its own entity; `canonical_label` is `sorted(surfaces)[0]`, an accident of spelling |
| pronoun consumption | pronouns are resolved but never consumed by the spoke builder |
| character-position stitching | forbidden by L8; replaced by language-neutral ordinals (`predicate_token_index`, `paragraph_index`, `sentence_in_para`) |

**Why these are listed and not hidden:** a gap that is named can be closed when it matters. A gap that is papered over with a default value looks like data and silently corrupts every query downstream. The doc's own round-4 measurement found two claims tied on `span.start_char` 112 sorting 23 then 39 by token index — which is the order the source printed. Character position would have ordered them wrongly; the ordinal got it right. That is what "L8 is load-bearing" means concretely.

### The three invariants — what must hold before any projection can be trusted

The T-tests above are about the ledger. These are broader: they hold for **every compiled card, group, link, and every view derived from them**, and a graph or search projection that violates one is not faithful regardless of how good it looks.

**AT-1 style — the Source-grounding invariant.** Every compiled card, group, and link must have **either** a re-sliceable source span **or** an explicit status saying it did not come from the source — `derived`, `imported`, `synthetic`, or `unresolved`. A system may create derived content; **it must say that it did.** A row that cannot point at the text and does not declare itself derived is the defect this invariant forbids.

Note this is broader than canonical-ID grounding. It is about the **source** tether, not the **dictionary** tether: an entry can be perfectly grounded to Synapedia and still be in violation if nothing says where on the page the claim came from.

**AT-2 style — the Scope-preservation invariant.** A projection must preserve, or keep a stable link back to, the context that qualifies a proposition: `reported`, `observed`, `believed`, `denied`, `possible`, `conditional`, `quoted`, `planned`, `inferred`, `disputed`. **A view that removes those distinctions without declaring the loss is not a faithful view.** This is the invariant behind `assertion_status` and the nest mechanics — and it is the one a projection into a property graph breaks most easily, because a node has no place to put "somebody said this."

**AT-3 style — the Visible-uncertainty invariant.** When the compiler cannot safely resolve identity, scope, relation type, grounding, or interpretation, **the uncertainty stays visible**: candidate alternatives, ghost objects, gap reports, unresolved coreference, competing relation classifications, missing source anchor, declared projection loss. The system is allowed to say *unknown, ambiguous, unresolved, insufficiently grounded* — that is not a weakness, it is an essential property of a trustworthy compiler.

### Acceptance tests the compiled output must pass

These are the corpus's own acceptance conditions, named here so a build can be checked against them by name rather than by intuition:

| ID | Condition |
|---|---|
| **AT-1** | Every card, group, and typed link has a re-sliceable source span **or** an explicit non-source status. |
| **AT-2** | *"A said that B happened"* produces an outer `SAY` card and an inner card, joined by `NESTED_IN`. The projection preserves outer, inner, and the relation. |
| **AT-3** | Reported, believed, possible, denied, quoted, planned, or conditional content never becomes an unqualified fact without an explicit rule or policy record. |
| **AT-4** | A list, recipe, workflow, or procedure stays an **ordered group** with membership and ordering preserved. If it occurs inside reported speech, the containing relation stays visible. |
| **AT-5** | A rendering preserves the qualifications that change meaning. *"Carter testified that she saw Cole leave"* renders as that — **not** as "Cole left." |
| **AT-6** | A projection that drops a source span, qualification, nesting relation, candidate, role binding, or other required field emits a **machine-readable loss declaration**. |

AT-4 is the one that catches procedural text: a recipe whose steps become an unordered bag of claims has failed, even though every step survived individually. AT-5 is the anti-promotion test in its most quotable form — it is worth remembering the pair, because a pipeline can pass AT-2 (the nesting exists) while failing AT-5 (the rendering flattened it anyway).

### The seven tests that must keep passing

From `composition-of-predications.md` §8. Each names what the ledger must preserve, not just what it must emit:

| ID | Source | Must keep |
|---|---|---|
| T1 | *The stove is hot.* | one card: `BE` + THEME=stove + ATTRIBUTE=hot; **no invented AGENT**; no group |
| T2 | *Bob said that P.* | two cards; `NESTED_IN` join; **P not our fact** |
| T3 | *P, Bob said.* | same boxes as T2 — word order does not change the join |
| T4 | stove hot AND skillets hot under one saying | one box, two peers |
| T5 | *Bob said X and Y and Z(Q)* | X≠A; Q under Z under SAY |
| T6 | recipe with *unless* | exception, not cause |
| T7 | past-tense cooking story | sequence, **not** procedure |
| T8 | news said / may / denied | three frames; **no `price=high`** |
| T9 | *Carter saw Cole leave* | **not** "Cole left" |
| T12 | "He" after *Bob met Bill* | LEGAL_GAP. **Binding is a fail** (Law 14) |

**T8 and T12 are the anti-oracle tests.** T8 fails if the pipeline promotes "news said the price may be high" into "the price is high." T12 fails if the pipeline resolves an ambiguous pronoun instead of leaving it `LEGAL_GAP`. A pipeline that "succeeds" on these has failed — which is why the tests are written as "must keep," not "must produce."

### The fixtures — the texts to build against, and what each one catches

The seven tests above name what the *ledger* must preserve. They do not give you text to run. These six fixtures do: each is a small, frozen text plus the failure mode it is designed to catch. Build one stage at a time against them, and run each stage's test on the **previous stage's frozen artifact** — never on a fresh LLM call. If stage 04's test calls the model again to produce its input, the test measures the model's variance instead of stage 04's correctness.

| # | Fixture | What it catches |
|---|---|---|
| FX1 | A procedural text (a recipe) | Silent step compaction — two steps merged into one claim |
| FX2 | A Wikipedia article with markup | Reference junk surviving into the prose |
| FX3 | A nested attribution (*Bob said that P*) | Our facts absorbing the reported speaker's facts |
| FX4 | A pronoun with no antecedent in text | An invented binding where a legal gap belongs |
| FX5 | A passive sentence with a known subject | A passive flattened to active, losing who did what |
| FX6 | A sentence with a stance-bearing modifier (*very interesting*) | A judgment promoted into a fact |

FX3–FX6 correspond to T2/T8, T12, and the hard cases above; they are the runnable form of tests already named. FX1 and FX2 are new.

#### Two keys, two jobs — the lineage key is not the order key

The document uses the word "offset" in two places that mean different things, and a coder who reads them as one will build the wrong thing. So, stated once: **character offsets are the lineage key; predication ordinals are the order key.** They answer different questions and neither may do the other's job.

- **The lineage key answers "where did this come from?"** A character offset into the frozen source is how a claim proves it traces to *this* sentence. This is the key the round-trip score rests on — without it you cannot say the output is a rendering of *that* input rather than some other text. It survives only because the source is frozen at stage 02 and later stages filter spans over it rather than rewriting text. Use it for provenance and for nothing else.
- **The order key answers "what came first?"** An integer position — `predicate_token_index`, `paragraph_index`, `sentence_in_para` — is how claims are ordered, and how the rehydrator knows "small red" from "red small." It is recomputable from the text's own sequence, so it survives rewriting and translation. Use it for ordering and for nothing else.

**Never order claims by character position.** The document has measured this and it is not a hypothetical: two claims tied on `span.start_char` 112 sorted 23 then 39 by token index, which is the order the source printed — character position would have ordered them wrongly. And **never reconstruct text by stitching character spans**: that is what L8 forbids, and it breaks the moment the text is rewritten or translated. The fused phrase is a discrete field keyed to predication order — "No character-position stitching" above — not a span to concatenate; `modifier_ordinals` is an ordinal into the modifier list, not a character offset.

The failure this prevents is subtle: a coder who uses character offsets for ordering gets *mostly correct* results on short documents and drifts on long ones, so the bug looks like a parser problem rather than a key-confusion problem. Keep the two keys separate in the schema and the bug cannot be written.

#### The build order — freeze each stage's artifact before testing the next

Build one stage at a time, and **run each stage's test on the previous stage's frozen artifact**, never on a fresh LLM call. If stage 04's test calls the model to produce its own input, the test measures the model's variance instead of stage 04's correctness. Freeze the artifact once, commit it, and test against the frozen copy. The frozen copies are the fixtures' second half: text plus the artifact each stage must produce from it.

This matters more than it sounds, because it is what separates "stage 04 is wrong" from "the model was unlucky today." In the FX1 measurements below, one run in six returned **zero claims** from correct input — the same input that worked five times. Without frozen artifacts, that run looks like a burst failure and sends you rewriting stage 04. With them, it is what it is: an empty-output failure in the extraction call, fixed at the call site.

#### FX1 — the procedural text, and why its claim count cannot be a pass criterion

**STATUS: BUILT AND MEASURED (run 2026-10-27, `deepseek/deepseek-v4-flash`, temperature 0).**

The text is eight ordered steps: preheat the oven; grease two round pans; dust them with flour; melt the chocolate; cream the butter and sugar; beat in the eggs; stir in the chocolate and vanilla; whisk the dry ingredients. Extract claims from it six times and measure what you get:

| Run | Schema | Claims returned | Order kept | Note |
|---|---|---|---|---|
| 1 | plain `claim_text`, `predicate` | 8 | yes | passive restatement ("The oven is preheated to 350 degrees") |
| 2 | plain | 8 | yes | imperative restatement ("Preheat the oven…") |
| 3 | plain | **0** | — | `finish_reason=length`: 4,228 reasoning tokens, **empty content** |
| 4 | with `sequence` | 8 | yes | ordered 1–8 |
| 5 | with `sequence` | 8 | yes | ordered 1–8 |
| 6 | with `sequence` | **7** | yes | **steps 2 and 3 merged**: "grease two round pans and dust them with flour" |

Three things this establishes, and each one changes how you test:

**The order survives defluffing.** Every run that returned claims returned them in source order. An ordered-group schema buys less than the design assumed — and the one run that lost a step (`run 6`) kept the order of the seven it returned. Order is not the fragile property here. **Step count is.**

**Claim count is unstable and therefore cannot be the pass criterion.** The same text at temperature 0 produced 8, 8, 0, 8, 8, 7. Run 6's merge is the exact defect this fixture exists to catch: "grease two round pans" and "dust them with flour" are two instructions, and folding them into one claim loses one. But you cannot catch it by asserting `count == 8` — run 3 returned zero claims and would "fail" for a reason that has nothing to do with compaction. **Assert on the set of instructions recovered, not on the count.** Every source instruction must appear in some claim; a claim may be split but must not be dropped. That assertion passes runs 1, 2, 4, 5 and fails run 6 — and run 3 is a separate, named failure (`empty_output`), not a count mismatch.

**An empty 200 OK is a real outcome, not a hypothetical.** Run 3 returned HTTP success with no content because the model spent every token on internal reasoning. A pipeline that checks the status code and not the content will store zero claims and report success. **Every extraction call must fail loudly on empty content** — this is measured, and it happened in one of six runs.

Do not treat "claims came back in order" as the fixture's evidence. It is true, it is easy to check, and it is nearly worthless: a pipeline that flattened the order *and* merged steps would still pass it. The fixture's job is to catch the merge.

#### FX2 — the Wikipedia text, and the markup that is mechanical

**STATUS: BUILT AND MEASURED (run 2026-10-29, ums rebuild).** Round-trip composite 0.7753, PASS, 0 criticals; markup survivors in rehydrated output: none.

The source carries `<ref>` blocks, `{{cite}}` templates, superscripts, and table markup. These are **mechanical**, not judgment: a `<ref>` element and its contents are a citation apparatus, and the prose does not assert them. Strip them before defluff — this is a normalize step (stage 01.5) and it is deterministic, so it needs no LLM and no fixture judgment. The fixture's assertion is simply that no `<`, `{{`, or `[edit]` appears in the rehydrated output, and that no citation text was promoted into a claim.

The fixture's assertion (no `<`, `{{`, or `[edit]` in rehydrated output) held on the 2026-10-29 run.

### Built is not used — the standing failure mode, with instances

**An artefact existing is not evidence it works.** This is the failure this codebase produced most often, and it is worse than a crash because it returns a confident answer. Every row below was measured, not suspected:

| Artefact | What was actually true |
|---|---|
| 12 of 29 dictionary tables | **empty in production** |
| `microgloss_fragment` | **0 rows**, and its self-test **passes** |
| `lemma_fragment_stemmed` | **19,819,802 rows**, never queried by anything |
| `context_score` | **0** on every tested term — a score carrying no information |
| `proposed_tickets.psv` | 116 lines, **98 valid, 18 malformed** — a source of truth failing its own parse |
| `SPECIFICATION_v2.md` §2/§7 | documents **five files that do not exist** |
| `preprocess` package | exists, but `cli.py` **never imports it** |

**The rule that follows: assert non-emptiness, or say plainly the artefact is not built.** Silence is not verification. A table nobody has read from and a table that works are indistinguishable to every check that counts rows.

**Corollary — the self-test that passes on an empty table is worse than no self-test**, because it converts an absence into a passing signal. A self-test must assert there was something to test.

#### Four measured traps this codebase hit, so the next build does not

These are not style preferences. Each one produced a wrong answer that looked right.

**1. A probe that crashed is not a probe that completed.** If a script raises partway, the sections that printed already printed real results — and the sections after the traceback never ran. **Never quote a section that follows a traceback.** Several wrong conclusions in the previous build came from reading output as complete when the file ended in `Traceback`.

**2. A reused database cursor silently truncates the outer loop.** Running an inner query on the *same* cursor driving an outer iteration invalidates the outer iteration, which exits after ~2 rows. Measured: a collision probe reported "2 rows in multi-sense groups" when the true value was **514,071** — wrong by a factor of ~257,000, printed cleanly, and signed off. Use a fresh cursor for the inner query, or materialise the outer loop first.

**3. Truncated console output is not the file.** A sample block *looked* like two rows received the same ID, contradicting a passing validation; grepping the actual output file showed they differed. **Check the file, not your impression of the console.**

**4. `NOT LIKE '%'` matches nothing.** `%` is the wildcard, so negating it excludes every row — and the empty result reads as a real finding ("no such lemmas"). A vacuous truth is indistinguishable from a discovery unless you inspect the query.

#### An exporter is not proven until it survives a torture fixture

The forward lane is safe today because prose goes *into* SQLite. The reverse and projection lanes embed arbitrary source prose into formats that require escaping, and **that is where a `"` corrupts a hand-built literal silently — the file loads, the data is wrong.**

| Target | Required mechanism |
|---|---|
| Turtle / JSON-LD | `rdflib` / `json.dumps` — **never hand-concatenate** |
| Cypher | **parameterised** (`$param`), never string-interpolated |
| CSV | the `csv` module (RFC 4180), never manual quoting |
| TypeQL | library, or a single audited escaper |

**The rule:** every exporter is proven against a **torture fixture** — one document containing `"`, `'`, `\`, a newline, `#`, `<`, `>`, `&`, non-ASCII, and an emoji — asserting the exported value round-trips byte-identically. An exporter that has not survived that fixture is not proven, and "it loaded fine" is not evidence.

**On the writing side:** any script appending to a line-oriented source of truth must reject **both** `|` and `\n`/`\r` in every field *before* writing, then re-parse and assert the row count. The previous build's guard checked pipes and not newlines — and an embedded newline is exactly what shattered one row across **18 physical lines** while the row count stayed correct. **Detection after corruption is not prevention.**

### Admission discipline — when a fixture needs something new

```text
property first, subtype second, new type last.
New family only if a new layer appeared.
```

If a fixture needs a new *family* of attachment, stop — the grammar is wrong. If it needs a property on an existing spoke (path `from`, degree *soooo*), add the property. If it needs a bundle with one reason, open a group. If it needs two independent cards related, write a link. If it needs a whole second predication inside the first, write `NESTED_IN` — that family existed already and was never a role.

This is the rule that keeps the fifteen closed. Every "just one more role" is local and reasonable; in aggregate they reopen the list. A sixteenth role returns integration cost to the square of the number of systems.

## Where the rest lives — and what this doc now carries

This document is self-contained for a coder: it carries the roles with their membership tests, the closed vocabularies, the nest mechanics, the laws, the legal gaps, the tests, and the walk-through. You do not need another file to implement against it.

The source documents remain the authority for their own subjects. Read them when you need the argument, not the rule:

| Document | What it is authoritative on | Why you'd open it |
|---|---|---|
| `big_picture_docs/sgf-roles-and-joins.md` | The full argument for a closed fifteen, why not a sixteenth, book-label → stored-code mapping, ten worked prose samples | You are disputing a role assignment or mapping an outside vocabulary onto ours |
| `big_picture_docs/composition-of-predications.md` | The composition grammar in full, the C-laws, the T-fixtures | You are adding a group kind or link type and need the admission test |
| `big_picture_docs/sgf-predicate-and-hub.md` | The hub-selection rule in full (the `be` overload, pseudo-copulas, omitted copula) | A verb's hub choice is ambiguous |
| `big_picture_docs/prose-to-sql-semantic-architecture.md` | The prose→SQL architecture in essay form | You want the design rationale rather than the spec |
| `big_picture_docs/SCHEMA.md` | The 3NF schema: the table list, the ER sketch, key design decisions, and the schema's own open-questions list | You are writing SQL, adding a column, or checking whether a table exists |
| `big_picture_docs/SCHEMA_REFERENCE.md` | The table-by-table developer reference: core tables in detail, the enums, three worked example queries | You need what a specific column means or how to query the ledger |
| `docs/specs/SCHEMA_DDL.txt` | An extracted DDL text dump — **STALE, DO NOT TRUST** | Never. See "Where the DDL actually lives" below |
| `docs/history/canon-pivot.md` | Canon-1 predication language: operator bundle, entity/set ids | You need the richer operator table. **Note:** it uses `HAS_` prefixes and a **2-join** (fill/member) model that our three joins supersede |
| `HANDOFF_LLM_TAKEOVER.md` | The 100% LLM mandate in full, the hardcode hit list, the measured failing baseline (composite 0.5974), the canonicalization gap | You are replacing a heuristic with an LLM call and need the mandate's exact wording |
| `clean_language.md` | The CE-IR design conversation in full: the v1.0 sketch, the draft 0.1 spec's twelve subsections, the Clean Koine spec, the four Ephesians experiments and their results table | You are implementing CE-IR and want the worked examples. **Carried into this document** in "CE-IR worked examples" — read this file only for the Ephesians verse-by-verse detail |

**Corrections this document carries against its own sources:**

- **`HAS_` prefixes are not ours.** The source docs sometimes write `HAS_AGENT`, `HAS_CONTENT`, `HAS_ASSERTION`. Our stored codes are **bare**: `AGENT`, not `HAS_AGENT`. `HAS_CONTENT` is a query view over `NESTED_IN`, never a stored role. `HAS_ASSERTION` is retired — assertion rides `assertion_status` plus the `NESTED_IN` join. `HAS_NEXT_EVENT` is `PRECEDES`. Map forward on read; never write the prefixed form.
- **Two joins, not three, in Canon-1.** Canon-1's fill/member pair is a subset. Its "fill" is our POINT; its "member" is our CONTAIN. It has no equivalent of LINK, which is why nesting and typed relations were hard to express in it. Our three joins are the superset.
- **`clean_language.md`'s v1.0 sketch is superseded by its own draft 0.1.** The sketch says "if no tense particle is provided, present tense is assumed" and implies `past` means completed. The draft says the opposite on both: "absence of a tense marker does not silently mean present," and "`past` does not itself mean completed." **Where the two disagree, draft 0.1 wins.**
- **`clean_language.md`'s marker set is twelve, not fifteen.** Its markers (`agent`, `patient`, `recipient`, `destination`, `source`, `means`, `cause`, `purpose`, `companion`, `location-inside`, `location-on`, `time-at`) mix roles with locations and omit THEME, EXPERIENCER, BENEFICIARY, MANNER, and ATTRIBUTE. The mapping table in "CE-IR role markers → our fifteen roles" bridges them. Emit the marker, map to the role, never store the marker as a role.
- **We do not build a language.** The document presents "Clean English" as a constructed language with its own grammar. Our CE-IR is a *notation*, used and discarded within one pipeline run. Nobody speaks it. That is why we call it CE-IR and not "Clean English."

### The DDL — a companion document, and it must stay in sync

**The schema's source of truth is the companion DDL document.** This document prescribes the shape of the data; the DDL document gives the actual `CREATE TABLE` statements. The two must agree. Where they disagree, **that disagreement is a defect in one of them and must be resolved before coding continues** — not deferred, and not resolved by preferring whichever is more convenient.

**Why the DDL is a separate document:** this document is about *meaning* — axioms, laws, roles, the argument for the shape. The DDL is about *columns and constraints*. Putting 56 tables of SQL into an argument about the structure of meaning makes both harder to read and makes the argument look like a schema listing. Two documents, one subject, explicitly cross-referenced.

**The sync obligation runs both ways:**

- If you change a MUST in this document that has a schema consequence — a new required column, a changed enum, a table that no longer matches — **the DDL document must change in the same work.** A MUST with no column behind it is unenforceable.
- If you change the DDL — add a table, change a constraint, rename a column — **check whether this document's rules still hold.** A column that permits a state this document forbids is a defect in the schema.

**The stale dumps in the workspace are historical and must not be trusted.** An earlier text dump of the schema exists in the repo and is materially behind — it lists a fraction of the tables the old system had, and it predates the dictionary and reference layers entirely. Do not read it as authority and do not extend it. The companion DDL document replaces it.

**What the old system's schema got wrong, so the new DDL does not repeat it:**

| Old defect | What it means for the new DDL |
|---|---|
| Nine `synapse_kind` values seeded, two ever produced | Seed only the kinds the pipeline actually emits. A kind with no producer is a lie in the vocabulary. |
| `entity_alias` at 1:1 — one row per surface, never grouping | The alias table's MUST is that it **groups**. A 1:1 table violates A3 and must fail validation. |
| `entity_type` populated on 13 of 57 rows, with values disagreeing with its own comment | A column that is usually NULL and whose enum disagrees with its documentation is worse than no column. Either populate it or drop it. |
| Canonical IDs optional in practice | A6 requires an ID on every node. Make the column NOT NULL, provisional at minimum. |

These are not bugs to port. They are the failures the new schema exists to prevent.

---

## FAQ — questions a coder will actually ask

These anticipate what a coder will hit. Each answer names the law or the section that settles it.

### Getting started

**Where do I start?**
Read *The axioms* first — seven statements, five minutes, and everything else is downstream. Then *Abstract* → *The one-sentence version* → *One sentence, all the way through* (the walk-through), which shows every step doing its job on one sentence. Then *The pipeline — the steps to build, in order*: the two lanes' script lists give the build order and the deliverables. Then *The step contract* for what each step MUST do. Then *The laws* for what must not change. **Do not read the old code in `code/` as a guide** — it did not work and it is being replaced. Read this document, and borrow a snippet from the old code only when you know precisely what the snippet does and that it satisfies the MUST for its step.

**How long is the pipeline, in steps?**
Fifteen steps across two lanes — twelve in Lane 1 (prose → SQL), three in Lane 2 (SQL → prose and comparison) — plus one orchestrator. The script lists in "The pipeline — the steps to build, in order" give every one of them by name, and the step contract table is authoritative when this document's prose disagrees with it.

**What is the minimum I need running to test one step?**
The artifact from the previous step. Every step reads the previous artifact and writes its own. Artifact names are the design's, and each step's contract names what it produces — see "The pipeline — the steps to build, in order" for the full script list and "The step contract" for what each must guarantee. Point your step at the artifact before yours and you never need the full pipeline.

### The rules

**Why can't I add a sixteenth role?**
Because the cost is superlinear. An open schema lets every system mint `writtenBy`, `hasAuthor`, `creatorOf` — then each pair of systems needs a mapping, and the cost grows with the square of the number of systems. A closed list turns "is this legal?" into a membership check. If a meaning does not fit the fifteen, it becomes another predication, a group, an attribute, or a lexicon sense. Full argument: `sgf-roles-and-joins.md` §3–4.

**What do I do when a role assignment is genuinely ambiguous?**
Return `UNRESOLVED` with the possibilities listed. Do not pick one. Tier C exists for this (role resolution in the synapse step), and the `method` string records that the decision was not made. A guess recorded as `tierA_map` at 0.95 confidence is a lie; an `UNRESOLVED` at 0.0 is honest.

**Why is the AGENT role not just "the subject"?**
Because subjects lie. "The stove is hot" has a subject and no agent. "The window broke" has a subject and no chooser. **The volition test — could the entity have chosen not to act? — is the question the LLM asks, not an algorithm Python runs.** A stative or copular subject resolves to THEME, not AGENT. Do not write `if dep_ == "nsubj": role = "AGENT"` — that is a grammar rule, and it is wrong on "the stove is hot."

**When do I call an LLM and when do I not?**
Every time the answer requires knowing the language. Python's share is mechanical — segmentation, offsets, validation, SQL, and reporting the parse's structure as evidence. An LLM's share is everything semantic: sense disambiguation, attachment, causal-vs-sequential, role assignment, verb-dimension reading, prose realisation. Batch it (L5) — one call per stage per document. If the LLM is off or uncertain, emit a legal gap (L6), never a default that looks like data. **The question is not "is this easy enough for Python?"** — almost every grammar question looks easy until its long tail arrives. The question is "does answering this need knowledge of the language?" If yes, it is the model's.

**Why is a word list banned?**
Because word lists do not survive paraphrase. Which word marks a cause, a concession, a condition — English has infinite ways to say each. A 22-word list of "experiencer verbs" misses the 23rd. The replacement is always the same: structure gives you the evidence (the `mark` token, the dep label), a batched LLM classifies its function into the closed vocabulary. `EXPERIENCER_LEMMAS` and `PREP_ROLE_CANDIDATE` were both removed for this reason; their replacements are `classify_verb_semantics()` and the batched prep classifier.

**And a dep-label-to-role map is the same defect.** `nsubj → AGENT`, `dobj → PATIENT`, `dative → RECIPIENT` look like structure but are grammar rules: "the stove is hot" has a subject and no agent, "the book cost me five dollars" has an object that isn't a patient. The parser reports position; the model decides role. If you find yourself mapping a dep label straight to a role name in Python, you have written the thing L8 bans.

**And the label names change per model, so write the evidence packet language-neutrally.** These are the same four positions in five installed models (measured 2026-10-27):

| Position | `en_core_web_sm` | `de_core_news_sm` | `es_core_news_sm` | `fr_core_news_sm` | `zh_core_web_sm` |
|---|---|---|---|---|---|
| subject | `nsubj` | `sb` | `nsubj` | `nsubj` | `nsubj` |
| direct object | `dobj` | `oa` | `obj` | `obj` | `dobj` |
| indirect object | `dative` | `da` | `iobj` | `iobj` | — |
| determiner | `det` | `nk` | `det` | `det` | — |

A coder who writes `if dep_ == "dobj"` finds the direct object in English and Chinese and finds **nothing** in German (`oa`) or Spanish (`obj`). The fix is not a longer `if/elif` — that is the same defect with more branches. It is one **position-name normalization layer**: map each model's labels onto language-neutral position names (`subject`, `direct_object`, `indirect_object`, `copular_complement`, …) in a single table keyed by model, then build the packet from position names. Python reports `subject`; the model decides AGENT. The normalization table is accounting — it translates vocabulary, not meaning — and it lives in exactly one place so adding a language is one row, not one rule per step.

**Can the LLM invent a role name?**
No. The fifteen are **locked canon** — a closed set, seeded in the schema. The model chooses among them and may return `UNRESOLVED` with candidates; it may not return `AGENT_SECONDARY` or `EXPERIENCER_OR_BENEFICIARY` or a role named after a verb. Python validates membership mechanically and rejects anything outside the set. That check is accounting. If a meaning genuinely does not fit the fifteen, it becomes another predication, a group, an attribute, or a lexicon sense — not a sixteenth role, and not a model improvisation.

**Can I store a text snippet to reconstruct the sentence later?**
No (L8). No character positions, no stored snippets to stitch. Use the language-neutral sequence ordinals — `predicate_token_index`, `paragraph_index`, `sentence_in_para` — which reproduce source order without depending on text layout. A measured case: two claims tied on `span.start_char` 112 sort 23 then 39 by token index, which is the order the source printed. Character position would have ordered them wrongly.

### The data

**Where does a claim's verb live?**
On the `synapse` row — the hub. `predicate`, `lemma`, `canonical_id`, plus all verb dimensions (tense, aspect, voice, mood, person, number, finiteness, valency, transitivity, reflexivity, modality, polarity). Stage 04's `predicate_occurrence` is staging only; stage 08 materializes it onto the synapse row. Rehydration reads the synapse row directly, so there is no join through staging and nothing is lost.

**Where do determiners and quantifiers live?**
On the `noun_phrase` row — `definiteness`, `determiner_surface`, `quantifier_kind`, `exhaustivity`, `cardinality_value`, `reference_mode`. "A book" vs "the book" vs "five books" is participant-node information, not hub information. Note the measured gap: neither spaCy model emits UD `PronType` on determiners, so `quantifier_kind` is a measured 0/N today. The column exists so the LLM leg has somewhere to commit.

**Where does "at noon" vs "by noon" live?**
On the participant edge — `synapse_participant` — as `temporal_relation` (`BEFORE|AFTER|DURING|OVERLAPS`) on the `noun_phrase`. A point, a deadline, and a duration are different claims about the same noun, so the relation is a property of the spoke, not the node. Same pattern for `location_path` (`ORIGIN|DESTINATION`) and `parent_np_id` (PP/relcl attachment).

**Where does "the book is red" vs "the red book" live?**
Different places, deliberately. "The red book" is a modifier on the `noun_phrase` — it identifies which book and asserts nothing. "The book is red" is a full `BE` wheel with `ATTRIBUTE: red` — it asserts. Collapsing them makes a presupposition into an assertion. The burst contract's "don't burst" branch is what keeps them apart.

**How do I know which entity "the book" and "it" refer to?**
Stage 03's alias map plus stage 03.5's reference resolver. The map groups all surfaces of one entity; the resolver returns `RESOLVED` / `AMBIGUOUS` / `UNRESOLVED`, never binding on proximity alone. Measured gap: the map currently groups by exact surface only, so "her very good friend Ben" and "Ben" are separate entities today. The anchor key cannot land until that map is rebuilt.

### Debugging

**How do I know which stage dropped this?**
Follow the lineage. Every stage's artifact is keyed by document and stage, and records which artifact it came from. Start at the round-trip critical ("participant X is missing from the output"), find the claim in `11_round_trip.json`, look up its predication in `05_synapses.jsonl`, and walk backward through `04_composition.jsonl` → `03_predications.jsonl` → `01b_prepared.jsonl` → `01_ingest.jsonl`. The first artifact where the claim is absent is the stage that dropped it. That is what "the lineage is load-bearing" means.

**The round trip says a participant is lost, but the output looks fine.**
Check whether it is a substring false positive. The `participant_loss` check does a substring test, so a participant spread across two sentences fails to match. Measured case: "Ludwig van Beethoven (baptised 17 December 1770 – 26 March 1827" is reported lost when the output legitimately splits it. The check needs to see the relocation, not the substring.

**The tense_drift check fires on a sentence with no aux.**
Check `passive_aux_surface`. If it is `NULL`, the source printed a bare participial adjunct ("Born in Bonn…", "(baptised 17 December 1770)") which carries no aux by construction — there is no tense to drift. Only a genuine finite passive (`passive_aux_surface='was'`) owes the full aux-chain check.

**A stage produces output but the ledger is missing rows.**
Check whether the step wrote to its artifact but not to the DB. Only the materialize step writes to SQLite — every other step writes a `.jsonl` or `.yaml` artifact. If a row is in the artifact but not the DB, step 08 dropped it; if it is in neither, the step never produced it.

**How do I prove a fix is general and not fitted to the fixture?**
Use a synthetic fixture whose actors appear nowhere in the code — a town council, a plant, a water tower, a school. A fix that makes a fixture pass cannot have been fitted to it if the fixture's nouns are in no code path. This is also why no named example may appear in a prompt or docstring.

### The hard cases

**What do I do with "his girlfriend Ava"?**
It is an **appositive-fusion**, not a modifier-fusion. The anchor is the named referent (Ava); "his girlfriend" is a relation to Bob. The claim is `Ava = Bob's girlfriend` — two participants, Ava and Bob. If you store "Ava" as the anchor and "girlfriend" as an ATTRIBUTE, you have stored "Ava is a girlfriend" and dropped Bob. That is the failure mode.

**What do I do with "who once proposed"?**
It is a relative clause — emit the burst claim **and** the `NESTED_IN` edge with `method = relcl`. Do not invent a fifth burst relation type for it; the nest already exists and a second name for it is the "two homes for one fact" defect.

**What do I do with "very interesting"?**
Burst it **with its stance**. It is the author's judgment, not a fact. Burst flat and you have manufactured an assertion. The stance lands in the `synapse` row's stance field — the same field the verb dimensions already use. No new column.

**What do I do with "around noon"?**
Do not burst it. "Around" is an approximator on the TIME spoke's precision, so it stays on the `noun_phrase` row (`temporal_relation` and precision columns) and gets no burst claim. In the `fused_phrase_modifier` table it would be a row with `carried = 1` and no `predication_id`.

**The sentence has four modifiers on one noun. Do I make four claims or one?**
Four claims, all anchoring to the same entity. "The book is small" and "The book is red" share the book as THEME — the shared participant *is* the connection, so no link between those synapses is needed. A link is only needed when the relation between two claims carries meaning the claims do not — sequence, cause, nesting. "Red" and "small" have no relation beyond sharing the book.

**When does a modifier become an assertion?**
When the burst decision (LLM judgment) determines the phrase's structure is fusion — i.e. when the modifier's assertion is genuinely part of what the sentence asserts. "The red book" does not claim redness; it presupposes it. "The book is red" claims it. The five-field contract's relation type and stance field exist to keep those distinguishable.

### Working on this document

**This document says X, the old code does Y. Which is right?**
**The document.** The old system did not work and is being replaced; it cannot be the standard for its own replacement. If the old code disagrees with this document, the code is wrong — that is why we are starting over. Do not match the document to the old code's behaviour, and do not "fix" a new implementation to reproduce an old bug because the old code "already did it that way."

**One exception, and it is narrow.** If the old code does something this document does not describe at all — a detail neither specified nor forbidden — then read the old code to learn what was being attempted, and decide whether the attempt satisfies the MUST for that step. Borrow the *insight*, not the implementation. The line to hold: this document governs whenever it speaks; the old code is evidence only where the document is silent, and even then it is evidence about a failed system, not a standard.

**Where do I add a new group kind or link type?**
Not here. Add it to the closed vocabulary in the schema, then run the admission test in `composition-of-predications.md` §8: property first, subtype second, new type last; a new *family* only if a new layer appeared. Then update this document's closed-vocabulary list.

**What is specified here but not built?**
One thing: the CE-IR contract as implemented prompt text inside stages 04 and 10. (The burst contract's five fields, the `fused_phrase` DDL, the relation-type seed, and the tag-to-ID mapping table are all **built** as of 2026-10-29 — see the inline STATUS markers.) **The rest is intended as described, and where the running code disagrees with this document, the document is right and the code is the defect** — read the code only to find out what actually exists today, never to learn what the design should be. The status section and the inline STATUS markers say what is built where it matters. **Note:** CE-IR is *not* a stage to build — it lives inside stages 04 and 10. An earlier draft of this document listed it as a standalone stage; that was wrong and has been corrected.

**How do I know whether a number in this document is measured or intended?**
By its **standing**, and there are four of them, not two. "Measured or intended" is a useful question that is too coarse to act on, because "intended" covers three very different commitments. Every claim in this document carries one of these:

| Standing | What it means | What it licenses you to do | Marker in this doc |
|---|---|---|---|
| **BUILT AND MEASURED** | It is in the code *and* a run produced a number for it. | Quote the number; defend it to a reviewer; build on it. | Names the fixture and the run date, or carries a table row with a value. |
| **SPECIFIED, NOT RUN** | The design is complete enough to implement and it has not been implemented or measured. | Implement it. Do *not* quote a number for it. | `STATUS: SPECIFIED, NOT BUILT` or "the contract to implement." |
| **DESIGNED** | The shape is chosen; the details are not yet settled enough to hand to a coder. | Argue with it. Do not schedule it. | "should," "would," "the plan is." |
| **ON A ROADMAP** | Named as future work with no design commitment. | Plan around its absence. Do not count it. | "next," "later," "not in version one." |

The distinction that matters most is between the first two. A number whose standing is SPECIFIED, NOT RUN is not a measurement — it is a design's expectation, and it will survive every review until someone runs it. That is the failure this register exists to prevent: **a green number that does not mean what it says** is almost always a SPECIFIED figure that drifted into a table without its marker. The burst DDL's five fields and the `fused_phrase` tables are **BUILT (ums, 2026-10-29)**; the walk-through's stage 06 rows are marked ILLUSTRATIVE; anything unmarked is BUILT AND MEASURED. If you find a figure with no marker and no run behind it, that is a defect in this document — say so rather than trusting it.

*Why not just "measured or intended":* because the walk-through needs to be read as a demonstration (DESIGNED) without being mistaken for a run (MEASURED), and the projection lane needs to be read as planned (ROADMAP) without anyone budgeting for it as though it were built. Four words keep those three apart; two words merge them.

---

## Glossary — the terms this document uses

Alphabetical. Every term here is used elsewhere in the document without explanation; look here when one arrives cold.

| Term | What it means in this document |
|---|---|
| **Adjunct** | A participant in a clause that the verb does not *select* — "at noon", "in Vienna", "with a hammer". Distinguish from **core argument** (subject, object), which the verb's meaning requires. Adjuncts attach to the hub but are not part of its valency count. |
| **Aktionsart** | The *inherent shape* of an event as the verb describes it — whether it is a state, an activity, an accomplishment (has an endpoint), or an achievement (instantaneous). German for "kind of action". Distinct from **aspect**, which is how the speaker *presents* that shape grammatically. A verb's aktionsart does not change with tense; its aspect does. |
| **Appositive** | A noun phrase placed beside another noun phrase to rename or describe it — "Ben" in "her friend Ben", or "the civil rights leader" in "Dr. King, the civil rights leader". The appositive asserts identity or attribution, so it carries a claim. Compare **modifier**, which does not. |
| **Aspect** | How the speaker presents an event's internal shape: *simple* (whole event), *progressive* ("was giving"), *perfect* ("had given"). A grammatical choice, not a property of the event. One of the verb dimensions. |
| **Assertion status** | The claim's reported framing: whether the source *asserted* it, or only reported, denied, questioned, hypothesised, or quoted it. `REPORTS(A, P) ⊭ P` — a reported claim is not an asserted one. Stored in `synapse.assertion_status` (distinct from **stance**, which has its own column). |
| **Burst / bursting** | Splitting one fused sentence into its atomic claims. "Bob gave his girlfriend Ava a book" becomes `GIVE(Bob, Ava, book)` + `BE(Ava, Bob's girlfriend)`. The name comes from "exploding" the compressed sentence. Also called **decompression**. |
| **CE-IR** | **Clean English Intermediate Representation** — a prototype notation using hyphenated tags (`bank-money`, `loc-inside`) to make a claim's structure visible before canonical IDs are assigned. *Not* the canonical ID system; a preliminary step that sits between defluffed text and canonical grounding. Two separate stages, never merged. |
| **Canonical ID** | The five-field identifier every node carries: `language.lemma.microgloss.part_of_speech.namespace` — e.g. `en.bank.financial_institution.noun.wordnet`. The microgloss disambiguates sense; the namespace says whether the term is public (dictionary-derived) or private (document/business-specific). Assigned *provisionally always*, upgraded to official by dictionary lookup. |
| **Composition** | How two or more predications relate to form a larger unit — a group (peers), a nest (parent-child), or a typed link. Composition is *between* claims; roles are *inside* a claim. Law 4: a role never expresses composition. |
| **Core argument** | A participant the verb's meaning requires — subject, direct object, indirect object. Contrast **adjunct**. Core arguments count toward **valency**. |
| **Copular** | A verb that links a subject to a complement without describing an action — "Bob **is** a doctor", "Bob **is** cold". The hub is `BE`; the complement is an ATTRIBUTE or CLASSIFICATION spoke. Copular `be` is a stative verb and its own hub; auxiliary `be` ("was broken") is *not* a hub — it carries tense for another verb. |
| **Deconstruction** | Same operation as **bursting**, viewed from the opposite direction: the sentence was a compression, so deconstruction is decompression. |
| **Defluff / defluffing** | Removing filler that carries no claim — throat-clearing ("um", "as I was saying", "I'm sorry to interrupt"), self-interruption, and restatement. The output is **claim text**: the same meaning in fewer words. Defluffing removes words but does not restructure. A *separate* stage from bursting. |
| **Determiner** | The word that specifies which instance a noun phrase refers to: *a, the, this, those, some, several, five*. Carries **definiteness** and **quantification**. "A book" introduces; "the book" refers; "five books" quantifies. |
| **Discourse** | Structure above the sentence — how paragraphs, quotations, sequences, and contrast sets relate. Groups at the document level. |
| **Entity** | A thing that can be pointed at. Refers; does not assert. One row in `entity`, plus its mentions. A3: one referent, many surfaces. |
| **Fused phrase** | A noun phrase or clause that packs more than one claim into one string — "his girlfriend Ava" (identity + possession), "the small red very interesting book" (three attributes). The **anchor key** records what was fused so bursting does not lose the binding. |
| **Hub** | The predicate at the centre of a synapse — the verb. The hub carries the verb dimensions and the stance. The spokes radiate from it. |
| **Hypernym / hyponym** | WordNet's taxonomy edges. "Feline" is a *hypernym* of "cat"; "cat" is a *hyponym* of "feline". A dictionary relation, not an entailment (I49: a dictionary is a lexicon, not an ontology). |
| **Instance vs concept** | A concept is a *kind* ("car", "book"); an instance is *one particular thing* ("Bob's car", "the book Bob gave Ava"). Both are entities; the `INSTANCE_OF` link connects them. A4: a specific instance gets its own row even when unnamed. |
| **LEGAL_GAP** | A first-class outcome meaning "the pipeline cannot decide this honestly." Not an error. A named gap can be closed; a gap papered over with a default corrupts every query downstream. Law 14: an anti-oracle fixture checks that a gap *stayed* a gap. |
| **Mereology** | The study of part-whole relations — "wheel is part of car", "chapter is part of book". Along with taxonomy, a form of ontology. Distinct from taxonomy (kind-of), which is what WordNet gives you. |
| **Modifier** | A word or phrase that narrows a noun phrase without asserting anything about it — "red" in "the red book" presupposes redness to pick the referent; it does not claim the book is red. Compare **appositive**, which asserts. Law 16: a modifier attaches to the smallest object whose interpretation it changes. |
| **Mood** | The speaker's relation to the claim's reality: *indicative* (asserts), *imperative* (commands), *conditional* (depends on another claim). One of the verb dimensions. |
| **Modality** | Possibility, necessity, obligation, permission — "can, must, should, may, will". Carries a *source* (speaker, subject, law, evidence) as well as a type. One of the verb dimensions. |
| **NESTED_IN** | The official join for one predication sitting inside another — "Bob said **that Ava left**". Parent → child, `target_kind = 'synapse'`. The child carries its own assertion status. A role never holds a proposition; nesting is a join. |
| **Noun phrase (NP)** | The syntactic unit naming a participant — "the book", "his girlfriend", "Ben". The participant *node* in the schema; the spoke points at it. |
| **Polarity** | Positive or negative. One of the verb dimensions. Distinct from **negation scope**, which records *what* the negation governs. |
| **Predication** | A claim. The unit of meaning. "Bob gave Ava a book" is one predication: it can be true or false. A2: predication asserts, entity refers. |
| **Projection** | A downstream view built from the ledger — an entity graph, a triple store, a search index. Lossy to some degree, and must declare what it dropped (Law 12). The ledger is canonical; projections are conveniences. |
| **Provisional namespace** | The default namespace for a canonical ID before dictionary lookup upgrades it. Provisional IDs are mandatory; official upgrades are optional. |
| **Role (thematic role)** | The part a participant plays in a predication — AGENT (the doer), THEME (the affected thing), RECIPIENT (the receiver), and twelve more. Fifteen total, closed. The role belongs *inside* the claim. |
| **Semantic link** | A typed edge between two predications or a predication and an entity: NEST (nesting), RELATE (typed relation), LIFECYCLE (supersession/correction). |
| **Sense** | One meaning of a word. "Bank" has several: financial institution, riverside, aircraft manoeuvre. The microgloss in a canonical ID picks one. |
| **Sort** | The broad kind a thing belongs to — Person, Organization, Place, Artifact, Event, State, Quality. The *only* piece of upper ontology this design needs (A6). Distinct from **entity_type**, which is a narrower NER-style label. |
| **Spoke** | A participant attachment on a synapse: one row in `synapse_participant`, naming the role and pointing at the participant node. |
| **Stance** | The source's relation to the claim — asserted, or author_judgment for an evaluative modifier (walkthrough C6). Stored in the dedicated `synapse.stance` column (landed 2026-10-29); distinct from **assertion status**, which records the claim's reported/denied/questioned framing. NULL = unknown, never a default. |
| **Stative** | A verb describing a state rather than an action — "is", "has", "knows", "resembles". A1: stative verbs are verbs; the hub may be either kind. |
| **Synapse** | A predication's storage form — one hub row plus its participant spokes plus verb dimensions plus stance plus provenance. The bicycle wheel. One row in `synapse`. |
| **Taxonomy** | The study of kind-of relations — "cat is a kind of feline". A form of ontology. WordNet's hypernym hierarchy *is* a taxonomy; use it rather than rebuilding it. |
| **TBox / ABox** | Description-logic terms. *TBox* = terminology (the vocabulary and its relations); *ABox* = assertions (the individual facts). Loosely: your dictionary layer is the TBox and your claim ledger is the ABox — but only loosely, because your dictionary has no entailment (I49). |
| **Telic** | Having an inherent endpoint — "build a house" is telic (it finishes); "walk" is atelic. Part of a verb's **aktionsart**. |
| **Theta role** | Another name for **thematic role**. From Chomsky's theta theory. The fifteen closed roles are theta roles. |
| **UMS** | **Universal Meaning Store** — the project's name for the 3NF ledger as the canonical, neutral, meaning-preserving store. Graphs and other views are projections of the UMS. |
| **Valency** | How many core arguments a verb requires — *avalent* (0: "it rains"), *monovalent* (1: "Bob sleeps"), *bivalent* (2: "Bob gave a book"), *trivalent* (3: "Bob gave Ava a book"). Structural, from dependency arcs. |
| **Verb dimensions** | The essential grammatical facts about a hub that rehydration needs to restore: tense, aspect, voice, mood, modality, polarity, person, number — plus finiteness, valency, transitivity, reflexivity. Stored as columns on `synapse`. Absent means *unknown*, never a default. |
| **Voice** | Active or passive. "Bob gave a book" (active) vs "The book was given by Bob" (passive). Voice is a grammatical presentation, not a different verb — and it changes which participant fills AGENT. |
| **Wheel** | The visual model of a synapse: hub at centre, spokes radiating to participants. "Bicycle wheel" and "star" are the same picture seen from different angles. An entity's apparent "star" is the set of wheels pointing at it, not a stored structure (A2a). |

### Terms used in the attached essays but not in this document

These appear in `design_patterns.txt`, `canon-pivot.md`, and the insight catalog. Listed so a reader is not stranded when they cross over:

| Term | What it means there |
|---|---|
| **Canon / Canon-1** | A predication pivot language specification (its own document). Not our implementation — ours borrows its fifteen-role freeze. |
| **Pattern Atlas** | The KG design-pattern catalog (30 patterns, 6 families) that sits downstream of our UMS. |
| **Ghost / Candidate** | An entity or claim that is present but not yet accepted — matching our `lifecycle_status = DOCUMENT_LOCAL_CANDIDATE`. |
| **Transition Receipt** | A record that a candidate became accepted. **We do not have this table** — a known gap (insight catalog I21). |
| **ProjectionContract** | The declared statement of what a projection preserves, loses, and can restore. Our equivalent is Law 12. |

### The neighboring systems this design positions itself against

`big_picture_docs/sgf-versus-related-work.md` argues why this compiler is *not* each of these. A coder who has read any of them will bring their vocabulary; these are the terms and what this design does with each.

| Term | What it is | How we relate to it |
|---|---|---|
| **AMR** (Abstract Meaning Representation) | A whole-sentence meaning graph — one graph per sentence, roles PropBank-like (`:ARG0`), nesting normal. | Close in spirit; **graph is the object for AMR, SQL is the object for us.** Stock AMR 1.2 **drops** articles, plurals, tense, aspect, quotation marks, and has no quantifier scope — so it cannot round-trip what we must. Use its nesting tests and its "non-veridical" warning as neighbors. |
| **Babel tax** | The N×N mapping problem: N systems need N² pair-wise translations. A pivot needs only 2N (each system in, each system out). | This is *why* the fifteen roles are closed. An open role list re-opens the Babel tax. |
| **Davidson / neo-Davidsonian event semantics** | Davidson (1967): "Jones buttered the toast in the bathroom at midnight" is **one event** with modifiers, not five facts. Neo-Davidsonians write `∃e. GIVE(e) ∧ AGENT(e, Ava) ∧ THEME(e, book)`. | **A synapse row *is* that `e`.** A `synapse_participant` row is one conjunct. The wheel is the neo-Davidsonian formula drawn as a diagram. What event semantics does *not* give you: a closed role inventory, a typed nest join, a LEGAL_GAP, or a compiler. |
| **Dowty's proto-roles** | An argument's role is a *cluster* of entailments (proto-agent: volition, causation, sentience; proto-patient: change of state, affectedness). No argument is purely one or the other. | The honest description of why the fifteen are fuzzy at the edges. PropBank's ARG0/ARG1 inherit this. **Do not** let proto-role gradience reopen the role list — the fifteen are a *freeze*, not a proof (see "Why the fifteen are closed" below). |
| **DRT / SDRT / MRS** | Discourse Representation Theory, Segmented DRT, Minimal Recursion Semantics — compositional logic frameworks. | Skipped. *"We needed a 3NF document ledger a small team can query, not a full proof-theoretic semantics."* Heavier than the job. |
| **FrameNet** | A lexicon of **situation frames** (`Apply_heat`, `Commerce_buy`) with frame-specific elements (Cook, Food, Seller, Buyer). Frames attach to nouns and adjectives, not only verbs. | Useful as *grounding* (optional dictionary lookup). **Frame elements are NOT role codes** — `seller` maps onto AGENT, `Cook` onto AGENT. Frame labels never become extra `role_code` values. |
| **Levin verb classes** | Beth Levin's classification of verbs by their syntactic behaviour. VerbNet is built on it. | A lookup table, not a ledger row. |
| **MRS** | see DRT above. | Skipped. |
| **OntoNotes** | The corpus many SRL systems train on. | A benchmark neighbor; not a ship gate. |
| **OpenIE** | Open Information Extraction — emits relation triples from almost any sentence with little or no frame inventory (Banko/Etzioni, ReVerb, Stanford OpenIE). | **Recall hint only, never commit.** Its failure mode: the event is not first-class, so *noon*, *not*, and *Bob said* have nowhere honest to sit; every extract mints a new relation string; loading the set **promotes reported speech** unless you add a second system. SGF exists because that smash is cheap and wrong for anything you query later. |
| **PropBank** | Annotates a verb *instance* with a roleset (coarse sense) and numbered arguments: `ARG0` (proto-agent), `ARG1` (proto-patient), `ARG2+` (roleset-specific), `ARGM-TMP/LOC/MNR` (adjunct pool). | **Fold the numbered soup into the one closed fifteen.** You may align PropBank as an *import*; you must not store `ARG0` beside `AGENT` as a second official inventory. `ARG2+` changes meaning per verb — that is the defect we refuse. |
| **RST** (Rhetorical Structure Theory) | A discourse tree — relations like *Elaboration*, *Contrast*, *Evidence* between spans. | **Do not persist an RST tree as IR** (errata #14). SQL wins; trees are working notes or projections. |
| **Schema.org** | A web vocabulary of entity types and properties. | An entity/type graph — belongs in **grounding**, not the claim ledger. |
| **SRL** (Semantic Role Labeling) | The shared NLP *task*: tag spans with role labels and publish F1. | **We are not an SRL leaderboard.** High F1 on ARG0 does not prove "reported ≠ fact" or "unbound *he* is a gap." A score is not a document compile. |
| **TypeDB / TypeQL** | A typed graph database whose n-ary relations naturally support role-bound participants. | Can implement the pattern. Source/stance/authority/projection still need explicit structures — the relation type alone does not carry them. |
| **UCCA** | Universal Conceptual Cognitive Annotation — scene-graph style annotation. | Another annotation style; out of scope. |
| **VerbNet** | Verb classes (Levin-style) plus typical syntactic frames. | A lexicon, optional neighbor to Synapedia. Not a row in `synapse`. |
| **Wikidata** | A public entity and type graph. | Grounding only — optional Synapedia lookup. Never the claim ledger. |

### Terms specific to this document's argument that a coder will trip on

| Term | What it means |
|---|---|
| **Anchor key** | The document-scoped, phrase-scoped key that carries a fused phrase's binding across the burst boundary. `fused_phrase_id → anchor_entity`. The architecture, as distinct from "show both," which is the prompt convenience riding on it. |
| **Anti-oracle** | A fixture whose correct answer is *I don't know*. A pipeline that produces an answer has failed — not succeeded. Law 14. |
| **Burst contract** | The five-field structure downstream receives after bursting: `claim_text`, `fused_phrase`, `anchor_entity`, `relation_type`, `modifier_ordinals` (+ stance). |
| **C15** | The four-condition test for when to open a group. **Name all four or don't open it.** |
| **Candidate set** | A set of possible referents the pipeline cannot rank — emitted when a mention is genuinely ambiguous. |
| **Declared lossy** | A projection or upstream cut that *names what it dropped* (Law 12). Undeclared loss is a defect. |
| **Python counts; the LLM reads (L3)** | Python does mechanical work — segmentation, offsets, validation, SQL — and reports structure as *evidence*. The LLM answers every question that requires knowing the language. "Deterministic first" means deterministic first, not deterministic final; nothing language-shaped is a Python decision. |
| **Fused phrase modifier** | A modifier carried on a noun phrase rather than burst into its own claim. "Red" in "the red book." |
| **Hesitation** | The discipline of *not* writing a row when the source left it open (H1–H13 in `compiler-hesitation.md`). An uncompiled clause is a skip receipt, not a quiet success. |
| **Legal gap** | See **LEGAL_GAP** above. |
| **L8** | The law banning hardcoded language knowledge — word lists, `if/elif` decision chains, English-only fallbacks. "No word decides this." |
| **L9** | The law mandating language neutrality — no silent English fallback; provenance tier on every predication. |
| **Minting** | Creating a new entity or term row when nothing in the dictionaries matched. Distinct from *grounding* (finding an existing sense). |
| **GROUNDING** | The optional step that takes a node's provisional canonical ID and searches the dictionaries for it. Public (Synapedia, read-only) → prepared private → growing private → mint. **Assignment of a provisional ID is mandatory; grounding is not**, and it is upgrade-only: a hit raises the namespace, a miss changes nothing. |
| **Synapedia** | The public dictionary: a mash-up of WordNet (ordinary words and senses), Wikipedia (famous entities), and Wiktionary (variants), **~7.4 million terms**. Read-only. **It does not grow from corpus experience** — an unknown term is minted into the private dictionary instead. |
| **Private dictionary** | The growing side: document- and corpus-scoped names (non-famous people, places, unique things) and product catalog items (SKUs). **Appended to dynamically**; business/industry/catalog scopes are prepared in advance and never auto-appended. |
| **Path status** | Four values that must never be crushed together: `unfinished` (opened, could close), `unbounded` (designed not to close), `complete`, and `LEGAL_GAP`. |
| **Provisional** | The mandatory default namespace for a canonical ID before dictionary lookup upgrades it. Provisional IDs are *not optional*. |
| **Skip receipt** | A record that a clause was deliberately not compiled — as opposed to silently dropped. |
| **Specified-unbuilt** | A design that exists in the document but not in the code. Stays red or labelled; never quietly promoted to "done." |
| **Spoke** | One participant attachment on a synapse: a row in `synapse_participant` naming a role and pointing at a participant node. |
| **Synthetic fixture** | A test case whose actors appear nowhere in the code (a town council, a plant, a water tower). Guarantees a fix cannot have been fitted to the fixture. |
| **T1–T12** | The conformance tests. T2 is "reported ≠ fact"; T12 is "unbound *he* is a gap, not a bound referent." |
| **Wheel** | see above. |
