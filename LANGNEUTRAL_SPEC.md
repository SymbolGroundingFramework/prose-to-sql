# LANGNEUTRAL_SPEC.md — prose(A) → UMS → prose(B)

> **PURGE NOTE (2026-10-31, owner-approved; errata #21):** the gen-1 lane is retired. `code\`, `legacy_code\`, `docs\plans\`, `docs\research\`, `docs\specs\`, `docs\history\` (except `canon-pivot.md`), `docs\PIPELINE_ETL_MAP.md`, and all but `torture_pathologies.txt` under `test_files\` exist in **git history only** (`git show 3eaa3ca:<path>`; safety bundle `C:\sgf_backup\sgf_before_purge_20261031.bundle`). References below to those paths are historical records, not live instructions. **Live lane = `ums\` · work plan = `ums\TODO.md` · spec = `big_picture_docs\PIPELINE.md`.** Its gen-1 regression instrument (`code\tests\check_langneutral.py`) is git history; re-derive under `ums\` when multilingual work resumes.

**Status:** PLAN OF RECORD, 2026-10-20. Owner directive: the pipeline must stop
assuming English, parameterize **lang A (source)** and **lang B (target)**, and
treat Koine → Khmer as one instance rather than the design case.
**Companion:** `docs/research/interlingua_translation.md` (the research thread;
its §"Implementation plan" is the WP list this spec re-sequences). Where the two
disagree, this file wins on *our* code; the thread wins on *why*.
**Does not touch:** the demo lane (`DEMO_SAFETY_PLAN.md`) or the English
reconstruction lane, which stays green and becomes the regression test.

---

## 0. In one paragraph

Today the system is a **language-A compiler with a language-A renderer**. The
target is a **language-A compiler with a language-B renderer**, where the UMS
ledger is the only thing that crosses between them. That single sentence
implies two modes (`reconstruct` A→A, unchanged; `translate` A→B, new) and three
seams that must stop leaking into each other: **evidence** (what the source's
own form licenses), **interpretation** (the ledger), **realization** (prose in B).
Neutrality is an architectural property of those seams — not a claim that every
language is equally supported, and not a promise that no English appears in the
codebase.

---

## 1. What "language-neutral" must mean — five testable claims

The word is too vague to build against, so it is defined as five assertions that
a test can fail:

| # | Claim | Fails today because |
|---|---|---|
| **N1** | No English in the *decision* path: English may appear in prompts as instruction, never as the meaning model or an identity key | `canonical_id` grammar is `{lang}.{lemma}.{gloss}` with English glosses doing double duty as identity; rehydrator splices source strings |
| **N2** | The IR carries no target-language surface as *content*; surfaces are evidence with provenance | `must_render` verbatim list is a render contract built from source surfaces |
| **N3** | Extraction accepts a language with no UD parser, and says so | `get_nlp()` silently falls back to a blank `en` pipeline |
| **N4** | Realization accepts any B with a declared capability contract | there is no B lane at all; rehydration renders A only |
| **N5** | Acceptance is **ledger equivalence**, not surface overlap | stage 11 requires A's participant surfaces to appear in the output |

The order matters: **N5 before N1.** Until acceptance stops measuring English
surfaces, any neutrality change is unverifiable — the old metric will keep
rewarding source-faithful output and punish a correct B rendering.

---

## 2. Measured baseline — where the coupling actually is

`py -3.12 code\tests\check_langneutral.py` (regression-guarded; baseline file
`code/tests/langneutral_baseline.json`):

| Category | Sev | Count | Meaning |
|---|---|---|---|
| `single_lang_config` | HARD | **13** | `SGF_LANG` is one setting for source *and* output |
| `lang_truncation` | HARD | **3** | `[:2]` mangles `grc`, `km`, `zh-Hant` |
| `english_default` | HARD | **6** | `or "en"` / `en_core_web_sm` outside `language.py` |
| `parser_coupling` | HARD | **109** | `import spacy` + `.dep_` reads: extraction *requires* a parse |
| `reconstruct_contract` | HARD | **37** | `VERBATIM` / `must_render` in the render path |
| `surface_acceptance` | HARD | **7** | evaluator compares source surfaces |
| `english_prompt_text` | SOFT | 120 | allowed (instructions may be English) — review only |
| | | **HARD 175** | |

Not all 175 are defects — the 109 parser reads are *legitimate* for tier-B
languages and must survive as the evidence lane. What is a defect is that they
are **mandatory**. The refactor therefore shrinks `parser_coupling` by making
reads conditional, not by deleting them.

---

## 3. The architecture: three seams and one config object

```text
        A prose
           │
   ┌───────▼────────┐   seam 1: EVIDENCE (replaceable)
   │ EvidenceProvider│  spaCy │ Stanza │ treebank │ imported annotation │ none
   └───────┬────────┘
           │  evidence + capability report (never "the meaning")
   ┌───────▼────────┐   seam 2: INTERPRETATION (the project's asset)
   │      UMS       │  ledger: predications, 15 roles, dims, stance, joins,
   │   (SQLite)     │         groups, gaps, concept refs, provenance tier
   └───────┬────────┘
           │  complete export (WP7) — no silent drops
   ┌───────▼────────┐   seam 3: REALIZATION (replaceable)
   │  Realizer(B)   │  reconstruct(A→A) │ translate(A→B)
   └───────┬────────┘
           │
        B prose  ──► back-translation ──► ledger equivalence check
```

### 3.1 Configuration (WP1)

```python
@dataclass(frozen=True)
class LanguageConfig:
    source_lang: str            # BCP-47-ish, NOT truncated: "grc", "km", "zh-Hant"
    target_lang: str            # "km"; equals source_lang in reconstruct mode
    mode: str                   # "reconstruct" | "translate"
    evidence: tuple[str, ...]   # ("spacy","stanza") | ("treebank",) | () = LLM-only
    capabilities: dict[str, CapabilityReport]   # measured, not assumed
```

`SGF_LANG` is replaced by `SGF_SOURCE_LANG` + `SGF_TARGET_LANG` + `SGF_MODE`,
with a compatibility shim that maps the old variable onto *both* (so existing
runs and tests keep working). Truncation goes: full codes are stored and only
the *model lookup* is allowed to normalize.

### 3.2 Evidence providers (WP2, WP5)

```python
class EvidenceProvider(Protocol):
    def capabilities(self, language: str) -> CapabilityReport: ...
    def analyze(self, text: str, language: str) -> EvidenceBundle: ...
```

Rules: lazy import · no mandatory model download · no English fallback (a
missing model is a **declared gap**, not a silent `spacy.blank("en")`) ·
record model+version+capabilities · conflicting evidence is preserved, not
averaged · **provider output is evidence, not authority** (the interpreter still
decides, and still may answer UNRESOLVED).

### 3.3 Provenance tier — the addition this spec makes to the research plan

The thread's WP4 makes the LLM the extraction backbone for languages without
parsers. That is correct engineering, but it quietly breaks the project's L3
guarantee ("deterministic first; the model proposes, Python validates"). Deleting
that guarantee to gain coverage would trade one dishonesty for another.

**Resolution:** every predication records **how it was obtained**.

| Tier | Meaning | What validation may claim |
|---|---|---|
| `imported` | annotated corpus (treebank, MorphGNT) | strongest: syntax is witnessed |
| `parsed` | parser output (spaCy/Stanza) | syntax witnessed by a model, not a human annotation |
| `adjudicated` | deterministic rules + validated LLM proposal | role assignment witnessed by two independent mechanisms |
| `inferred` | LLM-only interpretation | **no syntactic witness** — must be reported as such |

The run manifest carries the per-predication mix. Evaluation, gap reports and
any downstream consumer can then distinguish "we parsed this" from "we inferred
this". A translation built on `inferred` predications is still legal output — it
is just never allowed to *present itself* as parsed. This is L6 applied to
provenance instead of to holes.

### 3.4 Capability tiers (what we are allowed to promise)

| Tier | Language has | Pipeline behaviour |
|---|---|---|
| **A** annotated | treebank / imported morphosyntax | full evidence lane |
| **B** parsed | trained UD parser + morph | full evidence lane, `parsed` |
| **C** segmented | tokenizer/segmenter only | word boundaries only; syntax = `inferred` |
| **D** none | neither | LLM-only; everything `inferred`; small inputs |

Stated per language in the manifest. **Never claim above tier.** "Accepting a
language code" is explicitly not support (the thread's non-goal #1).

### 3.5 The IR contract (WP3, WP7)

What crosses the boundary: predications, hub + dimensions, 15 roles, stance,
joins/groups, gaps, concept refs, provenance tier. What does **not**: source
surfaces as render input, English glosses as identity, whole original prose
(it stays in the DB as evidence and must not be an alternate route around the
pivot — strict-pivot mode).

Complete export is mandatory before a realizer exists (WP7), because a realizer
built on an export that silently drops group members or unmapped links will be
debugged forever against the wrong input. Export reports coverage:
`{objects_exported, objects_rejected, reasons[]}`.

### 3.6 Identity is the predication number (WP3, 2026-10-20)

**The predicate of the boundary is `predication_no`**: a 1-based ordinal in
document order, contiguous, assigned by Python. Character offsets are a
*display* attribute (highlighting), never identity, never a join key, never an
output the model is asked for.

Why this belongs in the language-neutral spec, not just in code: offsets are the
one field whose correctness depends on the exact byte sequence of one edition in
one encoding — the least portable thing in the system — and a model asked to
count characters gives confident wrong answers (measured: six correct surfaces,
six wrong spans). An ordinal is identical across editions, encodings and
normalizations. So the boundary carries ordinals plus verbatim surfaces; the
consumer re-derives offsets if it needs them.

Consequence for the pipeline: **any stage that emits predications must emit
`predication_no`** — a stage that cannot number them has not segmented the text
(stage 03.5 does the bursting and proves the partition, declaring every gap with
its text; stage 03.6 maps island / sequence / set / nesting between them, and
refuses claims it cannot justify, such as a "sequence" spanning the whole
document).

---

## 4. Two realization contracts, never one flag

| | `reconstruct` (A→A) | `translate` (A→B) |
|---|---|---|
| Obligation | reproduce source surfaces verbatim where the ledger stores them | realize every semantic slot, or declare a gap |
| `must_render` | source strings (unchanged) | **semantic slots**, not strings |
| Failure mode | ungrammatical but faithful | fluent but unfaithful |
| Guard | existing round-trip on A | back-translation → ledger equivalence |
| Status | **frozen, green, regression lane** | to build |

**The trap to avoid:** deleting the verbatim contract without a replacement. That
contract is what stopped the renderer smoothing away meaning; removing it makes
the pipeline fluent and wrong. The replacement is not "no contract" — it is a
**semantic** contract: every stored slot must have a target realization, and the
back-translation must recover it, or the run records a declared gap.

Khmer specifics that must be *policy inputs*, not hard-coded: no inter-word
spaces (segmentation), aspect/modality particles (aspect is not tense),
register (Pali-Sanskrit religious layer vs colloquial), and the adversative
`ត្រូវ` passive — all belong in the target **policy object**, decided once per
project, never in code branches.

---

## 5. Evaluation redesign (WP9, N5)

Three independent axes, reported separately — never collapsed into one score:

1. **Structural validity** — schema/validation H1–H13. Unchanged.
2. **Interpretation adequacy** — `semantic_adequacy.py` extended: does the ledger
   distinguish sentences that mean differently *in A*? (already 15/15).
3. **Target fidelity** — back-translate B→ledger and compare to A→ledger on
   roles, participants, dims, stance, nesting. Report per-predication
   equivalence with the provenance tier attached.

Surface metrics (`participant_surfaces`, token overlap) survive **only** in the
`reconstruct` lane. In `translate` they must be disabled at the code level, not
merely ignored — otherwise a future run re-enables them and "fails" a correct
translation.

---

## 6. Work packages, re-sequenced by risk

The thread's order is WP0→WP11. This is the same work, re-ordered so the
architecture is proven on the *cheapest* seam first and the expensive one
(LLM-first extraction) is not a prerequisite for demonstrating value.

| Phase | Packages | Deliverable | Acceptance |
|---|---|---|---|
| **P0 — honest baseline** | WP0, WP1 | this audit + `LanguageConfig` + modes; `SGF_LANG` shim | English lane **still 5/5 PASS**; audit HARD count does not rise; `--lang es` unchanged |
| **P1 — the pivot proves itself** | WP7, WP8 | complete export + `translate` lane, driven by a *frozen English ledger* → Khmer | Experiment A: one reviewed ledger renders to Khmer that a Khmer reader accepts; export coverage = 100% or explicit rejections |
| **P2 — acceptance stops lying** | WP9, WP6 | ledger-equivalence evaluator; language-neutral concept identity | a deliberately corrupted B rendering **fails** the check; a correct paraphrase **passes** |
| **P3 — evidence becomes optional** | WP2, WP5 | provider protocol, capability probe, parser-independent ingestion | pipeline compiles with spaCy and Stanza both unavailable (tier D) |
| **P4 — extraction goes LLM-first** | WP4 | LLM-first extraction with provenance tiers | same fixture, tier-D run produces `inferred`-tagged UMS; no empty-success on non-empty input |
| **P5 — Koine** | WP4 config + annotated import | Koine front end (treebank/annotation where available) | Koine fixture compiles at declared tier |

Rationale for **P1 before P3/P4**: the realizer is where translation value
appears, it needs no new linguistic machinery, and a frozen English ledger is a
*controlled* input — if Khmer rendering fails there, the failure is in the
realizer, not in the extraction. The thread says the same thing ("Experiment A
first"); this spec just refuses to let the extraction rewrite block it.

**P2 is not optional bookkeeping.** Without it, every later phase produces
output nobody can grade.

### Built so far (2026-10-20)

| Piece | File | State |
|---|---|---|
| provider contract + tier/provenance vocabulary + honest capability probe | `code/evidence.py` | built; `grc` → tier D, no English fallback |
| tier-A provider (imported CoNLL-U annotation) | `code/evidence_conllu.py` | built; 100% alignment on the format fixture |
| tier-D provider (LLM inference + exact-span validation + receipts) | `code/evidence_llm.py` | built; rejects fabricated spans, exits 2 on empty success |
| acceptance tests (52 checks) | `code/tests/test_evidence.py` | green |
| spec | `docs/specs/Evidence_Providers.md` | current |

Not built, and not claimed: the `predication_extract --evidence` wiring (P3), a
real Koine export, and any measurement of LLM extraction *quality* (the
validator proves claims are anchored, not that they are right).

---

## 7. Non-goals (binding)

- No claim of "any language" from accepting a language code.
- No mandatory English pivot. English may be *one optional* route for
  comparison, never the architecture.
- No lossy claim from schema validity alone.
- No Koine-Khmer-only code paths; if it is worth building it is a config.
- No wholesale replacement of the working English pipeline.
- No deleting the `reconstruct` contract to make `translate` simpler.
- No LLM allowed to write SQL, mint IDs, or fabricate a participant the source
  did not license (unchanged L3/L6).

---

## 8. What changes in *our* files (not the thread's abstract repo)

| File | Change | Phase |
|---|---|---|
| `code/language.py` | `resolve_model` → `LanguageConfig`; drop `[:2]`; no `en` fallback | P0 |
| `code/run_pipeline.py` | `--source-lang/--target-lang/--mode`; propagate both; manifest fields | P0 |
| `code/rehydrator.py` | split `build_claim_plan` (export) from rendering; `mode` dispatch; verbatim contract only in `reconstruct` | P1 |
| `code/round_trip_evaluator.py` | mode-aware; surface checks disabled in `translate`; ledger-equivalence axis | P2 |
| `code/tests/check_langneutral.py` | **built** — baseline guard | P0 |
| `code/canonical_ground.py` | concept key decoupled from English gloss (new column, additive migration) | P2 |
| `code/predication_extract.py` | evidence reads behind capability check; provenance tier emitted | P3/P4 |
| `code/tests/` | one test per acceptance line above | each |

**Schema:** additive only. `provenance_tier` on `predicate_occurrence` and
`synapse`; `concept_key` on `term` (nullable, backfilled). No destructive
migration; `init_db.py --db` already does additive migration.

---

## 9. First slice (this is what to do next)

**P0, time-boxed to one round:**

1. `LanguageConfig` + dual env propagation + full language codes (no `[:2]`).
2. Missing-model behaviour becomes a declared capability gap (tier C/D), not
   `spacy.blank("en")`.
3. Manifest records `source_lang`, `target_lang`, `mode`, per-language capability
   report, provenance-tier counts.
4. Wire `check_langneutral.py --check` into the end-of-round sweep.

**Acceptance:** English sweep still 5/5 with graph 1.0; `--lang es` unchanged;
audit HARD count ≤ baseline (175) and `english_default` = 0; a `--source-lang
grc` run fails *honestly* (tier D declared, not an English fallback).

That last line is the real test of the whole idea: **the system must be able to
say "I cannot parse this" without lying.**
