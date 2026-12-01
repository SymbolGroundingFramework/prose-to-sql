"""run_pipeline — the orchestrator. Invokes the steps in order; not a transformation.

PIPELINE.md: "One orchestrator. run_pipeline invokes the steps in order and records each
exit code and timing. Its argument order IS the step order. It is not a transformation and
does not count as a step."

Exit discipline (line 1184): 0 continue · 1/2 stop (execution error) · 3 stop (validation
gated) · 4 CONTINUE — critical loss is a finding, the product working; recorded in the
manifest, never suppressed.

Per document: normalize(input fixture -> normalized) when needed is a PRE-step done once by
the operator (the fixtures dir holds normalized copies for FX2/FX2b); then stages
02 -> 02.5 -> 03 -> 03.5 -> 04 -> 05 -> 06 -> 07 -> 08 -> 08.5 -> 09 -> 10 -> 13 -> RT.
01 (schema) runs once for the database.

Writes out/run_manifest.json: per stage, argv, exit code, seconds, plus the RT composites.

Usage:
    py run_pipeline.py                 # all documents, all stages
    py run_pipeline.py --through 04    # stop after a stage (spec's arg-order-is-step-order)
"""
import argparse
import json
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable

# the stage order — arg order IS step order (spec)
STAGES = [
    ("02", "ingest_document.py", True),
    ("02.5", "defluffer.py", True),
    ("03", "entity_alias_map.py", True),
    ("03.5", "reference_resolve.py", True),
    ("04", "predication_extract.py", True),
    ("05", "compose.py", True),
    ("06", "synapse_builder.py", True),
    ("07", "validate_pipeline.py", True),
    ("08", "materialize_sqlite.py", True),
    ("08.5", "canonical_ground.py", True),
    ("09", "inspect_corpus.py", True),
    ("10", "rehydrate.py", True),
    ("13", "relation_map.py", True),
    ("RT", "round_trip.py", True),
]


