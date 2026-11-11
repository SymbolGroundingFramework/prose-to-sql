"""Burst rerun harness — one document or all failures, with full stdout logged.

Improvement over burst_all.py: every document's complete output lands in
out\\_burst_<slug>.log IMMEDIATELY after its subprocess exits, so a failure shows the
REFUSED/VIOLATIONS lines instead of an empty error column.
"""
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "db" / "ums.db"
LOGS = HERE / "out"
STUB = "--stub" in sys.argv
ONLY = None
for a in sys.argv[1:]:
    if not a.startswith("--"):
        ONLY = a  # document_id


def safe(text: str) -> str:
    """Result lines carry em dashes; cp1252 consoles crash on them (measured — a print of
    'RESULT: FAIL — ...' killed this harness after doc 1 and stopped the whole batch).
    """
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(enc, "replace").decode(enc, "replace")


def docs_with_entities() -> list[tuple[str, str]]:
    c = sqlite3.connect(str(DB))
    rows = c.execute(
        "SELECT d.document_id, d.source_name, COUNT(a.entity_id) FROM document d"
        " LEFT JOIN entity_alias a ON a.scope_document_id = d.document_id"
        " GROUP BY d.document_id HAVING COUNT(a.entity_id) > 0 ORDER BY d.source_name"
    ).fetchall()
    c.close()
    return [(r[0], r[1]) for r in rows]


def docs_with_claims() -> set[str]:
    c = sqlite3.connect(str(DB))
    rows = c.execute(
        "SELECT DISTINCT s.document_id FROM predication p"
        " JOIN source_span s ON s.span_id = p.span_id"
    ).fetchall()
    c.close()
    return {r[0] for r in rows}


def main() -> int:
    ready = docs_with_entities()
    done = docs_with_claims()
    if ONLY:
        ready = [t for t in ready if t[0] == ONLY]
    else:
        ready = [t for t in ready if t[0] not in done]  # rerun mode: only failures
    if not ready:
        print("  nothing to do (all burst, or filter matched nothing)")
        return 0

    print(f"  bursting {len(ready)} document(s)", flush=True)
    failed = 0
    for i, (doc_id, name) in enumerate(ready, 1):
        slug = name.split("_")[0].replace(".normalized", "").replace(".txt", "")
        log = LOGS / f"_burst_{slug}.log"
        print(f"  [{i}/{len(ready)}] {name} -> {log.name}", flush=True)
        cmd = [sys.executable, "predication_extract.py", "--document", doc_id]
        if STUB:
            cmd.append("--stub")
        proc = subprocess.run(
            cmd, cwd=str(HERE), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1500,
        )
        log.write_text((proc.stdout or "") + "\n--- stderr ---\n" + (proc.stderr or ""),
                       encoding="utf-8")
        last = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        # find the verdict line: RESULT, else the REFUSED/VIOLATIONS that ended the run
        result = next(
            (ln for ln in reversed(last)
             if ln.startswith(("RESULT", "REFUSED", "VIOLATIONS"))),
            (last[-1][:100] if last else "no output"),
        )
        print(safe(f"      {result} (exit {proc.returncode})"), flush=True)
        if proc.returncode != 0:
            failed += 1
            # surface the actual reason right away
            viol = next((ln for ln in last if "VIOLATIONS" in ln or "REFUSED" in ln), "")
            if viol:
                print(safe(f"      {viol[:160]}"), flush=True)
    print(f"\n  {len(ready) - failed}/{len(ready)} succeeded", flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())