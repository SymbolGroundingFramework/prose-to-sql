"""Run reference_resolve over every document. Prints a row per doc as it goes."""
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "db" / "ums.db"

c = sqlite3.connect(str(DB))
docs = c.execute(
    """SELECT d.document_id, d.source_name,
              (SELECT COUNT(*) FROM mention m JOIN source_span s ON s.span_id=m.span_id
               WHERE s.document_id=d.document_id AND m.mention_kind='PRONOUN') n
       FROM document d ORDER BY d.source_name""").fetchall()
c.close()

docs = [(i, n, k) for i, n, k in docs if k > 0]
print(f"  documents with pronouns: {len(docs)}", flush=True)
failed = 0
for i, (doc_id, name, n) in enumerate(docs, 1):
    print(f"  [{i}/{len(docs)}] {name} ({n} pronouns)", flush=True)
    proc = subprocess.run(
        [sys.executable, "reference_resolve.py", "--document", doc_id],
        cwd=str(HERE), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=1000,
    )
    log = HERE / "out" / f"_ref_{name.split('_')[0]}.log"
    log.write_text((proc.stdout or "") + "\n--- stderr ---\n" + (proc.stderr or ""),
                   encoding="utf-8")
    last = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    verdict = next(
        (ln for ln in reversed(last)
         if ln.startswith(("RESULT", "REFUSED", "VIOLATIONS"))),
        (last[-1][:90] if last else "no output"))
    states = next((ln for ln in last if ln.startswith("states :")), "")
    # em dashes in RESULT/VIOLATIONS lines crash cp1252 consoles (measured twice now)
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    def safe(t: str) -> str:
        try:
            t.encode(enc)
            return t
        except (UnicodeEncodeError, LookupError):
            return t.encode(enc, "replace").decode(enc, "replace")
    print(safe(f"      {verdict}"), flush=True)
    if states:
        print(safe(f"      {states}"), flush=True)
    if proc.returncode != 0:
        failed += 1

print(f"\n  {len(docs) - failed}/{len(docs)} documents resolved", flush=True)
sys.exit(0 if failed == 0 else 1)