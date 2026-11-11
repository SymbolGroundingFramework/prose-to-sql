"""Run entity_alias_map over every frozen document, serially. Reports a table."""
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "db" / "ums.db"

c = sqlite3.connect(str(DB))
docs = c.execute("SELECT document_id, source_name FROM document ORDER BY source_name").fetchall()
c.close()

results = []
for doc_id, name in docs:
    proc = subprocess.run(
        [sys.executable, "entity_alias_map.py", "--document", doc_id],
        cwd=str(HERE), capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=1400,
    )
    ents = aliases = "-"
    for line in (proc.stdout or "").splitlines():
        s = line.strip()
        if s.startswith("entities :"):
            ents = s.split(":", 1)[1].strip()
        elif s.startswith("aliases  :"):
            aliases = s.split(":", 1)[1].strip()
    err = ""
    if proc.returncode != 0:
        err = ((proc.stderr or "").strip().splitlines() or [""])[-1][:120]
    results.append((name, proc.returncode, ents, aliases, err))

print(f"  {'document':<42} {'exit':>4} {'ents':>5} {'alias':>6}  err")
print("  " + "-" * 78)
for name, code, ents, aliases, err in results:
    print(f"  {name:<42} {code:>4} {ents:>5} {aliases:>6}  {err}")

failed = sum(1 for _, code, *_ in results if code != 0)
print(f"\n  {len(results) - failed}/{len(results)} documents mapped")
sys.exit(0 if failed == 0 else 1)