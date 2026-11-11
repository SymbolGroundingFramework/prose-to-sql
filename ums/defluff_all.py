"""Run the defluffer over every frozen document. Fast, batched, one pass."""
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
        [sys.executable, "defluffer.py", "--document", doc_id, "--coverage", "broad"],
        cwd=str(HERE), capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=400,
    )
    out = proc.stdout
    retained = omitted = "?"
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("retained :"):
            retained = s.split(":", 1)[1].strip()
        elif s.startswith("omitted  :"):
            omitted = s.split(":", 1)[1].strip()
    results.append((name, proc.returncode, retained, omitted))
    if proc.returncode not in (0,):
        err = (proc.stderr or "").strip()[:200]
        print(f"  {name:<42} exit={proc.returncode}  {err}")

print()
print(f"  {'document':<42} {'exit':>4} {'kept':>6} {'dropped':>8}")
print("  " + "-" * 64)
for name, code, ret, omi in results:
    print(f"  {name:<42} {code:>4} {ret:>6} {omi:>8}")

failed = sum(1 for _, code, _, _ in results if code != 0)
print()
print(f"  {len(results) - failed}/{len(results)} documents defluffed")
sys.exit(0 if failed == 0 else 1)
