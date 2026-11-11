"""THE GATE — prove PIPELINE.md was read before a code change is allowed.

The owner's standing complaint across sessions: "agent would claim 'I found the problem'
and would talk as if it fixed it, but it took no action"; "agent would do so many deep dives
that go for an hour, then no apparent improvement"; "it tried too hard to hard-code grammar
rules... and it continually ignored me"; "it did not give me frequent status updates."

The root cause named by the owner: agents do not read the spec. An instruction to "remember
to read PIPELINE.md" fails because instructions to remember fail — that is what already
happened, repeatedly. So this gate does not instruct. It MEASURES.

DESIGN PRINCIPLE — this gate is accounting, not language. It never decides what a change
should be. It answers four mechanical questions:

  1. Has the spec been read in THIS session?      (a receipt with a spec hash)
  2. Is the file being changed authorized?        (the spec's script list)
  3. Is the change's claimed MUST invariant real? (a named section of the spec)
  4. Is there a recorded status update?           (visibility the owner asked for)

Any "no" blocks. The gate cannot be argued with, because it checks bytes and hashes, not
intentions.

USAGE
    py spec_gate.py read                 # record that you read the spec (writes a receipt)
    py spec_gate.py check <file> [--must "step 06 MUST"] [--why "reason"]
    py spec_gate.py status               # what the gate currently knows
    py spec_gate.py audit                # is the codebase authorized? (gen-1 was 83 vs 16; now: ums)

The receipt binds to the spec's SHA256 AND to a time budget. Both must hold.

WHY A TIME BUDGET AND NOT JUST A HASH. The owner's diagnosis: "AFTER about 30 minutes of
coding, the tech spec falls out of context. and its compressed. we have to keep it in HOT
memory. by continually reading it." A hash only catches the spec changing on disk. It does
not catch the spec being evicted from the agent's working memory and replaced by a lossy
summary — which is the failure that actually happens. A summary of a spec is how "no word
lists in Python" became "a small dep-label map is fine, it's structure." So the receipt
expires after HOT_MINUTES, and every code change after that requires re-reading.

The gate cannot detect whether the agent truly read the file — it can only require that a
fresh read happened. That is enough, because a fresh read is the only mechanism that
actually restores hot memory. The check is mechanical: has a read happened recently, and
does the hash still match.
"""
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SPEC = ROOT / "big_picture_docs" / "PIPELINE.md"
CODE = HERE  # 2026-10-31 purge: gen-1 code\ retired to git history; the gate audits THIS folder (a deleted folder would pass vacuously)
RECEIPT = HERE / ".spec_receipt.json"
LOG = HERE / ".change_log.jsonl"

# How long a read stays valid. The owner measured ~30 minutes before the spec falls out of
# context and comes back compressed. 25 minutes leaves margin so a change is never made on a
# memory that has already decayed. Override with SPEC_GATE_MINUTES for a longer session.
HOT_MINUTES = int(os.environ.get("SPEC_GATE_MINUTES", "25"))

# The 16 authorized scripts from PIPELINE.md's "The two lanes and the script list",
# under the filenames this build uses (owner decision 2026-10-28: ums\ with spec
# filenames). Anything not here "is not part of the pipeline" — the spec's own words.
AUTHORIZED = {
    "init_db.py": "01 schema",
    "normalize_markup.py": "01.5 normalize",
    "ingest_document.py": "02 ingest",
    "defluffer.py": "02.5 defluff",
    "entity_alias_map.py": "03 alias_map",
    "reference_resolve.py": "03.5 reference_resolve",
    "predication_extract.py": "04 burst",
    "compose.py": "05 compose",
    "synapse_builder.py": "06 synapses",
    "validate_pipeline.py": "07 validate",
    "materialize_sqlite.py": "08 materialize",
    "canonical_ground.py": "08.5 canonical_ground",
    "inspect_corpus.py": "09 inspect",
    "rehydrate.py": "10 rehydrate",
    "relation_map.py": "13 relation_map",
    "round_trip.py": "RT round_trip",
    "run_pipeline.py": "orchestrator",
    # tabular T-series — authorized by big_picture_docs/TABULAR_PIPELINE_SPEC.md
    "t01_describe.py": "T01 descriptor validate",
    "t02_snapshot.py": "T02 snapshot freeze",
    "t03_map.py": "T03 record/hub map",
    "t04_validate.py": "T04 guards",
    "t06_roundtrip.py": "T06 row round-trip",
    "gen_tabular_fixtures.py": "T00 tabular fixture generator (same descriptor, two consumers)",
}

