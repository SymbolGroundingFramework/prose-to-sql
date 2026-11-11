"""Run rehydrate (stage 10) over every document with a ledger. Safe-printing."""
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "db" / "ums.db"


def safe(t: str) -> str:
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        t.encode(enc)
        return t
    except (UnicodeEncodeError, LookupError):
        return t.encode(enc, "replace").decode(enc, "replace")


def main() -> int:
    c = sqlite3.connect(str(DB))
    docs = c.execute(
        """SELECT d.document_id, d.source_name,
                  (SELECT count(*) FROM synapse WHERE document_id = d.document_id) n
           FROM document d ORDER BY d.source_name""").fetchall()
    c.close()
    docs = [(i, n, k) for i, n, k in docs if k > 0]
    print(f"  documents with ledgers: {len(docs)}", flush=True)

    failed = 0
    for i, (doc_id, name, n) in enumerate(docs, 1):
        print(f"  [{i}/{len(docs)}] {name} ({n} claims)", flush=True)
        proc = subprocess.run(
            [sys.executable, "rehydrate.py", "--document", doc_id],
            cwd=str(HERE), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1000)
        last = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        verdict = next(
            (ln for ln in reversed(last)
             if ln.startswith(("RESULT", "REFUSED"))),
            (last[-1][:90] if last else "no output"))
        cover = next((ln for ln in last if ln.startswith("    ok  every claim")
                      or ln.startswith("    MISSING")
                      or ln.startswith("    DUPLICATED")), "")
        print(safe(f"      {verdict}"), flush=True)
        if cover:
            print(safe(f"      {cover[:110]}"), flush=True)
        if proc.returncode != 0:
            failed += 1
            log = HERE / "out" / f"_rehy_{name.split('_')[0]}.log"
            log.write_text((proc.stdout or "") + "\n--- stderr ---\n" + (proc.stderr or ""),
                           encoding="utf-8")
    print(f"\n  {len(docs) - failed}/{len(docs)} documents rehydrated", flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())