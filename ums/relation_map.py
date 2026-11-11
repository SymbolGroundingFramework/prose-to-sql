"""Stage 13 — relation_map.py. Classify each synapse; build the hierarchy. READ-ONLY.

PIPELINE.md step contract (line 1100):

    MUST    Read-only projection: classify each synapse and build the hierarchy. Its
            absence does not gate the round trip.
    SHOULD  Read-only; does not write [to the ledger].

Boundary (line 1131): the LLM decides the classification — "is this causal or sequential?
is this a taxonomy or a mereology?" Python reads only. So: one batched call per document;
the verdict lands in an ARTIFACT (out/13_relations_<slug>.jsonl), never in the ledger —
this stage opens its database connection in read-only mode (file:...mode=ro) so "read-only"
is structural.

The model classifies each synapse on two orthogonal axes (the old design's model, kept
because both store cleanly):
  peer_class    island | unordered_group | sequential  (among its sentence siblings)
  nesting_class nested | top_level                      (has parent_synapse_id)
  is_parent     bool                                   (something nests under it)
Plus the group census: each group's organizing_reason is already C15's one reason — the
model confirms or names the relation ALREADY implied (never invents new structure — it may
only label what the ledger holds).

Exit codes: 0 success, 1 execution error, 3 validation gated (closed-set violation).

Usage:
    py relation_map.py --document DOC_xxx
"""
import argparse
import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "db" / "ums.db"
WRAPPER = HERE / "llm_wrapper.py"
PROMPT_DIR = HERE / "out" / "prompts"
OUT_DIR = HERE / "out"

PEER_CLASSES = ("island", "unordered_group", "sequential")
NESTING_CLASSES = ("nested", "top_level")


def _safe(text: str) -> str:
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(enc, "replace").decode(enc, "replace")


def _slug(name: str) -> str:
    return name.split("_")[0].replace(".normalized", "").replace(".txt", "")


def load_facts(conn, document_id: str) -> dict:
    """Ledger facts only, through a read-only connection."""
    doc = conn.execute(
        "SELECT source_name FROM document WHERE document_id = ?",
        (document_id,)).fetchone()
    if not doc:
        return None
    syns = conn.execute(
        """SELECT sy.synapse_id, sy.predicate, sy.parent_synapse_id,
                  p.sentence_ordinal,
                  (SELECT group_concat(sp.role_code, ',') FROM synapse_participant sp
                   WHERE sp.synapse_id = sy.synapse_id) AS roles
           FROM synapse sy
           JOIN predication p ON p.predication_id = sy.predication_id
           WHERE sy.document_id = ?
           ORDER BY p.sentence_ordinal, sy.synapse_id""", (document_id,)).fetchall()
    groups = conn.execute(
        """SELECT s.group_id, s.group_kind, s.organizing_reason, count(m.id) AS members
           FROM synapse_group s JOIN group_member m ON m.group_id = s.group_id
           JOIN synapse sy ON sy.synapse_id = m.member_id AND m.member_kind = 'synapse'
           WHERE sy.document_id = ?
           GROUP BY s.group_id""", (document_id,)).fetchall()
    links = conn.execute(
        """SELECT link_type, method, count(*) FROM semantic_link
           WHERE source_id IN (SELECT synapse_id FROM synapse WHERE document_id = ?)
           GROUP BY link_type, method""", (document_id,)).fetchall()
    return {"name": doc["source_name"], "synapses": syns, "groups": groups,
            "links": links}