# Files the spec explicitly says to KEEP — correct patterns, not violations.
KEEP = {
    "morphology.py": "declarative grammar-as-data (data interpreter, not hardcoded English)",
    "realise.py": "LLM-driven language realisation from a spec",
    "init_db.py": "schema vocabulary module — allowed to name its own values",
    "llm_wrapper.py": "the ONLY LLM egress point",
    "language.py": "language selection, UD alias mapping",
    "ledger_yaml.py": "ledger -> YAML view",
    "rehydrate_prompt.py": "prompts for the legacy YAML lane",
}

# Support modules the spec implies but does not name as pipeline steps. These are
# infrastructure — they do not transform meaning. Listed so the gate does not flag them
# as unauthorized, but each needs a reason recorded or it becomes the long tail.
SUPPORT = {
    "ums_contract.py": "schema contract validation",
    "evidence.py": "evidence rows helper",
    "joins.py": "join helpers",
    "dict_search.py": "dictionary search (owner-authorized mechanical noise filter STOP_FRAGS)",
    "stanza_morph.py": "Stanza morphology enrichment",
    # --- ums-lane gate + instruments + ops helpers (2026-10-31: audited live) ---
    "spec_gate.py": "the gate itself (this file)",
    "check_ledger_equiv.py": "L9 ledger-equivalence instrument (read-only)",
    "check_variance.py": "stage determinism instrument (read-only)",
    "check_ablation.py": "ablation instrument (read-only)",
    "check_coverage.py": "coverage instrument (read-only)",
    "verify_seed.py": "seed verification (read-only)",
    "verify_ingest.py": "ingest verification (read-only)",
    "run_all.py": "batch runner (no meaning transform)",
    "burst_all.py": "batch runner stage 04 (no meaning transform)",
    "alias_all.py": "batch runner stage 03 (no meaning transform)",
    "defluff_all.py": "batch runner stage 02.5 (no meaning transform)",
    "compose_all.py": "batch runner stage 05 (no meaning transform)",
    "ref_all.py": "batch runner stage 03.5 (no meaning transform)",
    "syn_all.py": "batch runner stage 06 (no meaning transform)",
    "rehy_all.py": "batch runner stage 10 (no meaning transform)",
    "remediate.py": "operator-invoked ledger remediation",
    "burst_retry.py": "operator-invoked stage-04 retry helper",
    "migrate_lane_delta.py": "schema delta migration (one-shot)",
    "measure_claims.py": "measurement (read-only)",
    "measure_live.py": "measurement (read-only)",
    "measure_rundb.py": "measurement (read-only)",
    "measure_usage.py": "measurement (read-only)",
    "measure_writes.py": "measurement (read-only)",
    "audit_doc.py": "document audit (read-only)",
    "list_tables.py": "schema listing (read-only)",
    "classify_code.py": "code classification aid (read-only)",
}


def spec_hash() -> str:
    return hashlib.sha256(SPEC.read_bytes()).hexdigest()


def spec_sections() -> dict[str, str]:
    """Map every '### ' or '#### ' heading to its line number, for --must validation."""
    text = SPEC.read_text(encoding="utf-8")
    out = {}
    for i, line in enumerate(text.splitlines(), 1):
        m = re.match(r"^#{2,4}\s+(.+)$", line)
        if m:
            out[m.group(1).strip()] = str(i)
    return out


def cmd_read() -> int:
    if not SPEC.exists():
        print(f"ERROR: {SPEC} not found.")
        return 2
    text = SPEC.read_text(encoding="utf-8")
    words = len(text.split())
    sections = spec_sections()
    now = datetime.now(timezone.utc)
    receipt = {
        "spec_path": str(SPEC),
        "spec_sha256": spec_hash(),
        "read_at": now.isoformat(),
        "expires_at": (now.timestamp() + HOT_MINUTES * 60),
        "words": words,
        "sections": len(sections),
        "pid": os.getpid(),
    }
    RECEIPT.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(f"  RECEIPT WRITTEN — {SPEC.name} read")
    print(f"    sha256   : {receipt['spec_sha256'][:16]}...")
    print(f"    words    : {words:,}")
    print(f"    sections : {len(sections)}")
    print(f"    read at  : {receipt['read_at']}")
    print(f"    expires  : {datetime.fromtimestamp(receipt['expires_at'], timezone.utc).isoformat()}")
    print(f"    hot window: {HOT_MINUTES} minutes")
    print(f"    receipt  : {RECEIPT}")
    print()
    print("  The gate permits code changes for the next %d minutes." % HOT_MINUTES)
    print("  After that, the spec has fallen out of hot memory — re-read it.")
    print("  If PIPELINE.md changes on disk, the receipt goes stale immediately.")
    return 0


