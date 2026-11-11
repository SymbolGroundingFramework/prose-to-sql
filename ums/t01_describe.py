"""t01_describe — the tabular lane's gate: read the YAML, validate, refuse (T01).

Spec §6: "Read the YAML. Validate it. Resolve credentials from env. Refuse to run
on an invalid descriptor." Every check here is membership in a closed set or a
structural requirement — Python enforces, never chooses (L3/L8): the fifteen roles
are read from the SEEDED TABLE (semantic_role_type), the entity classes from the
declared five (+ an explicitly declared sixth), predicates must be human-stated.

Refusals (exit 3): unknown role (incl. the QUANTITY/COUNT temptation — spec §5.3),
undeclared entity class, missing predicate on an event table, missing grain or
row_key, duplicate table names, inline credentials (spec §5.3: ${VAR} or nothing),
non-full snapshot strategy (v1 scope, §9), unresolvable ${ENV} reference.

Usage: py t01_describe.py --descriptor fixtures/demo_orders.yaml [--db db/ums.db]
Exit 0 = descriptor usable by T02+; 3 = refused (each violation printed).
"""
import argparse
import os
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
DEFAULT_DB = HERE / "db" / "ums.db"

# The declared five operational classes (spec §5.4 / SYNAPSE Ch 17). A source may
# declare additional classes EXPLICITLY — the Ch-17 trap is inventing one quietly.
DECLARED_FIVE = ("parties", "accounts", "agreements", "events", "statuses")
CRED_KEYS = ("password", "passwd", "secret", "token", "api_key", "credential")
ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
# A credential embedded in a VALUE, not a key: scheme://user:secret@host (measured
# miss — key-name matching alone let `dsn: postgres://user:hunter2@...` through).
URL_CREDS = re.compile(r"://[^/\s@]+:[^/\s@]+@")


def load_roles(db_path: Path) -> set[str]:
    """The closed fifteen, from the SEEDED TABLE — same doctrine as every other
    validator in this pipeline: the code reads the vocabulary, never copies it."""
    import sqlite3
    if not db_path.exists():
        raise RuntimeError(f"database {db_path} not found — run init_db first")
    conn = sqlite3.connect(str(db_path))
    try:
        rows = {r[0] for r in conn.execute("SELECT role_code FROM semantic_role_type")}
    finally:
        conn.close()
    if len(rows) != 15:
        raise RuntimeError(f"semantic_role_type carries {len(rows)} roles, not 15")
    return rows


def walk_creds(obj, path="", problems=None):
    """Recursively refuse literal credentials anywhere in the descriptor (§5.3)."""
    if problems is None:
        problems = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            if any(c in str(k).lower() for c in CRED_KEYS):
                if not (isinstance(v, str) and v.startswith("${")):
                    problems.append(f"inline credential at {p!r} — use ${{ENV_VAR}} or nothing")
            walk_creds(v, p, problems)
    elif isinstance(obj, str):
        if URL_CREDS.search(obj):
            problems.append(
                f"credential embedded in a value at {path!r} "
                f"(user:secret@host) — use ${{ENV_VAR}} or nothing (§5.3)")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            walk_creds(v, f"{path}[{i}]", problems)
    return problems


def resolve_env(desc: dict, problems: list[str]) -> None:
    """Resolve every ${VAR} against the environment; a missing var is a refusal,
    not a silent pass (T01: 'resolve credentials from env')."""
    def sub(s: str) -> str:
        def repl(m):
            name = m.group(1)
            if name not in os.environ:
                problems.append(f"unresolved environment variable ${{{name}}}")
                return m.group(0)
            return os.environ[name]
        return ENV_REF.sub(repl, s)
    conn = desc.get("connection") or {}
    for k, v in list(conn.items()):
        if isinstance(v, str):
            conn[k] = sub(v)