def _write_manifest(manifest: dict) -> None:
    """Write the run manifest, keeping ONE generation of history.

    Every orchestrator invocation overwrites run_manifest.json — and a --documents test
    run erased the only copy of FX4's stage-03.5 error tail before it could be read
    (measured 2026-10-29). The previous run stays reachable as run_manifest.prev.json.
    """
    path = HERE / "out" / "run_manifest.json"
    # A fresh checkout has no out/ — .gitignore excludes it, so git never carries the
    # directory, yet every stage writes there. Creating it here keeps the first
    # invocation from tracebacking on a missing directory before any stage can run
    # (measured on a clean copy of the public bundle, 2026-11-20).
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.replace(path.with_name("run_manifest.prev.json"))
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def run_stage(script: str, args: list[str]) -> tuple[int, float, str]:
    t0 = time.time()
    try:
        proc = subprocess.run(
            [PY, script] + args, cwd=str(HERE), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1500)
        out = (proc.stdout or "")[-1500:]
        err = (proc.stderr or "")[-500:]
        return proc.returncode, time.time() - t0, out + ("\nERR: " + err if err else "")
    except subprocess.TimeoutExpired:
        return 1, time.time() - t0, "TIMEOUT 1500s"
    except Exception as exc:  # noqa: BLE001
        return 1, time.time() - t0, f"{type(exc).__name__}: {exc}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=str(HERE / "db" / "ums.db"))
    ap.add_argument("--through", default=None,
                    help="stop after this stage id (e.g. 06)")
    ap.add_argument("--documents", nargs="*", default=None,
                    help="subset of document_ids (default: all)")
    args = ap.parse_args()

    manifest = {
        "started": datetime.now(timezone.utc).isoformat(),
        "db": args.db, "stages": [], "documents": {}, "stop_reason": None,
    }

    # 01 once
    print("=== 01 init_db ===", flush=True)
    code, secs, tail = run_stage("init_db.py", ["--db", args.db])
    manifest["stages"].append({"stage": "01", "exit": code, "seconds": round(secs, 2)})
    print(f"  exit={code} {secs:.1f}s", flush=True)
    if code != 0:
        manifest["stop_reason"] = f"stage 01 exit {code}"
        _write_manifest(manifest)
        return code

    conn = sqlite3.connect(args.db)
    docs = conn.execute(
        "SELECT document_id, source_name FROM document ORDER BY source_name").fetchall()
    conn.close()
    if args.documents:
        docs = [d for d in docs if d[0] in set(args.documents)]
    print(f"  documents: {len(docs)}", flush=True)

    final_exit = 0
    stop_at = args.through
    for doc_id, name in docs:
        print(f"\n=== {name} ({doc_id}) ===", flush=True)
        doc_record = {}
        halted = False
        for stage, script, per_doc in STAGES:
            if stop_at and stage == stop_at:
                manifest["stop_reason"] = f"--through {stop_at}"
                halted = True
                break
            if not per_doc:
                continue
            # per-stage arguments. Stage 02 is the exception: ingest's CLI is
            # --in <file> (it FREEZES a source file), not --document — passing
            # --document made argparse exit 2 on every document in the first
            # orchestrator attempt, and the run "completed" against stale RT
            # reports. The input file resolves from source_name: raw fixtures,
            # or the normalized copy stage 01.5 wrote for the markup fixtures.
            if stage == "02":
                candidates = [
                    HERE / "fixtures" / name,
                    HERE / "out" / f"{name}",
                    HERE / "fixtures" / f"{name}",
                ]
                src = next((c for c in candidates if c.exists()), None)
                if src is None:
                    print(f"  02    SKIP — no input file for {name} "
                          f"(already frozen or fixture missing)", flush=True)
                    doc_record[stage] = {"exit": 0, "skipped": "no input file"}
                    continue
                sa = ["--in", str(src), "--db", args.db]
            elif stage == "09":
                sa = []  # inspects the whole ledger once per invocation
            else:
                sa = ["--document", doc_id]
            code, secs, tail = run_stage(script, sa)
            mark = {0: "ok", 3: "GATED", 4: "FINDING"}.get(code, "ERROR")
            print(f"  {stage:<5} {script:<26} exit={code} ({mark}) {secs:.1f}s",
                  flush=True)
            doc_record[stage] = {"exit": code, "seconds": round(secs, 2)}
            if code == 4:
                # finding — record, continue (spec: the product working)
                final_exit = max(final_exit, 4)
                continue
            if code != 0:
                # 1/2/3 stop this document's chain (fail-fast / gated)
                doc_record[stage]["tail"] = tail[-400:]
                final_exit = code if code == 3 else max(final_exit, code)
                break
        # RT composite for the record — ONLY when the RT stage actually ran THIS pass. The
        # artifact on disk outlives the run that wrote it, so `if rt_path.exists()` alone
        # reported a previous run's PASS for a chain that had just halted at stage 03 (FX1,
        # observed 2026-10-29). A composite is a claim about this run, and a halted chain has
        # no composite to claim (L6: an honest "not run" beats a borrowed pass).
        slug = name.split("_")[0].replace(".normalized", "").replace(".txt", "")
        rt_path = HERE / "out" / f"11_round_trip_{slug}.json"
        rt_ran = isinstance(doc_record.get("RT"), dict) and "exit" in doc_record["RT"]
        if rt_ran and rt_path.exists():
            rt = json.loads(rt_path.read_text(encoding="utf-8"))
            doc_record["RT"] = {"composite": rt.get("composite"),
                                "critical": [k for k, v in (rt.get("critical") or {}).items()
                                             if v],
                                "status": rt.get("status")}
            print(f"  RT composite={rt.get('composite')} status={rt.get('status')}",
                  flush=True)
        elif not rt_ran:
            print("  RT        not run this pass (chain halted earlier) — "
                  "stale artifact not reported", flush=True)
        manifest["documents"][doc_id] = doc_record
        if halted:
            break

    manifest["finished"] = datetime.now(timezone.utc).isoformat()
    manifest["exit"] = final_exit
    _write_manifest(manifest)

    composites = [d["RT"]["composite"] for d in manifest["documents"].values()
                  if isinstance(d.get("RT"), dict) and d["RT"].get("composite")]
    print(f"\n=== SUMMARY ===", flush=True)
    print(f"  documents run : {len(manifest['documents'])}", flush=True)
    if composites:
        print(f"  mean composite: {sum(composites)/len(composites):.4f} "
              f"({len(composites)} scored)", flush=True)
    crit = {k: v["RT"]["critical"] for k, v in manifest["documents"].items()
            if isinstance(v.get("RT"), dict) and v["RT"].get("critical")}
    print(f"  criticals     : {crit if crit else 'none'}", flush=True)
    print(f"  manifest      : out/run_manifest.json", flush=True)
    print(f"  RESULT: exit {final_exit} "
          f"(4 = findings recorded, run completed)", flush=True)
    return final_exit


if __name__ == "__main__":
    sys.exit(main())