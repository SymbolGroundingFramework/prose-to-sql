"""gen_tabular_fixtures — the artificial upstream, driven by the SAME descriptor
the loader reads (Phase B step 4, owner design 2026-10-30).

Why one schema description, two consumers: the generator proves the descriptor is
complete enough to materialize data from, and the loader proves it is complete
enough to compile that data into the UMS. A field that exists in one direction
only is a field neither tool can be trusted with.

Emits upstream-style 3NF CSVs (one file per descriptor table) with DETERMINISTIC,
referentially-integral rows: FK columns reference real parent ids, so T04's
"every FK resolves" guard is testable from the first run. Deterministic by rule,
not by seed: values derive from the column name and row index, so a re-run
reproduces byte-identical files (idempotency of T02's hash depends on this).

No business logic, no credentials (spec §5.3): values are fixture-shaped, the
connection is a directory. Config is data (L8-legal).

Usage: py gen_tabular_fixtures.py [--descriptor fixtures/demo_orders.yaml]
                                  [--out fixtures/demo_orders] [--rows 12]
Exit 0 = all tables written; 3 = descriptor unusable (see t01 for full validation).
"""
import argparse
import csv
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent


def columns_for(table: dict) -> list[str]:
    """Union of grain + participant sources + attribute names + timestamp, deduped
    in declared order — the CSV header follows the descriptor, never a guess."""
    cols: list[str] = []
    cols.extend(table.get("grain") or [])
    for p in table.get("participants") or []:
        if p.get("from") not in cols:
            cols.append(p["from"])
    for a in table.get("attributes") or []:
        if a.get("name") not in cols:
            cols.append(a["name"])
    ts = table.get("timestamp")
    if ts and ts not in cols:
        cols.append(ts)
    return cols


def value_for(col: str, table: str, idx: int, fk_ids: dict[str, list[int]]) -> object:
    """Deterministic, column-aware fixture values (no RNG — hash-stable output).

    FK columns are drawn from the PARENT table's generated ids so referential
    integrity holds by construction (testable at T04's FK guard). Known demo
    columns get readable values; anything else gets a stable positional value.
    """
    if col in fk_ids:                       # FK to a parent table's grain
        parents = fk_ids[col]
        return parents[idx % len(parents)]
    if col.endswith("_id"):                 # own grain / unknown id: stable sequence
        return 1000 + idx
    if col == "line_number":
        return idx + 1
    if col in ("quantity",):
        return (idx % 5) + 1
    if col in ("unit_price",):
        return 499 + (idx * 137) % 5000
    if col in ("full_name", "product_name"):
        stem = table.rstrip("s").replace("_", " ").title()
        return f"{stem} {idx + 1}"
    if col == "email":
        return f"customer{idx + 1}@example.test"
    if col.endswith("_at") or col in ("updated_at", "placed_at"):
        return f"2026-01-{(idx % 28) + 1:02d}T09:00:00Z"
    return f"{table}_{col}_{idx}"


def parent_keys(tables: list[dict]) -> dict[str, list[int]]:
    """Grain-id sequences per table, built in declaration order so a child table
    referenced earlier still resolves (descriptor order = parents before children
    is REQUIRED and validated by t01; this keeps the error local if not)."""
    keys: dict[str, list[int]] = {}
    for t in tables:
        grain = (t.get("grain") or ["id"])[0]
        if len(t.get("grain") or []) == 1:
            keys[grain] = [1000 + i for i in range(12)]
    return keys


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--descriptor", default=str(HERE / "fixtures" / "demo_orders.yaml"))
    ap.add_argument("--out", default=None,
                    help="output directory (default: fixtures/<source.id>/)")
    ap.add_argument("--rows", type=int, default=12)
    args = ap.parse_args()

    desc_path = Path(args.descriptor)
    if not desc_path.exists():
        print(f"  ERROR: descriptor {desc_path} not found")
        return 3
    desc = yaml.safe_load(desc_path.read_text(encoding="utf-8"))
    tables = desc.get("tables") or []
    if not tables:
        print("  ERROR: descriptor declares no tables")
        return 3
    src_id = (desc.get("source") or {}).get("id") or "demo_source"
    out_dir = Path(args.out) if args.out else HERE / "fixtures" / src_id
    out_dir.mkdir(parents=True, exist_ok=True)

    fk_ids = parent_keys(tables)
    print(f"  descriptor : {desc_path.name} (source.id={src_id})")
    print(f"  output     : {out_dir}")
    total = 0
    for t in tables:
        name = t["name"]
        cols = columns_for(t)
        if not cols:
            print(f"  ERROR: table {name} declares no columns (grain/participants/attrs)")
            return 3
        path = out_dir / f"{name}.csv"
        with path.open("w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(cols)
            for i in range(args.rows):
                w.writerow([value_for(c, name, i, fk_ids) for c in cols])
        total += args.rows
        print(f"    {name:<14} {len(cols)} columns x {args.rows} rows -> {path.name}")
    print(f"  RESULT: PASS — {len(tables)} tables, {total} rows (deterministic, 3NF-shaped)")
    return 0


if __name__ == "__main__":
    sys.exit(main())