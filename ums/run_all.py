"""Run stage 01 end to end from nothing, then verify against the live database.

The "built vs used" discipline applied to this directory: one command proves the schema
can be rebuilt from the document and that it reproduces the running system's vocabularies.
Nothing here is asserted — every count is measured and compared.

STAGE 01 IS ONE SCRIPT. An earlier version of this runner called three separate scripts
(extract, build, seed) because that is how the work was originally split. The spec's SHOULD
says "a single schema script," and init_db.py now does all three jobs in one place, so this
runner calls it once. The old scripts are kept only because verify_seed.py compares against
them; they are not part of the stage.

Exit 0 only when every step passes.

Usage:  py run_all.py            # full run, rebuilding ums/db/ums.db
        py run_all.py --keep     # leave an existing ums.db in place (no --force)
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable

STEPS = [
    # NO --force by default. --force DELETES the database, which destroys every frozen
    # document and every ledger row. Measured: running this once wiped 7 documents and 94
    # spans from ums.db. A pipeline runner must never destroy the ledger as a side effect of
    # checking that the schema is correct. The default inspects and repairs in place; use
    # --rebuild when a genuine rebuild is what you want.
    ("01 init_db — build + seed from SCHEMA.md", ["init_db.py"]),
    ("02 verify seed matches live DB", ["verify_seed.py"]),
    ("03 audit doc claims vs db", ["audit_doc.py"]),
    ("04 check doc table coverage", ["check_coverage.py"]),
]

# --rebuild opts IN to the destructive path. It backs up first (init_db does that), but it
# still replaces the database, so it is never the default.
STEPS_REBUILD = [
    ("01 init_db — rebuild from SCHEMA.md", ["init_db.py", "--force"]),
] + STEPS[1:]


def _emit(text: str, stream) -> None:
    """Write child output to a stream without ever raising on an unmappable glyph.

    A traceback in the runner is worse than a cosmetic glyph loss: it looks like the step
    failed when the step succeeded. So encode to the stream's own encoding with
    replacement, and fall back to a sanitised ASCII write if that still fails.
    """
    try:
        stream.write(text)
    except UnicodeEncodeError:
        enc = getattr(stream, "encoding", None) or "ascii"
        stream.write(text.encode(enc, "replace").decode(enc, "replace"))
    except Exception:
        stream.write(text.encode("ascii", "replace").decode("ascii"))


def main() -> int:
    steps = STEPS_REBUILD if "--rebuild" in sys.argv else STEPS
    results = []
    for label, args in steps:
        print("=" * 78)
        print(f"  {label}")
        print("=" * 78)
        proc = subprocess.run(
            [PY] + args, cwd=str(HERE), capture_output=True, text=True,
            encoding="utf-8", errors="replace",
        )
        # The child's output carries the spec's typographic characters (em dashes, arrows).
        # On a cp1252 console sys.stdout raises UnicodeEncodeError on those, which would
        # crash the runner AFTER the step already ran — turning a passing step into a
        # traceback. Encode with replacement so a cosmetic glyph never fakes a failure.
        _emit(proc.stdout, sys.stdout)
        if proc.stderr.strip():
            _emit(proc.stderr, sys.stderr)
        results.append((label, proc.returncode))

    print("=" * 78)
    print("  SUMMARY")
    print("=" * 78)
    failed = 0
    for label, code in results:
        status = "PASS" if code == 0 else f"FAIL (exit {code})"
        if code != 0:
            failed += 1
        print(f"    {status:<16} {label}")
    print(f"\n  {len(results) - failed}/{len(results)} steps passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
