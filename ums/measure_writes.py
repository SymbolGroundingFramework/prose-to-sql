"""Does the pipeline code WRITE to each table, or merely mention it?

"Named in code" overcounts: a table can appear in a docstring or a comment without ever
being written. This distinguishes INSERT/REPLACE targets from incidental mentions, so a
claim of "designed, not yet exercised" rests on a write path existing.

Usage:  py measure_writes.py
"""
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DB = HERE / "db" / "ums.db"
CODE = ROOT / "code"


def source_files() -> list[Path]:
    out = []
    for p in sorted(CODE.rglob("*.py")):
        rel = p.relative_to(CODE)
        if "tests" in rel.parts or p.name.startswith("_hunt"):
            continue
        out.append(p)
    return out


def main() -> int:
    conn = sqlite3.connect(str(DB))
    try:
        names = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
    finally:
        conn.close()

    # where each table is written, and where it is merely mentioned
    writes: dict[str, set[str]] = {n: set() for n in names}
    mentions: dict[str, set[str]] = {n: set() for n in names}

    write_pat = {
        n: re.compile(
            rf"(INSERT\s+(?:OR\s+\w+\s+)?INTO\s+[\"']?{re.escape(n)}[\"']?"
            rf"|REPLACE\s+INTO\s+[\"']?{re.escape(n)}[\"']?"
            rf"|UPDATE\s+[\"']?{re.escape(n)}[\"']?\s+SET)",
            re.I,
        )
        for n in names
    }
    mention_pat = {n: re.compile(rf"\b{re.escape(n)}\b") for n in names}

    files = source_files()
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        for n in names:
            if write_pat[n].search(text):
                writes[n].add(path.name)
            elif mention_pat[n].search(text):
                mentions[n].add(path.name)

    written = [n for n in names if writes[n]]
    only_mentioned = [n for n in names if not writes[n] and mentions[n]]
    absent = [n for n in names if not writes[n] and not mentions[n]]

    print(f"  python files scanned : {len(files)}")
    print(f"  tables               : {len(names)}")
    print(f"  WRITTEN by code      : {len(written)}")
    print(f"  mentioned only       : {len(only_mentioned)}")
    print(f"  absent from code     : {len(absent)}\n")

    print("  --- tables with NO write path in the pipeline code ---")
    for n in only_mentioned:
        fnames = ", ".join(sorted(mentions[n])[:3])
        more = " ..." if len(mentions[n]) > 3 else ""
        print(f"    {n:<28} mentioned in {fnames}{more}")
    for n in absent:
        print(f"    {n:<28} not referenced anywhere")
    print(f"    ({len(only_mentioned) + len(absent)} tables with no write path)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