def load_receipt() -> dict | None:
    if not RECEIPT.exists():
        return None
    try:
        return json.loads(RECEIPT.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def staleness(receipt: dict) -> tuple[bool, str]:
    """Is the receipt stale? Returns (stale, reason).

    Two independent ways a receipt dies, and BOTH must be checked because they
    catch different failures:
      1. HASH — PIPELINE.md changed on disk. The spec I read is not the spec now.
      2. TIME — the hot window elapsed. The spec on disk is unchanged, but the
         agent's working memory has been compressed and what remains is a lossy
         summary. This is the failure the owner measured at ~30 minutes, and it
         is the one a hash can never catch: nothing changed on disk.
    A gate that checks only the hash is exactly the gate that let this bug
    through the first time (found by test 4, 2026-10-27).
    """
    current = spec_hash()
    if current != receipt.get("spec_sha256"):
        return True, "PIPELINE.md changed since the receipt was written (hash mismatch)"
    expires = receipt.get("expires_at")
    if expires is None:
        # A receipt with no expiry predates the time budget — treat as stale.
        return True, "receipt has no expiry (written before the hot window existed)"
    now = datetime.now(timezone.utc).timestamp()
    if now > float(expires):
        mins = (now - float(expires)) / 60.0
        return True, f"hot window expired {mins:.1f} min ago — the spec has fallen out of hot memory"
    return False, ""


def cmd_status() -> int:
    receipt = load_receipt()
    if not receipt:
        print("  NO RECEIPT — the spec has not been read in this session.")
        print("  Run: py spec_gate.py read")
        return 1

    current = spec_hash()
    stale, reason = staleness(receipt)
    now = datetime.now(timezone.utc).timestamp()
    remaining = (float(receipt.get("expires_at", 0)) - now) / 60.0
    print(f"  receipt  : {RECEIPT}")
    print(f"  read at  : {receipt['read_at']}")
    print(f"  words    : {receipt['words']:,}")
    print(f"  sections : {receipt['sections']}")
    print(f"  spec now : {current[:16]}...")
    print(f"  spec then: {receipt['spec_sha256'][:16]}...")
    print(f"  remaining: {remaining:.1f} min of the {HOT_MINUTES} min hot window")
    print(f"  STALE    : {stale}")
    if stale:
        print(f"\n  STALE REASON: {reason}")
        print("  Re-read the spec and run 'py spec_gate.py read' before coding.")
        return 1
    print("\n  Receipt is current. Code changes are permitted.")
    return 0


def cmd_check(file_arg: str, must: str | None, why: str | None) -> int:
    problems = []

    # 1. receipt present, hash current, and hot window unexpired
    receipt = load_receipt()
    if not receipt:
        problems.append("no read receipt — run 'py spec_gate.py read' first")
    else:
        stale, reason = staleness(receipt)
        if stale:
            problems.append(f"read receipt is STALE — {reason}")

    # 2. file authorized
    name = Path(file_arg).name
    authorized = name in AUTHORIZED or name in KEEP or name in SUPPORT
    if not authorized:
        problems.append(
            f"{name} is NOT on the spec's script list. "
            f"PIPELINE.md says 'Anything not on this list is not part of the pipeline.' "
            f"Either justify it as SUPPORT or do not build it."
        )

    # 3. the MUST invariant named must be a real section of the spec
    if must:
        sections = spec_sections()
        # allow "step 06 MUST", "The step contract", "F1", etc. by substring match
        needle = must.lower()
        hits = [h for h in sections if needle in h.lower()]
        if not hits:
            problems.append(
                f"--must '{must}' does not name a section of PIPELINE.md. "
                f"The invariant you claim to be satisfying must be citable."
            )
        else:
            print(f"  MUST section resolved: {hits[0]} (line {sections[hits[0]]})")
    else:
        problems.append("--must not supplied — name the spec section whose invariant this satisfies")

    # 4. a reason is recorded
    if not why or not why.strip():
        problems.append("--why not supplied — say in one sentence what this change does")

    if problems:
        print("  GATE: BLOCKED")
        for p in problems:
            print(f"    - {p}")
        return 1

    # authorized: log it
    entry = {
        "at": datetime.now(timezone.utc).isoformat(),
        "file": name,
        "step": AUTHORIZED.get(name, KEEP.get(name, SUPPORT.get(name, "?") )),
        "must": must,
        "why": why,
        "spec_sha256": receipt["spec_sha256"],
    }
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    print(f"  GATE: PERMITTED — {name} ({entry['step']})")
    print(f"    logged to {LOG}")
    return 0


def cmd_audit() -> int:
    files = sorted(p.name for p in CODE.glob("*.py"))
    dev = [f for f in files if f.startswith(("_hunt", "_probe", "_measure", "_scan", "_regex", "_grammar", "_inventory", "_role", "_remove", "_verify"))]
    authorized = [f for f in files if f in AUTHORIZED]
    keep = [f for f in files if f in KEEP]
    support = [f for f in files if f in SUPPORT]
    other = [f for f in files if f not in AUTHORIZED and f not in KEEP and f not in SUPPORT and f not in dev]

    print(f"  total .py files : {len(files)}")
    print(f"  spec scripts    : {len(authorized)}")
    print(f"  KEEP (spec says) : {len(keep)}")
    print(f"  SUPPORT          : {len(support)}")
    print(f"  dev tooling      : {len(dev)}")
    print(f"  UNCATEGORIZED    : {len(other)}\n")

    if other:
        print("  --- files the spec does not authorize ---")
        for f in sorted(other):
            size = (CODE / f).stat().st_size
            print(f"    {f:<42} {size:>9,}b")
        print()
        print("  Each needs a reason to exist under the spec's script list.")
        print("  The spec's warning: 'The codebase grew to 83 modules because each failure")
        print("  was answered by adding an English-specific rule.'")
        return 1
    print("  RESULT: every file is authorized.")
    return 0


def cmd_guard() -> int:
    """The fail-closed precondition. Exit 0 only if the spec is HOT.

    This is the piece that makes the gate unignorable. A reminder is text an
    agent can rationalize past; a guard is an exit code that stops the work.
    Any long coding session should prefix its commands with this, or call it as
    the first action of a work round:

        py spec_gate.py guard && py run_pipeline.py ...   (cwd: ums\\)

    If the spec has gone cold — hash changed or hot window elapsed — guard
    returns 1 and prints the exact refresh command. It cannot read the spec for
    you, but it can refuse to let you proceed as though you had.

    Deliberately NO output on success unless -v is passed: a guard that chatters
    every invocation becomes noise an agent learns to ignore, which is the same
    failure it is meant to prevent.
    """
    verbose = "-v" in sys.argv or "--verbose" in sys.argv
    receipt = load_receipt()
    if not receipt:
        print("  SPEC COLD — no read receipt exists.")
        print("  The spec has not been read in this session. Run:")
        print("      py spec_gate.py read")
        return 1
    stale, reason = staleness(receipt)
    if stale:
        print(f"  SPEC COLD — {reason}")
        print("  Re-read big_picture_docs\\PIPELINE.md, then run:")
        print("      py spec_gate.py read")
        return 1
    if verbose:
        now = datetime.now(timezone.utc).timestamp()
        remaining = (float(receipt["expires_at"]) - now) / 60.0
        print(f"  SPEC HOT — {remaining:.1f} min remaining in the hot window.")
    return 0


def main() -> int:
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0

    cmd = args[0]
    if cmd == "read":
        return cmd_read()
    if cmd == "status":
        return cmd_status()
    if cmd == "audit":
        return cmd_audit()
    if cmd == "guard":
        return cmd_guard()
    if cmd == "check":
        if len(args) < 2:
            print("ERROR: check needs a file argument")
            return 2
        must = why = None
        rest = args[2:]
        for i, a in enumerate(rest):
            if a == "--must" and i + 1 < len(rest):
                must = rest[i + 1]
            if a == "--why" and i + 1 < len(rest):
                why = rest[i + 1]
        return cmd_check(args[1], must, why)

    print(f"ERROR: unknown command '{cmd}'. Try: read | check | status | guard | audit")
    return 2


if __name__ == "__main__":
    sys.exit(main())
