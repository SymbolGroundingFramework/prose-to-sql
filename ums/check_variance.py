"""Repeated-run variance measurement — item 14 phase 1 (PIPELINE.md line 2225, 2248).

The spec's own prescription: measure the MODEL's variance separately from stage
correctness, by re-running each flaky stage against the previous stage's FROZEN
artifact — never mutating the ledger. Every case runs with --dry-run, so the DB is
untouched and the input is whatever the current artifacts are: what varies between
iterations is the LLM call alone.

Known spec facts this instrument exists to re-verify locally: "one run in six returned
zero claims from correct input" and "an empty 200 OK is a real outcome" — variance is
measured, not suspected.

Usage:
    py check_variance.py            # 3 iterations over the flaky cases (~8 min)
    py check_variance.py -n 6       # spec-scale: 6 runs per case
    py check_variance.py --only 04  # substring filter on the case label

Exit codes measured per iteration: 0 pass · 1 execution error · 3 gate.
The tool itself always exits 0 — it reports, it does not judge.
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable

# (script, document_id, label) — the pairs that actually gated in the 2026-10-29 raw
# run, all of which accept --dry-run and read frozen upstream artifacts.
CASES = [
    ("entity_alias_map.py",    "DOC_8bbc4b6f7abb4f35", "03 FX4"),
    ("predication_extract.py", "DOC_f8d23fba24664f08", "04 FX2"),
    ("predication_extract.py", "DOC_db29f87eca344075", "04 FX3"),
    ("synapse_builder.py",     "DOC_bcea796bedaa4594", "06 FX8"),
    ("relation_map.py",        "DOC_f57a227bab524e04", "13 FX7"),
    ("relation_map.py",        "DOC_5fc972a42a224559", "13 FX2b"),
]


def _safe(text: str) -> str:
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(enc, "replace").decode(enc, "replace")


def run_once(script: str, doc_id: str) -> tuple[int, str]:
    proc = subprocess.run(
        [PY, script, "--document", doc_id, "--dry-run"],
        cwd=str(HERE), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=600)
    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    # the first violation line is the diagnosis; keep it with the exit code
    detail = ""
    for line in out.splitlines():
        if "VIOLATIONS" in line or "REFUSED" in line or "ERROR:" in line:
            detail = line.strip()[:120]
            break
    return proc.returncode, detail


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-n", type=int, default=3, help="iterations per case (default 3)")
    ap.add_argument("--only", default=None, help="substring filter on case label")
    args = ap.parse_args()

    cases = [c for c in CASES if not args.only or args.only in c[2]]
    if not cases:
        print(_safe(f"  ERROR: no case matches {args.only!r}"))
        return 2

    print(f"  variance measurement: {len(cases)} cases x {args.n} runs "
          f"(dry-run: ledger untouched)")
    results: dict[str, list[tuple[int, str]]] = {}
    t0 = time.time()
    for script, doc_id, label in cases:
        results[label] = []
        for i in range(1, args.n + 1):
            code, detail = run_once(script, doc_id)
            results[label].append((code, detail))
            mark = {0: "ok", 1: "err", 3: "GATE"}.get(code, f"exit{code}")
            print(f"    {label:<9} run {i}/{args.n}: {mark}"
                  + (f"  ({detail})" if detail else ""), flush=True)

    print(f"\n  --- summary ({time.time() - t0:.0f}s) ---")
    unstable = 0
    for label, runs in results.items():
        codes = [c for c, _ in runs]
        n_pass = codes.count(0)
        status = "stable" if n_pass == len(codes) else (
            "NEVER" if n_pass == 0 else "FLAKY")
        if n_pass != len(codes):
            unstable += 1
        print(f"    {label:<9} {n_pass}/{len(codes)} pass  {status}  codes={codes}")
    print(f"\n    unstable cases: {unstable}/{len(cases)}")
    print("    RESULT: measurement recorded (exit 0 — this tool reports, not judges)")
    return 0


if __name__ == "__main__":
    sys.exit(main())