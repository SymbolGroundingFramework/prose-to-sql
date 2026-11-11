"""List every table in the built database with its row count.

The "56 tables" figure deserves scrutiny: the owner asked whether the count is real or
residue from the old DDL. This prints the actual tables and their row counts so the
question can be answered by measurement rather than assertion.
"""
import sqlite3
import sys
from pathlib import Path

DB = Path(__file__).resolve().parent / "db" / "ums.db"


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
        type_like = {
            "assertion_status_type", "completion_status_type", "group_kind_type",
            "link_family_type", "link_type", "member_kind_type", "namespace",
            "predicate_kind_type", "quantifier_kind_type", "semantic_role_type",
            "stratum_type", "synapse_kind_type", "target_kind_type",
        }
        print(f"  database: {DB}")
        print(f"  tables  : {len(names)}\n")
        print(f"  {'table':<30} {'rows':>6}  kind")
        print(f"  {'-'*30} {'-'*6}  {'-'*12}")
        empty = []
        for name in names:
            try:
                cnt = conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
            except sqlite3.OperationalError:
                cnt = -1
            kind = "type/seed" if name in type_like else "data"
            if cnt == 0:
                empty.append(name)
            print(f"  {name:<30} {cnt:>6}  {kind}")

        print(f"\n  seeded type tables : {len(type_like)}")
        print(f"  data tables        : {len(names) - len(type_like)}")
        print(f"  empty data tables  : {len(empty)}")
        for name in empty:
            print(f"      {name}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
