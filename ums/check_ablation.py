"""Ablation proof: does rehydration CONCATENATE stored_text, or RENDER from the ledger?

Produces three texts for one document:

  A  the real stage-10 path   — full ledger (stored_text present) -> one LLM call
  B  structure-only           — identical ledger, every stored_text BLANKED -> one LLM call
  C  the "glue" baseline       — naive concatenation of the stored spans in claim order,
                                 deduped within a sentence group. This is EXACTLY what
                                 "store snippets + sequence number, reassemble" would
                                 produce, written out so it can be compared, not imagined.

Python never assembles prose in the real path (rehydrate.py joins the MODEL's sentence
blocks with blank lines; stored_text enters only as a prompt fact). This script measures
whether the model's output BEHAVES like gluing:

  - ledger-surface recall (entity labels + NP surfaces from the spokes — the same probe
    class round_trip.py uses) for A, B and C;
  - similarity of A and of B to C. If A ~= C the model is copying spans; if A >> C and B
    stays coherent with high recall, structure carries the meaning and stored_text is a
    safety net, not a script.

Two LLM calls (A and B); C is computed. Exit 0 on a complete measurement.
Usage: py check_ablation.py [--document DOC_...] [--db path]
"""
import argparse
import copy
import difflib
import json
import sqlite3
import sys
from pathlib import Path

import rehydrate  # the stage under test — same load/prompt/LLM helpers, nothing reimplemented

HERE = Path(__file__).resolve().parent
OUT_DIR = HERE / "out"

# Raw ids and gap markers are addresses, not surfaces — never probe for them.
_ID_PREFIXES = ("ENT_", "NP_", "S_", "P_", "FP_", "G_")
_SKIP = {"", "?", "-", "LEGAL_GAP", "None", "none"}


def _safe(text: str) -> str:
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(enc, "replace").decode(enc, "replace")


def surfaces(ledger: dict) -> list[str]:
    """Every participant surface the ledger can name, from the spokes strings.

    Language-neutral: the value after the first ':' in each spoke entry is a stored NP
    surface or entity label (COALESCE in rehydrate's SQL); ids and gap markers are skipped.
    This is the same probe class the round-trip evaluator uses for participant_loss.
    """
    found: list[str] = []
    for s in ledger["sentences"]:
        for c in s["claims"]:
            # spokes format (rehydrate's group_concat): 'ROLE:surface (prep:in) | ROLE:...'
            for entry in (c.get("spokes") or "").split(" | "):
                entry = entry.strip()
                if ":" not in entry:
                    continue
                val = entry.split(":", 1)[1].strip()
                if " (prep:" in val:          # annotation, not part of the surface
                    val = val.split(" (prep:", 1)[0].strip()
                if val in _SKIP or val.startswith(_ID_PREFIXES):
                    continue
                found.append(val)
    return sorted(set(found), key=len, reverse=True)


def recall(probes: list[str], text: str) -> tuple[int, int, list[str]]:
    hay = text.casefold()
    missing = [p for p in probes if p.casefold() not in hay]
    return len(probes) - len(missing), len(probes), missing


def render(ledger: dict) -> str:
    """One stage-10 call: build_prompt -> call_llm -> join the model's sentence blocks."""
    resp, err = rehydrate.call_llm(rehydrate.build_prompt(ledger))
    if err:
        raise RuntimeError(f"LLM call failed: {err}")
    out = rehydrate._extract_json(resp)
    parts = [s.get("text", "").strip()
             for s in (out.get("sentences") or []) if s.get("text", "").strip()]
    return "\n\n".join(parts) + "\n"


def glue_baseline(ledger: dict) -> str:
    """Text C: what snippet-reassembly would output — stored spans in claim order."""
    paras = []
    for s in ledger["sentences"]:
        seen: list[str] = []
        for c in s["claims"]:
            t = (c.get("stored_text") or "").strip()
            if t and t not in seen:      # several claims share one span; glue would dedupe
                seen.append(t)
        if seen:
            paras.append(" ".join(seen))
    return "\n\n".join(paras) + "\n"


def ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.casefold(), b.casefold()).ratio()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--document", default="DOC_8f1a150ab0034f8d")  # FX5 by default
    ap.add_argument("--db", default=str(rehydrate.DB))
    args = ap.parse_args()

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    ledger = rehydrate.load_ledger(conn, args.document)
    conn.close()
    if not ledger or not ledger.get("sentences"):
        print(_safe(f"  ERROR: no ledger for {args.document}"))
        return 2

    probes = surfaces(ledger)
    slug = rehydrate._slug(ledger["name"])
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    print(f"  document : {ledger['name']} ({args.document})")
    print(f"  claims   : {ledger['total']}   participant-surface probes: {len(probes)}")

    text_c = glue_baseline(ledger)
    print("\n  --- A: real stage-10 path (stored_text present) ---")
    text_a = render(ledger)
    print("  --- B: structure-only (stored_text blanked) ---")
    ledger_b = copy.deepcopy(ledger)
    n_blanked = 0
    for s in ledger_b["sentences"]:
        for c in s["claims"]:
            if c.get("stored_text"):
                n_blanked += 1
            c["stored_text"] = ""
    text_b = render(ledger_b)
    print(f"  blanked {n_blanked} stored_text fields for B")

    for name, text in (("A", text_a), ("B", text_b), ("C", text_c)):
        hit, tot, missing = recall(probes, text)
        (OUT_DIR / f"ablate_{slug}_{name}.txt").write_text(text, encoding="utf-8")
        print(f"\n  text {name} ({len(text):,} chars): surface recall "
              f"{hit}/{tot}" + (f"  missing={missing}" if missing else "  (all surfaces)"))
        print(f"    similarity to glue-baseline C: {ratio(text, text_c):.3f}")

    sim_ab = ratio(text_a, text_b)
    print(f"\n  A vs B similarity: {sim_ab:.3f}")
    print(f"  artifacts: ablate_{slug}_A.txt / _B.txt / _C.txt in ums/out/")
    print("\n  READ: if A and B both differ strongly from C while B (no stored_text at all)")
    print("  stays coherent, the prose is rendered from the ledger structure — not glued.")
    return 0


if __name__ == "__main__":
    sys.exit(main())