def build_prompt(facts: dict) -> str:
    lines = []
    lines.append("You are the RELATION-MAP stage of a prose-to-ledger pipeline.")
    lines.append("")
    lines.append("Classify each synapse's PEER relation. You may only LABEL what the ledger")
    lines.append("holds — you never create structure. Closed vocabulary:")
    lines.append("  peer_class : island (stands alone among its sentence siblings)")
    lines.append("             | unordered_group (peers, no order claimed)")
    lines.append("             | sequential (order matters: procedure/sequence/timeline)")
    lines.append("")
    lines.append("PEER JUDGMENT IS YOURS. Nesting is NOT: nesting_class and is_parent are")
    lines.append("derived from the parent field by accounting — Python fills those, so do")
    lines.append("not return them (an earlier round failed 3/7 documents when the model")
    lines.append("contradicted the stored parent field; the fix was removing a field it")
    lines.append("had no business deciding).")
    lines.append("")
    lines.append("Evidence given: group memberships with their C15 organizing reasons")
    lines.append("(peer facts), role lists. The sequence-vs-unordered judgment is yours.")
    lines.append("")
    lines.append("OUTPUT: JSON array only:")
    lines.append('  {"ref": <the #number as listed>, "peer_class": "...", '
                 '"reason": "one short line"}')
    lines.append("  Reference synapses ONLY by their #number — never retype the S_ ids.")
    lines.append("")
    lines.append("SYNAPSES:")
    group_by_syn = facts["_group_by_syn"] if "_group_by_syn" in facts else {}
    for i, s in enumerate(facts["synapses"], 1):
        lines.append(f"  #{i} = {s['synapse_id']}: predicate={s['predicate']!r} "
                     f"sentence_group={s['sentence_ordinal']} "
                     f"parent={'yes' if s['parent_synapse_id'] else 'no'} "
                     f"roles={s['roles'] or '-'} "
                     f"groups={group_by_syn.get(s['synapse_id'], [])}")
    lines.append("")
    lines.append("GROUPS (peer context):")
    for g in facts["groups"]:
        lines.append(f"  {g['group_id'][:18]} kind={g['group_kind']} "
                     f"reason={g['organizing_reason']!r} members={g['members']}")
    lines.append("")
    lines.append("LINK census: " + ", ".join(
        f"{r[0]}/{r[1]}={r[2]}" for r in facts["links"]) or "none")
    lines.append("")
    lines.append("Return the JSON array now.")
    return "\n".join(lines)


def call_llm(prompt: str, timeout: int = 300, attempts: int = 3):
    PROMPT_DIR.mkdir(parents=True, exist_ok=True)
    last_err = ""
    for attempt in range(1, attempts + 1):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        inf = PROMPT_DIR / f"rel_{stamp}.in.txt"
        outf = PROMPT_DIR / f"rel_{stamp}.out.txt"
        inf.write_text(prompt, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, str(WRAPPER), "--in-file", str(inf),
                 "--out-file", str(outf), "--source", "cloud"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout)
            if proc.returncode != 0:
                last_err = f"wrapper exit {proc.returncode}"
            elif outf.exists():
                resp = outf.read_text(encoding="utf-8").strip()
                if resp:
                    return resp, None
                last_err = "empty response"
            else:
                last_err = "no output file"
        except subprocess.TimeoutExpired:
            last_err = f"timeout after {timeout}s"
        finally:
            for f in (inf, outf):
                try:
                    f.unlink()
                except OSError:
                    pass
        if attempt < attempts:
            print(_safe(f"  attempt {attempt} failed ({last_err}); retrying"))
    return "", last_err


def _extract_json(text: str):
    t = text.strip()
    if t.startswith("```"):
        t = "\n".join(ln for ln in t.splitlines()
                      if not ln.strip().startswith("```")).strip()
    s, e = t.find("["), t.rfind("]")
    if s < 0 or e <= s:
        raise ValueError(f"no JSON array: {t[:150]!r}")
    return json.loads(t[s:e + 1])


