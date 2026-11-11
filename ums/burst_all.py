"""Run predication_extract (stage 04 burst) over every document that has stage-03 entities.

Prints a row per document as it goes, so progress is visible while the batch runs.
"""
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "db" / "ums.db"
STUB = "--stub" in sys.argv


def ready_documents() -> list[tuple[str, str]]:
    """Documents with >=1 stage-03 entity — burst needs anchors to exist."""
    c = sqlite3.connect(str(DB))
    rows = c.execute(
        "SELECT d.document_id, d.source_name, COUNT(a.entity_id)"
        " FROM document d LEFT JOIN entity_alias a"
        " ON a.scope_document_id = d.document_id"
        " GROUP BY d.document_id HAVING COUNT(a.entity_id) > 0"
        " ORDER BY d.source_name"
    ).fetchall()
    c.close()
    return [(r[0], r[1]) for r in rows]


def main() -> int:
    docs = ready_documents()
    print(f"  documents ready for burst: {len(docs)}", flush=True)
    if not docs:
        print("  no documents have stage-03 entities yet — run alias_all.py first")
        return 2

    failed = 0
    for i, (doc_id, name) in enumerate(docs, 1):
        print(f"  [{i}/{len(docs)}] {name} ...", flush=True)
        cmd = [sys.executable, "predication_extract.py", "--document", doc_id]
        if STUB:
            cmd.append("--stub")
        proc = subprocess.run(
            cmd, cwd=str(HERE), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1500,
        )
        claims = "-"
        for line in (proc.stdout or "").splitlines():
            s = line.strip()
            if s.startswith("claims :"):
                claims = s.split(":", 1)[1].strip()
        status = "PASS" if proc.returncode == 0 else f"FAIL exit={proc.returncode}"
        if proc.returncode != 0:
            failed += 1
            err = ((proc.stderr or "").strip().splitlines() or [""])[-1][:140]
            print(f"      {status}  claims={claims}  {err}", flush=True)
        else:
            print(f"      {status}  claims={claims}", flush=True)

    print(f"\n  {len(docs) - failed}/{len(docs)} documents burst", flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())