def validate(desc: dict, roles: set[str]) -> list[str]:
    problems: list[str] = []
    src = desc.get("source") or {}
    if not src.get("id"):
        problems.append("source.id missing")
    conn = desc.get("connection") or {}
    if not conn.get("driver"):
        problems.append("connection.driver missing")
    strat = (desc.get("snapshot") or {}).get("strategy")
    if strat != "full":
        problems.append(f"snapshot.strategy {strat!r} — v1 specifies 'full' only (spec §9)")

    problems.extend(walk_creds(desc))
    resolve_env(desc, problems)

    tables = desc.get("tables") or []
    if not tables:
        problems.append("tables: empty — nothing to compile")
        return problems
    # A source may declare additional classes explicitly (documented keys); the
    # Ch-17 trap is inventing one QUIETLY — undeclared classes refuse.
    extra_classes = set(src.get("declared_sixth") or src.get("declared_sixth_class") or [])
    allowed_classes = set(DECLARED_FIVE) | extra_classes

    seen_names: set[str] = set()
    for i, t in enumerate(tables):
        where = f"tables[{i}] ({t.get('name', '?')})"
        name = t.get("name")
        if not name:
            problems.append(f"{where}: name missing")
            continue
        if name in seen_names:
            problems.append(f"{where}: duplicate table name {name!r}")
        seen_names.add(name)
        if t.get("role") not in ("entity", "event"):
            problems.append(f"{where}: role {t.get('role')!r} not in {{entity, event}}")
        cls = t.get("entity_class")
        if cls is not None and cls not in allowed_classes:
            problems.append(
                f"{where}: entity_class {cls!r} not among the declared five "
                f"{DECLARED_FIVE} (+ explicitly declared sixth) — Ch 17's invented-entity trap")
        grain = t.get("grain")
        if not grain or not isinstance(grain, list):
            problems.append(f"{where}: grain missing (what ONE row is about)")
        if t.get("role") == "event" and not t.get("predicate"):
            problems.append(
                f"{where}: predicate missing — it is human-stated, never inferred (§5.3)")
        row_key = (t.get("lineage") or {}).get("row_key")
        if not row_key:
            problems.append(f"{where}: lineage.row_key missing (P-29 record identity)")
        declared_cols = set(grain or [])
        for p in t.get("participants") or []:
            if p.get("role") not in roles:
                problems.append(
                    f"{where}: participant role {p.get('role')!r} not in the closed fifteen "
                    f"(read from semantic_role_type) — refusing, not warning")
            if p.get("target") not in ("entity", "synapse", "literal"):
                problems.append(
                    f"{where}: participant target {p.get('target')!r} not in "
                    f"{{entity, synapse, literal}}")
            if not p.get("from"):
                problems.append(f"{where}: participant missing 'from' column")
            declared_cols.add(p.get("from"))
        for a in t.get("attributes") or []:
            if not a.get("name"):
                problems.append(f"{where}: attribute missing name")
            declared_cols.add(a.get("name"))
            if t.get("role") == "event" and not a.get("predicate"):
                problems.append(f"{where}: attribute {a.get('name')!r} missing predicate")
        if t.get("timestamp"):
            declared_cols.add(t["timestamp"])
        for k in (row_key or []):
            if k not in declared_cols:
                problems.append(
                    f"{where}: lineage.row_key column {k!r} not declared by "
                    f"grain/participants/attributes/timestamp")
    # parents-before-children (generator + FK resolution depend on it)
    declared: set[str] = set()
    for t in tables:
        for p in t.get("participants") or []:
            if p.get("target") == "synapse" and p.get("from") not in declared \
                    and p.get("from") not in (t.get("grain") or []):
                # child FK to a HUB means some earlier table's grain — check later
                pass
        declared.update(t.get("grain") or [])
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--descriptor", required=True)
    ap.add_argument("--db", default=str(DEFAULT_DB))
    args = ap.parse_args()

    path = Path(args.descriptor)
    if not path.exists():
        print(f"  ERROR: descriptor {path} not found")
        return 3
    try:
        desc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        print(f"  REFUSED — YAML unreadable: {exc}")
        return 3
    if not isinstance(desc, dict):
        print("  REFUSED — descriptor is not a mapping")
        return 3

    print(f"  descriptor : {path}")
    try:
        roles = load_roles(Path(args.db))
    except RuntimeError as exc:
        print(f"  ERROR: {exc}")
        return 2

    problems = validate(desc, roles)
    tables = desc.get("tables") or []
    n_part = sum(len(t.get("participants") or []) for t in tables)
    used_roles = sorted({p.get("role") for t in tables
                         for p in (t.get("participants") or [])})
    print(f"  source     : {(desc.get('source') or {}).get('id')}")
    print(f"  tables     : {len(tables)}   participants: {n_part}   "
          f"roles used: {used_roles or '—'}")

    if problems:
        print(f"\n  REFUSED — {len(problems)} violation(s):")
        for p in problems:
            print(f"    - {p}")
        print("\n  RESULT: FAIL — an invalid descriptor must not reach T02 (spec §6)")
        return 3
    print("\n  RESULT: PASS — descriptor valid; T02 may snapshot")
    return 0


if __name__ == "__main__":
    sys.exit(main())