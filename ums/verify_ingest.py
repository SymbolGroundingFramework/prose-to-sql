"""Verify stage 02's frozen artifacts in the database. Read-only.

Answers, with measurements rather than assertions:
  1. How many documents are frozen, and does each stored text hash to its stored sha256?
  2. Does every span's surface_text address its stored raw_text exactly at its offsets?
  3. Do sentence spans nest inside their paragraph spans?
  4. Is any non-whitespace text uncovered by a sentence span?
  5. Are ordinals unique and contiguous within each document and span kind?
  6. Are parent_span_ids resolvable?
"""
import hashlib
import sqlite3
import sys
from pathlib import Path

DB = Path(__file__).resolve().parent / "db" / "ums.db"


def main() -> int:
    conn = sqlite3.connect(str(DB))
    conn.row_factory = sqlite3.Row
    problems: list[str] = []
    try:
        docs = conn.execute(
            "SELECT document_id, source_name, raw_text, content_sha256 FROM document"
        ).fetchall()
        print(f"  documents frozen: {len(docs)}")
        if not docs:
            print("  BAD  nothing is frozen — this check has nothing to verify")
            return 1

        total_spans = 0
        for d in docs:
            text = d["raw_text"]
            sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
            tag = f"  {d['source_name']:<32}"
            if sha != d["content_sha256"]:
                problems.append(f"{d['source_name']}: stored text does not hash to stored sha256")
                print(f"{tag} HASH MISMATCH")
                continue

            spans = conn.execute(
                "SELECT span_id, parent_span_id, span_kind, start_char, end_char,"
                " ordinal, surface_text FROM source_span WHERE document_id = ?"
                " ORDER BY span_kind, ordinal",
                (d["document_id"],),
            ).fetchall()
            total_spans += len(spans)

            by_kind: dict[str, list[sqlite3.Row]] = {}
            for s in spans:
                by_kind.setdefault(s["span_kind"], []).append(s)

            # 2. surface vs offsets
            bad_surface = 0
            for s in spans:
                if s["surface_text"] != text[s["start_char"]:s["end_char"]]:
                    bad_surface += 1
            if bad_surface:
                problems.append(f"{d['source_name']}: {bad_surface} spans do not match their offsets")

            # 3. nesting
            paras = {p["span_id"]: p for p in by_kind.get("paragraph", [])}
            bad_nest = 0
            for s in by_kind.get("sentence", []):
                p = paras.get(s["parent_span_id"])
                if p and not (p["start_char"] <= s["start_char"]
                              and s["end_char"] <= p["end_char"]):
                    bad_nest += 1
            if bad_nest:
                problems.append(f"{d['source_name']}: {bad_nest} sentences escape their paragraph")

            # 4. coverage
            covered = [False] * len(text)
            for s in by_kind.get("sentence", []):
                for i in range(max(0, s["start_char"]), min(len(text), s["end_char"])):
                    covered[i] = True
            gaps = []
            i = 0
            while i < len(text):
                if not covered[i]:
                    j = i
                    while j < len(text) and not covered[j]:
                        j += 1
                    if text[i:j].strip():
                        gaps.append((i, j))
                    i = j
                else:
                    i += 1
            if gaps:
                problems.append(f"{d['source_name']}: {len(gaps)} uncovered non-whitespace ranges")

            # 5. ordinals contiguous per kind
            bad_ord = 0
            for kind, items in by_kind.items():
                ords = sorted(x["ordinal"] for x in items)
                if ords != list(range(len(ords))):
                    bad_ord += 1
            if bad_ord:
                problems.append(f"{d['source_name']}: {bad_ord} span kinds have non-contiguous ordinals")

            # 6. parent resolvability
            ids = {s["span_id"] for s in spans}
            orphan = sum(
                1 for s in spans
                if s["parent_span_id"] is not None and s["parent_span_id"] not in ids
            )
            if orphan:
                problems.append(f"{d['source_name']}: {orphan} spans reference a missing parent")

            counts = ", ".join(f"{k}={len(v)}" for k, v in sorted(by_kind.items()))
            print(f"{tag} {len(text):>7,} chars  {counts}")

        print(f"\n  total spans    : {total_spans}")
        print(f"  invariant check: ", end="")
        if problems:
            print(f"FAIL ({len(problems)})")
            for p in problems[:12]:
                print(f"    - {p}")
            if len(problems) > 12:
                print(f"    ... and {len(problems) - 12} more")
            return 1
        print("PASS — every span addresses its text, nests, and covers")

        # the "built is not used" guard: prove there is real text and real spans, not empty tables
        chars = sum(len(d["raw_text"]) for d in docs)
        print(f"  text frozen    : {chars:,} chars across {len(docs)} documents")
        if chars == 0 or total_spans == 0:
            print("  BAD  the tables are empty — this check verified nothing")
            return 1
        print(f"\n  RESULT: PASS")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
