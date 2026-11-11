"""Run synapse_builder (stage 06) over every document with claims. Safe-printing."""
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
                  (SELECT COUNT(*) FROM predication p JOIN source_span s
                   ON s.span_id = p.span_id WHERE s.document_id = d.document_id) n
           FROM document d ORDER BY d.source_name""").fetchall()
    c.close()
    docs = [(i, n, k) for i, n, k in docs if k > 0]
    print(f"  documents with claims: {len(docs)}", flush=True)

    failed = 0
    for i, (doc_id, name, n) in enumerate(docs, 1):
        print(f"  [{i}/{len(docs)}] {name} ({n} claims)", flush=True)
        proc = subprocess.run(
            [sys.executable, "synapse_builder.py", "--document", doc_id],
            cwd=str(HERE), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1000)
        last = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        verdict = next(
            (ln for ln in reversed(last)
             if ln.startswith(("RESULT", "REFUSED", "VIOLATIONS"))),
            (last[-1][:90] if last else "no output"))
        print(safe(f"      {verdict}"), flush=True)
        for key in ("spokes", "tiers", "stance", "declared gaps", "by role"):
            line = next((ln for ln in last if ln.startswith(key)), "")
            if line:
                print(safe(f"      {line}"), flush=True)
        if proc.returncode != 0:
            failed += 1
            log = HERE / "out" / f"_syn_{name.split('_')[0]}.log"
            log.write_text((proc.stdout or "") + "\n--- stderr ---\n" + (proc.stderr or ""),
                           encoding="utf-8")
    print(f"\n  {len(docs) - failed}/{len(docs)} documents carded", flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())