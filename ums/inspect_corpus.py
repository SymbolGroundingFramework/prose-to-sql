"""Stage 09 — inspect_corpus.py. Query and report. READ-ONLY — never writes.

PIPELINE.md step contract (line 1098): MUST Read-only. Queries the ledger; never writes.
LLM-vs-rules (line 1129): *nothing* for the LLM — pure accounting.

Prints the ledger's shape for one document or all: counts per table, role spread, stance
presence, gap census, group/link census — the numbers a reviewer reads before trusting the
rehydrator. Opens the connection read-only (file: URI mode=ro) so "never writes" is
structural, not a promise.

Exit codes: 0 success, 2 bad args. Never gates (it commits nothing).

Usage:
    py inspect_corpus.py                 # all documents
    py inspect_corpus.py --document DOC_xxx
"""
import argparse
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "db" / "ums.db"

ROLES = (
    "AGENT", "PATIENT", "THEME", "EXPERIENCER", "RECIPIENT", "BENEFICIARY",
    "TIME", "LOCATION", "SOURCE", "DESTINATION", "MANNER", "INSTRUMENT",
    "CAUSE", "REASON", "ATTRIBUTE",
)


def _safe(text: str) -> str:
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(enc, "replace").decode(enc, "replace")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--document", default=None)
    args = ap.parse_args()

    if not DB.exists():
        print(_safe(f"  ERROR: {DB} not found"))
        return 2
    # structural read-only: the connection itself cannot write
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        docs = conn.execute(
            "SELECT document_id, source_name FROM document ORDER BY source_name"
        ).fetchall()
        if args.document:
            docs = [d for d in docs if d["document_id"] == args.document]
            if not docs:
                print(_safe(f"  ERROR: document {args.document} not found"))
                return 2

        for d in docs:
            did = d["document_id"]
            syn = conn.execute(
                "SELECT count(*), sum(CASE WHEN canonical_id IS NULL THEN 1 ELSE 0 END)"
                " FROM synapse WHERE document_id = ?", (did,)).fetchone()
            spk = conn.execute(
                "SELECT count(*) FROM synapse_participant WHERE synapse_id IN"
                " (SELECT synapse_id FROM synapse WHERE document_id = ?)",
                (did,)).fetchone()[0]
            gaps = conn.execute(
                "SELECT count(*) FROM interpretation_gap WHERE source_span_id IN"
                " (SELECT span_id FROM source_span WHERE document_id = ?)",
                (did,)).fetchone()[0]
            links = conn.execute(
                "SELECT link_type, count(*) FROM semantic_link WHERE source_id IN"
                " (SELECT synapse_id FROM synapse WHERE document_id = ?)"
                " GROUP BY link_type", (did,)).fetchall()
            nps = conn.execute(
                "SELECT count(*) FROM noun_phrase WHERE document_id = ?",
                (did,)).fetchone()[0]
            groups = conn.execute(
                "SELECT count(DISTINCT s.group_id) FROM synapse_group s"
                " JOIN group_member m ON m.group_id = s.group_id"
                " JOIN synapse sy ON sy.synapse_id = m.member_id"
                " WHERE sy.document_id = ?", (did,)).fetchone()[0]

            print(_safe(f"\n  === {d['source_name']} ({did}) ==="))
            print(f"    synapses : {syn[0]:<5} without canonical_id: {syn[1] or 0}")
            print(f"    spokes   : {spk:<5} noun_phrases: {nps}")
            print(f"    gaps     : {gaps:<5} groups: {groups}")
            print(f"    links    : " + ", ".join(f"{r[0]}={r[1]}" for r in links)
                  if links else "    links    : none")

            # role spread with a closed-set check (read-only assertion, never a write)
            spread = conn.execute(
                "SELECT role_code, count(*) FROM synapse_participant"
                " WHERE synapse_id IN (SELECT synapse_id FROM synapse"
                "  WHERE document_id = ?) GROUP BY role_code ORDER BY count(*) DESC",
                (did,)).fetchall()
            outside = [r[0] for r in spread if r[0] not in ROLES]
            print("    roles    : " + ", ".join(f"{r[0]}={r[1]}" for r in spread))
            if outside:
                print(_safe(f"    BAD      roles outside the fifteen: {outside}"))

            stance_like = conn.execute(
                "SELECT assertion_status, count(*) FROM synapse"
                " WHERE document_id = ? GROUP BY assertion_status", (did,)).fetchall()
            print("    assertion: " + ", ".join(
                f"{r[0]}={r[1]}" for r in stance_like))

        # whole-ledger header
        total = conn.execute("SELECT count(*) FROM synapse").fetchone()[0]
        print(f"\n  ledger-wide synapses: {total}")
        print(f"  connection mode: read-only (file:...mode=ro) — this stage cannot write")
        print(f"\n  RESULT: PASS")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())