def run(document_id: str, dry_run: bool) -> int:
    # structural read-only: this stage CANNOT write the ledger
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        facts = load_facts(conn, document_id)
        if not facts:
            print(_safe(f"  ERROR: document {document_id} not found"))
            return 2
        # map each synapse to its group kinds (peer evidence)
        gmap: dict[str, list] = {}
        for s in facts["synapses"]:
            gmap[s["synapse_id"]] = []
        rows = conn.execute(
            """SELECT m.member_id, s.group_kind FROM group_member m
               JOIN synapse_group s ON s.group_id = m.group_id
               WHERE m.member_kind = 'synapse'""").fetchall()
        syn_ids = {s["synapse_id"] for s in facts["synapses"]}
        for r in rows:
            if r["member_id"] in syn_ids:
                gmap[r["member_id"]].append(r["group_kind"])
        facts["_group_by_syn"] = gmap

        print(_safe(f"  document : {facts['name']} ({document_id})"))
        print(f"  ledger   : {len(facts['synapses'])} synapses, "
              f"{len(facts['groups'])} groups (read-only connection)")
        if not facts["synapses"]:
            print(_safe("  BAD — empty ledger"))
            return 1

        prompt = build_prompt(facts)
        resp, err = call_llm(prompt)
        if err:
            print(_safe(f"  REFUSED — model call failed: {err}"))
            return 1
        try:
            rows_out = _extract_json(resp)
        except (ValueError, json.JSONDecodeError) as exc:
            print(_safe(f"  REFUSED — unusable JSON: {exc}"))
            return 1

        problems = []
        seen = set()
        # ACCOUNTING derived by Python — the model no longer returns these (an earlier
        # round failed 3/7 documents with the model contradicting the stored parent field;
        # the fix was removing a field it had no business deciding, not re-prompting).
        parent_of = {s["synapse_id"]: s["parent_synapse_id"] for s in facts["synapses"]}
        is_parent_ids = {p for p in parent_of.values() if p}
        # Claims are referenced by #number (measured defect: the model mis-transcribed
        # 'S_8a69306906ad4799' as 'S_8a6936ad4799' — dropped four hex chars — and FX2b
        # failed twice at this stage). Python maps ref -> id; an unmapable ref stays a
        # VISIBLE violation, never a silent pass. `synapse_id` still accepted if the
        # model returns one, but the prompt only advertises refs.
        ref_order = [s["synapse_id"] for s in facts["synapses"]]
        for r in rows_out:
            sid = r.get("synapse_id")
            if sid is None:
                ref = r.get("ref")
                # The model answers refs in three shapes — int 4, '4', '#4' (the string
                # form gated FX7 in the raw run: UNMAPPABLE_REF:'#4' — measured 2026-10-29).
                # All three name the same row; normalize, never guess beyond that.
                if isinstance(ref, str) and ref.lstrip("#").isdigit():
                    ref = int(ref.lstrip("#"))
                sid = (ref_order[ref - 1]
                       if isinstance(ref, int) and 1 <= ref <= len(ref_order)
                       else f"UNMAPPABLE_REF:{ref!r}")
                r["synapse_id"] = sid   # normalize once: the write path reads this key
            if sid not in syn_ids:
                problems.append(f"unknown synapse ref/id {sid!r}")
                continue
            seen.add(sid)
            if r.get("peer_class") not in PEER_CLASSES:
                problems.append(f"{sid}: peer_class {r.get('peer_class')!r} not in closed set")
            if not (r.get("reason") or "").strip():
                problems.append(f"{sid}: no reason")
            if "nesting_class" in r or "is_parent" in r:
                problems.append(
                    f"{sid}: returned nesting_class/is_parent — accounting fields, "
                    f"not classification (see prompt)")
        missing = [s["synapse_id"] for s in facts["synapses"]
                   if s["synapse_id"] not in seen]
        if missing:
            problems.append(f"{len(missing)} synapses unclassified")

        print(f"\n  --- accounting ---")
        if problems:
            print(_safe(f"    VIOLATIONS ({len(problems)}):"))
            for p in problems[:10]:
                print(_safe(f"      - {p}"))
            print(_safe("\n  RESULT: FAIL — classification not auditable. Nothing written."))
            return 3

        peers: dict[str, int] = {}
        nests: dict[str, int] = {}
        for s in facts["synapses"]:
            nest = "nested" if s["parent_synapse_id"] else "top_level"
            nests[nest] = nests.get(nest, 0) + 1
        for r in rows_out:
            peers[r["peer_class"]] = peers.get(r["peer_class"], 0) + 1
        print(f"    ok  every synapse classified; peer_class closed; nesting derived")
        print(f"    peer_class    : {peers}  (model's judgment)")
        print(f"    nesting_class : {nests}   is_parent: {len(is_parent_ids)}  "
              f"(accounting from the parent field)")

        if dry_run:
            print(f"\n  DRY RUN — nothing written.")
            return 0

        OUT_DIR.mkdir(parents=True, exist_ok=True)
        slug = _slug(facts["name"])
        out_path = OUT_DIR / f"13_relations_{slug}.jsonl"
        now = datetime.now(timezone.utc).isoformat()
        with out_path.open("w", encoding="utf-8") as fh:
            for r in rows_out:
                # derived accounting rides alongside the model's judgment so the
                # artifact is the complete classification
                fh.write(json.dumps({
                    "stage": "13", "at": now, "document_id": document_id, **r,
                    "nesting_class": "nested"
                    if parent_of.get(r["synapse_id"]) else "top_level",
                    "is_parent": r["synapse_id"] in is_parent_ids},
                    ensure_ascii=False) + "\n")
        n = sum(1 for _ in out_path.open(encoding="utf-8"))
        print(f"\n  --- written ---")
        print(f"    artifact : {out_path.name} ({n} records) — ledger untouched")
        if n != len(rows_out):
            print(f"\n  RESULT: FAIL — {n} for {len(rows_out)} computed")
            return 1
    finally:
        conn.close()

    print(f"\n  RESULT: PASS")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--document", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    return run(args.document, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())