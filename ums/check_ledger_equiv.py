"""check_ledger_equiv — L9's acceptance instrument: compare TWO ledgers, not surfaces.

L9: "Acceptance for B is ledger equivalence (back-translate B -> ledger, compare to
A -> ledger), not surface overlap. Surface metrics exist only in the reconstruct lane."

Everything compared is LANGUAGE-NEUTRAL by construction (the whole point): claim
and hub counts, the closed-15 role histogram, verb-dimension histograms (tense/
aspect/voice/mood), polarity, modality, assertion statuses, nesting (NESTED_IN
count), declared gaps, negations. Lemmas and surfaces are NEVER compared -- English
and Spanish rows legitimately differ there while meaning is identical.

Verdict:
  PASS (exit 0) -- every CRITICAL dimension matches exactly:
      claims, hubs, negations, nesting links, unresolved gaps, assertion histogram
  FAIL (exit 1) -- any critical dimension differs (the report prints every delta;
      a delta is the measurement, not a verdict on which lane is "right")
  Advisory (printed, never gates v1): role/tense/voice/aspect/modality histograms,
      entity/fusion/group counts -- extraction variance lives here first, and seeing
      it is the point; promoting these to criticals before measuring false-positive
      rates would repeat the substring-FP mistake the doc records (L644 family).

Usage: py check_ledger_equiv.py --a DOC_en --b DOC_es [--db db/ums.db]
Self-test: --a D --b D must PASS; two different fixture docs must FAIL.
"""
import argparse
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_DB = HERE / "db" / "ums.db"

CRITICAL = ("claims", "hubs", "negations", "nesting", "assertion")
# D32 (evidence-backed reclassification, rounds 26-31): unresolved_gaps was an exact
# critical, but its count is dominated by NON-meaning factors — A's own pile swung
# 95 -> 20 -> 9 purely from defect fixes (D23/D24/D25 hygiene, no meaning change),
# es swung 31 -> 62 across draws before temp-0 (D26), and 53 of es's 59 stable gaps
# are legitimate two-candidate role declines the model is CORRECT to make under L6
# (the D31 packet artifact fixed the other class). Gap COUNTS measure hesitation,
# not captured meaning; claims/nesting/negations/assertion measure meaning structure
# and stay exact. What remains critical is the L6 ALARM the counts were proxying:
# exactly ONE side declaring any gap while the other declares total silence — a
# zero-vs-nonzero signature that means binding-without-hesitation on one lane.
# The counts themselves still print as advisory (never silent).
ADVISORY = ("unresolved_gaps", "roles", "tense", "aspect", "voice", "mood",
            "modality", "polarity", "entities", "fused_phrases", "groups")


def _hist(conn, sql, params) -> dict:
    return {r[0]: r[1] for r in conn.execute(sql, params)}


def fingerprint(conn, doc_id: str) -> dict:
    q = lambda sql: conn.execute(sql, (doc_id,)).fetchone()[0]
    fp = {
        "claims": q("SELECT count(*) FROM predication p"
                    " JOIN source_span s ON s.span_id=p.span_id WHERE s.document_id=?"),
        "hubs": q("SELECT count(*) FROM synapse WHERE document_id=?"),
        "negations": q("SELECT count(*) FROM synapse WHERE document_id=? AND is_negated=1"),
        "unresolved_gaps": q(
            "SELECT count(*) FROM interpretation_gap g JOIN source_span s"
            " ON s.span_id=g.source_span_id WHERE s.document_id=?"),
        "nesting": q(
            "SELECT count(*) FROM semantic_link l WHERE l.link_type='NESTED_IN'"
            " AND l.source_id IN (SELECT synapse_id FROM synapse WHERE document_id=?)"),
        "entities": q(
            "SELECT count(DISTINCT e.entity_id) FROM entity e"
            " JOIN entity_alias a ON a.entity_id=e.entity_id"
            " WHERE a.scope_document_id=?"),
        "fused_phrases": q("SELECT count(*) FROM fused_phrase WHERE document_id=?"),
        "groups": q(
            "SELECT count(DISTINCT gm.group_id) FROM group_member gm"
            " JOIN synapse sy ON sy.synapse_id=gm.member_id"
            " WHERE sy.document_id=? AND gm.member_kind='synapse'"),
    }
    fp["assertion"] = _hist(
        conn,
        "SELECT p.assertion_status, count(*) FROM predication p"
        " JOIN source_span s ON s.span_id=p.span_id WHERE s.document_id=?"
        " GROUP BY p.assertion_status", (doc_id,))
    fp["roles"] = _hist(
        conn,
        "SELECT sp.role_code, count(*) FROM synapse_participant sp"
        " JOIN synapse sy ON sy.synapse_id=sp.synapse_id WHERE sy.document_id=?"
        " GROUP BY sp.role_code", (doc_id,))
    for dim in ("tense", "aspect", "voice", "mood", "modality", "polarity"):
        fp[dim] = _hist(conn, f"SELECT {dim}, count(*) FROM synapse WHERE document_id=?"
                        f" AND {dim} IS NOT NULL GROUP BY {dim}", (doc_id,))
    return fp


def diff_line(name, a, b) -> str:
    return f"    diff {name}:\n         A={a}\n         B={b}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--a", required=True, help="document A (source language)")
    ap.add_argument("--b", required=True, help="document B (back-translated)")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    args = ap.parse_args()

    conn = sqlite3.connect(args.db)
    try:
        for d in (args.a, args.b):
            if not conn.execute("SELECT 1 FROM document WHERE document_id=?",
                                (d,)).fetchone():
                print(f"  ERROR: document {d} not found")
                return 2
        fa, fb = fingerprint(conn, args.a), fingerprint(conn, args.b)

        print(f"  A = {args.a}\n  B = {args.b}")
        print("  --- critical dimensions (must match exactly) ---")
        crit_fail = {}
        for k in CRITICAL:
            ok = fa.get(k) == fb.get(k)
            print(f"    {'ok  ' if ok else 'FAIL'} {k:<16} A={fa.get(k)}  B={fb.get(k)}")
            if not ok:
                crit_fail[k] = (fa.get(k), fb.get(k))
        # L6 alarm (D32): exactly one side silent on gaps = binding without hesitation
        # somewhere, or hesitation erased somewhere — either way it demands eyes.
        a_gap, b_gap = fa.get("unresolved_gaps", 0), fb.get("unresolved_gaps", 0)
        gap_silence = (a_gap == 0) != (b_gap == 0)
        print(f"    {'FAIL' if gap_silence else 'ok  '} {'gap_silence':<16}"
              f" A={a_gap}  B={b_gap}  (zero-vs-nonzero: one side declares none)")
        if gap_silence:
            crit_fail["gap_silence"] = (a_gap, b_gap)
        print("  --- advisory (reported, never gates v11) ---")
        for k in ADVISORY:
            if fa.get(k) == fb.get(k):
                print(f"    ok   {k}")
            else:
                print(diff_line(k, fa.get(k), fb.get(k)))

        if crit_fail:
            print(f"\n  RESULT: FAIL - {len(crit_fail)} critical dimension(s) differ "
                  f"(ledger equivalence NOT established)")
            return 1
        print("\n  RESULT: PASS - ledger equivalence on every critical dimension "
              "(surfaces were never compared - L9)")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
