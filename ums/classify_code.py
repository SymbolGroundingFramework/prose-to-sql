"""Classify the 83 code files against the 16 scripts the spec names.

The spec says "Fifteen scripts total, plus the orchestrator. That is the whole build.
Anything not on this list is not part of the pipeline." The directory holds 83 .py files.
This measures the gap: how many are pipeline scripts, how many are tests, and how many are
something the spec did not authorize.

Usage:  py classify_code.py
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CODE = ROOT / "code"

# The 16 scripts named in PIPELINE.md's script list, mapped to the files that implement them.
SPEC_SCRIPTS = {
    "01  schema": "init_db.py",
    "01.5 normalize": None,
    "02  ingest": "ingest_document.py",
    "02.5 defluff": "defluffer.py",
    "03  alias_map": "entity_alias_map.py",
    "03.5 reference_resolve": "reference_resolver.py",
    "04  burst": "predication_extract.py",
    "05  compose": "composition_builder.py",
    "06  synapses": "synapse_builder.py",
    "07  validate": "validate_pipeline.py",
    "08  materialize": "materialize_sqlite.py",
    "08.5 canonical_ground": "canonical_ground.py",
    "09  inspect": "inspect_corpus.py",
    "10  rehydrate": "grammar_llm.py",
    "13  relation_map": "relation_mapper.py",
    "RT  round_trip": "round_trip_evaluator.py",
    "orchestrator": "run_pipeline.py",
}


def main() -> int:
    files = sorted(p.name for p in CODE.glob("*.py"))
    spec_files = {v for v in SPEC_SCRIPTS.values() if v}
    tests = [f for f in files if f.startswith("test_")]
    hunts = [f for f in files if f.startswith("_hunt") or f.startswith("_probe") or f.startswith("_measure")]
    patches = [f for f in files if f.startswith("_patch") or "patch" in f.lower()]
    rest = [f for f in files if f not in spec_files and f not in tests and f not in hunts and f not in patches]

    print(f"  code directory: {CODE}")
    print(f"  total .py files: {len(files)}\n")

    print("  --- the spec's script list, and its implementation ---")
    present = 0
    for name, impl in SPEC_SCRIPTS.items():
        if impl and (CODE / impl).exists():
            print(f"    OK      {name:<24} {impl}")
            present += 1
        elif impl:
            print(f"    MISSING {name:<24} {impl}")
        else:
            print(f"    MISSING {name:<24} (no implementation found)")
    print(f"    ({present}/{len(SPEC_SCRIPTS)} spec scripts have an implementation)\n")

    print(f"  --- the rest of the directory ---")
    print(f"    test files      : {len(tests)}")
    print(f"    hunt/probe/measure: {len(hunts)}")
    print(f"    patch scripts   : {len(patches)}")
    print(f"    uncategorized   : {len(rest)}\n")

    print("  --- uncategorized files (not spec scripts, not tests) ---")
    for f in rest:
        size = (CODE / f).stat().st_size
        print(f"    {f:<42} {size:>9,}b")
    return 0


if __name__ == "__main__":
    sys.exit(main())
