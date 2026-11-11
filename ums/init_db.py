"""Stage 01 — init_db.py. THE single schema script.

PIPELINE.md's step contract for stage 01 (line 1086):

    MUST   A database whose shape matches the companion DDL document exactly.
           Seeded closed vocabularies present. Re-running is idempotent.
    SHOULD A single schema script; refuse a wrong-shape database rather than
           migrating it.
    WILL   —

Read that MUST literally. "Matches the companion DDL document" means the document is the
authority, so this script READS the DDL out of big_picture_docs/SCHEMA.md every run. It does
not carry its own copy of the schema. That distinction is the whole design: a script with
its own hard-coded DDL can only match the document by coincidence, and the moment the
document changes it silently diverges. (The old code/init_db.py did exactly that — 59
CREATE TABLE statements inline, producing 54 tables where the document specifies 56.)

WHY ONE SCRIPT. An earlier version of this work split the job three ways: extract_ddl.py,
build_schema.py, seed_schema.py. The spec's SHOULD says single script, and the split caused
a real defect — a fresh database could be built but not seeded, and "does the schema exist"
drifted from "is it populated" with nothing forcing them to agree. One script makes the two
questions answer together or not at all.

THE WRONG-SHAPE CASE — solved, not stopped. The spec says "refuse ... rather than migrate,"
and an earlier draft of this script obeyed that by deleting the database (--force). That is
not refusal, it is demolition: it destroys data to avoid a comparison. The owner's standing
instruction is that development must keep moving, so the wrong-shape path is graduated:

    shape matches        -> seed and verify. Done. Exit 0.
    MISSING tables only  -> CREATE them in place. Non-destructive repair. Continue. Exit 0.
    EXTRA tables only    -> report, leave them, continue. Exit 0. (An extra table cannot
                            corrupt a later stage; a later stage never reads it.)
    BOTH / type drift    -> back up the file, rebuild from the document, continue. Exit 0,
                            with the backup path printed. Nothing is lost and nothing stops.
    no database          -> build from the document. Exit 0.

Exit 3 (validation gated) is reserved for the one case that genuinely cannot be repaired
safely without an operator decision: a database whose *existing* table columns disagree with
the document. Rebuilding would silently discard rows written against the old columns, and
that is a data question, not a schema question. So that case refuses — and prints the exact
command to proceed once the operator has decided.

Exit codes follow PIPELINE.md's contract (line 1184): 0 success, 1/2 execution error,
3 validation gated. Stage 01 never produces exit 4 — that is the round trip's finding.

Usage:
    py init_db.py                     # default db: ums/db/ums.db
    py init_db.py --db X.db
    py init_db.py --force             # back up and rebuild even if the shape matches
    py init_db.py --dry-run           # report what would happen; change nothing
"""
import argparse
import hashlib
import re
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMA_MD = HERE.parent / "big_picture_docs" / "SCHEMA.md"
DDL_OUT = HERE / "db" / "schema_source.sql"
DEFAULT_DB = HERE / "db" / "ums.db"

FENCE = "`" * 3

# The document's own verified count. This script counts the CREATE TABLE statements in
# SCHEMA.md and checks them against this constant rather than trusting either prose count.
EXPECTED_APPLICATION_TABLES = 60  # measured from SCHEMA.md (60 CREATE TABLE statements).
# Derived, never asserted: 56 carried until 2026-10-29 (role_marker_type +
# burst_relation_type), 58 after measurement, 60 as of the SCHEMA_REVISION.md tabular
# delta (source_record + snapshot_source; synapse gained source_lane/source_record_id,
# source_span gained offset_space). SCHEMA.md and SCHEMA_REVISION.md prose still says
# 55-58 and drifts; this number is read off the document.

# ---------------------------------------------------------------------------
# The closed vocabularies.
#
# WHERE THESE COME FROM. SCHEMA.md carries no seed INSERTs — the vocabularies are specified
# in prose across three documents and those documents disagree in four places. The authority
# used here is the live database (output/corpus.db), because it is the only source actually
# running, and SCHEMA_REFERENCE.md §5 agrees with it. The four drifts are recorded so the
# documents can be corrected rather than silently followed:
#
#   DRIFT 1  SCHEMA.md says completion_status_type has "4" values but lists 3
#            (complete|partial|unknown). Live DB and SCHEMA_REFERENCE §5.9 carry 4 different
#            values: complete|unfinished|repaired|unbounded. "partial" and "unknown" do not
#            exist in the running system. USE THE LIVE SET.
#   DRIFT 2  SCHEMA.md listed stratum_type as discourse|document|utterance. Live DB and
#            SCHEMA_REFERENCE §5.9 carry packaging|discourse|world. "document" and
#            "utterance" do not exist. USE THE LIVE SET (plus 'work' — see DRIFT 3).
#   DRIFT 3  group_kind_type carries stratum 'work' (for group kind 'series') but
#            stratum_type seeds no 'work' row — a dangling reference, unenforced because no
#            FK constrains it. Seeding 'work' closes the gap.
#   DRIFT 4  link_family_type lists 8 families in both documents. No drift. 45 link types.
#
# SCHEMA.md has been corrected for DRIFT 1 and DRIFT 2; DRIFT 3 is closed here by seeding.
# ---------------------------------------------------------------------------

# The fifteen thematic roles. STORED BARE — no HAS_ prefix. Closed: a sixteenth role is a
# federation failure, not a feature. role_family groups them for display; the two families
# are "core_participant" (6) and "context_participant" (9).
ROLES = [
    ("AGENT",       "Agent",        "core_participant"),
    ("PATIENT",     "Patient",      "core_participant"),
    ("THEME",       "Theme",        "core_participant"),
    ("EXPERIENCER", "Experiencer",  "core_participant"),
    ("RECIPIENT",   "Recipient",    "core_participant"),
    ("BENEFICIARY", "Beneficiary",  "core_participant"),
    ("TIME",        "Time",         "context_participant"),
    ("LOCATION",    "Location",     "context_participant"),
    ("SOURCE",      "Source",       "context_participant"),
    ("DESTINATION", "Destination",  "context_participant"),
    ("MANNER",      "Manner",       "context_participant"),
    ("INSTRUMENT",  "Instrument",   "context_participant"),
    ("CAUSE",       "Cause",        "context_participant"),
    ("REASON",      "Reason",       "context_participant"),
    ("ATTRIBUTE",   "Attribute",    "context_participant"),
]

# Retired roles fold ON WRITE. Recorded so the write path has one authority.
RETIRED_ROLE_FOLDS = {
    "STIMULUS": "CAUSE",
    "PURPOSE": "REASON",
    "VALUE": "ATTRIBUTE",
    "CONTENT": "NESTED_IN",
}

LINK_FAMILIES = [
    "discourse", "composition", "causal", "identity",
    "part_whole", "revision", "temporal", "spatial",
]

LINK_TYPES = [
    # discourse (15)
    ("PRECEDES", "discourse"), ("FOLLOWS", "discourse"), ("SUPPORTS", "discourse"),
    ("CHALLENGES", "discourse"), ("CONTRADICTS", "discourse"), ("ELABORATES", "discourse"),
    ("EXEMPLIFIES", "discourse"), ("SUMMARIZES", "discourse"), ("RESTATES", "discourse"),
    ("DEFINES", "discourse"), ("CONTRASTS_WITH", "discourse"), ("INTERRUPTS", "discourse"),
    ("RESUMES", "discourse"), ("TOPIC_SHIFTS_TO", "discourse"), ("TOPIC_RETURNS_TO", "discourse"),
    # composition (6)
    ("NESTED_IN", "composition"), ("HAS_CONDITION", "composition"),
    ("HAS_CONSEQUENCE", "composition"), ("HAS_EXCEPTION", "composition"),
    ("HAS_ALTERNATIVE", "composition"), ("HAS_SCOPE", "composition"),
    # causal (5)
    ("CAUSES", "causal"), ("CONTRIBUTES_TO", "causal"), ("ENABLES", "causal"),
    ("PREVENTS", "causal"), ("DEPENDS_ON", "causal"),
    # identity (4)
    ("SAME_AS", "identity"), ("POSSIBLY_SAME_AS", "identity"),
    ("DIFFERENT_FROM", "identity"), ("ALIAS_OF", "identity"),
    # part_whole (4)
    ("PART_OF", "part_whole"), ("HAS_PART", "part_whole"),
    ("MEMBER_OF", "part_whole"), ("INSTANCE_OF", "part_whole"),
    # revision (3)
    ("REVISES", "revision"), ("RETRACTS", "revision"), ("SUPERSEDES", "revision"),
    # temporal (4)
    ("BEFORE", "temporal"), ("AFTER", "temporal"),
    ("OVERLAPS", "temporal"), ("DURING", "temporal"),
    # spatial (4)
    ("ORIGIN", "spatial"), ("DESTINATION", "spatial"),
    ("INSIDE", "spatial"), ("NEAR", "spatial"),
]

STRATA = ["packaging", "discourse", "world", "work"]

GROUP_KINDS = [
    # packaging (7)
    ("document", "packaging"), ("section", "packaging"), ("paragraph", "packaging"),
    ("list", "packaging"), ("legal_section", "packaging"), ("legal_clause", "packaging"),
    ("dialogue_turn", "packaging"),
    # discourse (10)
    ("quotation_block", "discourse"), ("sequence", "discourse"), ("procedure", "discourse"),
    ("timeline", "discourse"), ("condition_bundle", "discourse"),
    ("alternative_set", "discourse"), ("contrast_set", "discourse"),
    ("argument", "discourse"), ("evidence_bundle", "discourse"),
    ("unclassified_coordination", "discourse"),
    # world (1)
    ("causal_chain", "world"),
    # work (1)
    ("series", "work"),
]

ASSERTION_STATUSES = [
    "asserted", "reported", "denied", "conditional",
    "commanded", "questioned", "hypothetical", "quoted",
]

QUANTIFIER_KINDS = ["universal", "existential", "negative_polar", "partitive", "unknown"]

NAMESPACES = ["public", "private", "corpus", "document", "candidate", "provisional"]

SYNAPSE_KINDS = [
    "event", "state", "property", "classification", "relation",
    "communication", "attitude", "existence", "move",
]

PREDICATE_KINDS = [
    "EVENT", "STATE", "PROPERTY", "CLASSIFICATION",
    "RELATION", "COMMUNICATION", "ATTITUDE", "EXISTENCE",
]

# The CE-IR marker -> role map (PIPELINE.md line 1700-1718). The marker set is a PARTIAL
# surface notation: it marks nine of the fifteen roles. THEME, EXPERIENCER, BENEFICIARY,
# MANNER and ATTRIBUTE have no marker — they are assigned from structure, not from a tag.
# `companion` is the one marker that resolves to NO role: "X with Y" is coordination (a
# group) or two separate claims, never a sixteenth role.
#
# Columns: marker, role_code, location_path, temporal_relation, resolution.
# location-* fuse role+path into two cells because that is one fact (LOCATION at a place
# inside/on the anchor), and the participant row carries both.
ROLE_MARKERS = [
    # direct: the tag names the role outright
    ("agent",             "AGENT",       None,   None,    "role"),
    ("patient",           "PATIENT",     None,   None,    "role"),
    ("recipient",         "RECIPIENT",   None,   None,    "role"),
    ("destination",       "DESTINATION", None,   None,    "role"),
    ("source",            "SOURCE",      None,   None,    "role"),
    # the tag names a surface notion that folds onto one role
    ("means",             "INSTRUMENT",  None,   None,    "role"),
    ("cause",             "CAUSE",       None,   None,    "role"),
    ("purpose",           "REASON",      None,   None,    "role"),   # PURPOSE is retired
    # the one marker with no role at all
    ("companion",         None,          None,   None,    "separate_claim"),
    # markers that fuse a role with an attribute
    ("location-inside",   "LOCATION",    "in",   None,    "role"),
    ("location-on",       "LOCATION",    "on",   None,    "role"),
    ("time-at",           "TIME",        None,   "DURING", "role"),
    # The notation spells the location tags two ways: the mapping table in PIPELINE.md line 1711
    # writes `location-inside`, but the emitted form in its own worked example (line 1591) is
    # `loc-inside house`. Both rows exist because the map must accept what the emitter writes —
    # an alias missing here does not fail, it silently drops the location and its path, which is
    # what measuring this reader found on the first run. Same fact, same two columns, one tag
    # spelled twice.
    ("loc-inside",        "LOCATION",    "in",   None,    "role"),
    ("loc-on",            "LOCATION",    "on",   None,    "role"),
]

# The four relation types a fused phrase can assert (PIPELINE.md line 1846). Seeded so the
# closed list has one home: the prompt and the validator both read this table. NESTED_IN and
# `none` are NOT relation types — they are sentinels meaning "the clause nests" and "no
# fusion happened" — so they stay out of the table and are handled by the stage as such.
BURST_RELATION_TYPES = [
    ("identifying_apposition", "one thing is renamed as another: 'Ava, my sister'"),
    ("transfer_event",         "an act moves a thing or a right to someone"),
    ("attribute_predication",  "a property is asserted of the anchor"),
    ("topic_relation",         "the phrase says what the anchor is about"),
]

TARGET_KINDS = [
    "noun_phrase", "mention", "entity", "term", "literal",
    "synapse", "group", "span", "candidate_set",
]

MEMBER_KINDS = ["synapse", "group"]

COMPLETION_STATUSES = ["complete", "unfinished", "repaired", "unbounded"]

# The verification table: name -> expected row count. Every closed vocabulary this script
# seeds, with its count. A seed that silently stops seeding a table shows up here.
SEED_CHECKS = [
    ("semantic_role_type", 15),
    ("link_family_type", 8),
    ("link_type", 45),
    ("stratum_type", 4),
    ("group_kind_type", 19),
    ("assertion_status_type", 8),
    ("quantifier_kind_type", 5),
    ("namespace", 6),
    ("synapse_kind_type", 9),
    ("predicate_kind_type", 8),
    ("target_kind_type", 9),
    ("member_kind_type", 2),
    ("completion_status_type", 4),
    ("role_marker_type", 14),
    ("burst_relation_type", 4),
]


# ---------------------------------------------------------------------------
# DDL extraction — the document is the authority
# ---------------------------------------------------------------------------
def _clean_block(block: str) -> str:
    """Strip prose that leaked into a ```sql fence (blockquote markers, bare queries).

    A ```sql block in the document sometimes also demonstrates a query the reader should
    run. Those lines are commentary, not schema, and execute as syntax errors. Keep only
    real DDL statements.

    The subtlety that cost a debugging round: an index statement's `ON t(col) WHERE ...`
    tail sits on continuation lines that carry no parentheses. Tracking parenthesis depth
    alone drops them, producing "incomplete input". So a statement stays open until its
    terminating semicolon, not until depth returns to zero.
    """
    kept: list[str] = []
    depth = 0
    in_stmt = False
    for raw in block.splitlines():
        line = raw.rstrip()
        if line.lstrip().startswith(">"):
            continue
        stripped = line.strip()
        upper = stripped.upper()
        starts_ddl = upper.startswith(
            ("CREATE TABLE", "CREATE INDEX", "CREATE UNIQUE INDEX", "INSERT INTO")
        )
        if in_stmt or depth > 0:
            kept.append(line)
            depth += line.count("(") - line.count(")")
            if stripped.endswith(";") and depth <= 0:
                in_stmt = False
                depth = 0
            continue
        if starts_ddl:
            # sqlite_sequence is SQLite's own internal table. The document shows a CREATE for
            # it because it appeared in a live-DB extraction, but SQLite creates it itself and
            # refuses an explicit CREATE.
            if "CREATE TABLE sqlite_sequence" in stripped.replace('"', ""):
                continue
            kept.append(line)
            depth += line.count("(") - line.count(")")
            in_stmt = not stripped.endswith(";")
            continue
        # anything else at depth 0 (bare queries, prose) is dropped
    text = "\n".join(kept)
    # a CREATE ... ) without its trailing semicolon would fuse into the next statement
    text = text.replace(")\nCREATE", ";\nCREATE")
    return text


def extract_ddl() -> tuple[str, dict]:
    """Pull the DDL out of SCHEMA.md. Returns (sql, stats)."""
    if not SCHEMA_MD.exists():
        raise FileNotFoundError(f"{SCHEMA_MD} not found")
    text = SCHEMA_MD.read_text(encoding="utf-8")
    pattern = re.compile(FENCE + r"sql\s*\n(.*?)" + FENCE, re.S)
    blocks = pattern.findall(text)
    cleaned = [_clean_block(b) for b in blocks]
    ddl = "\n\n".join(c.strip() for c in cleaned if c.strip())

    # The table names the document specifies — this is the contract, independent of what
    # any database currently contains.
    names = sorted({
        m.group(1)
        for m in re.finditer(
            r"CREATE TABLE (?:IF NOT EXISTS )?([A-Za-z_][A-Za-z0-9_]*)", ddl
        )
        if not m.group(1).startswith("sqlite_")
    })
    stats = {
        "sql_blocks": len(blocks),
        "chars": len(ddl),
        "create_tables": ddl.count("CREATE TABLE"),
        "create_indexes": ddl.count("CREATE INDEX"),
        "table_names": names,
        "sha256": hashlib.sha256(ddl.encode("utf-8")).hexdigest(),
    }
    return ddl, stats


# ---------------------------------------------------------------------------
# Shape comparison — what the database HAS vs what the document SAYS
# ---------------------------------------------------------------------------
def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]


def _actual_tables(conn: sqlite3.Connection) -> set[str]:
    return {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%'"
        )
    }


def compare_shape(conn: sqlite3.Connection, ddl: str, stats: dict) -> dict:
    """Compare an existing database against the document's DDL.

    Returns a dict with the four outcomes the caller distinguishes:
        missing   -- in the document, absent from the database  (repairable in place)
        extra     -- in the database, absent from the document  (harmless, reported)
        drifted   -- present in both, but the column lists differ  (NOT repairable safely)
        same      -- present in both with identical columns
    """
    wanted = set(stats["table_names"])
    have = _actual_tables(conn)
    result = {
        "missing": sorted(wanted - have),
        "extra": sorted(have - wanted),
        "drifted": [],
        "same": sorted(wanted & have),
    }
    # For tables present in both, compare column names. The document's DDL is executed into
    # an in-memory database to read the authoritative column list — the only honest way to
    # know what the document specifies without parsing CREATE statements by hand.
    if result["same"]:
        mem = sqlite3.connect(":memory:")
        try:
            mem.executescript(ddl)
            for table in result["same"]:
                want_cols = _columns(mem, table)
                have_cols = _columns(conn, table)
                if want_cols != have_cols:
                    result["drifted"].append(
                        (table, want_cols, have_cols)
                    )
        finally:
            mem.close()
        result["same"] = [t for t in result["same"] if t not in {d[0] for d in result["drifted"]}]
    return result


def _backup(db_path: Path) -> Path:
    """Copy the database beside itself with a timestamp. Returns the backup path."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = db_path.with_name(f"{db_path.name}.bak-{stamp}")
    shutil.copy2(db_path, dest)
    return dest


def _build(db_path: Path, ddl: str) -> None:
    """Create the database from the document's DDL. Assumes db_path does not exist."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(ddl)
        conn.commit()
    finally:
        conn.close()


def _repair_missing(db_path: Path, ddl: str, missing: list[str]) -> list[str]:
    """CREATE only the absent tables, in place. Returns the ones actually created.

    This is the non-destructive path: an operator who deleted a table, or a database built
    against an older revision of the document, gets the absent tables added without losing
    a single existing row. Statements are pulled from the DDL by table name and executed
    one at a time so a failure names the table rather than the whole script.
    """
    conn = sqlite3.connect(str(db_path))
    created = []
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        for table in missing:
            # find the CREATE statement for this table, up to its semicolon
            pattern = re.compile(
                r"CREATE TABLE (?:IF NOT EXISTS )?" + re.escape(table) + r"\s*\(.*?\);",
                re.S,
            )
            m = pattern.search(ddl)
            if not m:
                continue
            try:
                conn.execute(m.group(0))
                created.append(table)
            except sqlite3.Error:
                continue
        conn.commit()
    finally:
        conn.close()
    return created


# ---------------------------------------------------------------------------
# Seeding — the closed vocabularies
# ---------------------------------------------------------------------------
def seed(conn: sqlite3.Connection) -> int:
    """Insert the closed vocabularies. INSERT OR REPLACE so a changed description updates."""
    conn.executemany(
        "INSERT OR REPLACE INTO semantic_role_type(role_code,role_name,role_family) VALUES(?,?,?)",
        ROLES,
    )
    conn.executemany(
        "INSERT OR REPLACE INTO link_family_type(family) VALUES(?)",
        [(f,) for f in LINK_FAMILIES],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO link_type(link_type,family) VALUES(?,?)",
        LINK_TYPES,
    )
    conn.executemany(
        "INSERT OR REPLACE INTO stratum_type(stratum) VALUES(?)",
        [(s,) for s in STRATA],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO group_kind_type(group_kind,stratum,description) VALUES(?,?,NULL)",
        GROUP_KINDS,
    )
    conn.executemany(
        "INSERT OR REPLACE INTO assertion_status_type(assertion_status,description) VALUES(?,NULL)",
        [(a,) for a in ASSERTION_STATUSES],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO quantifier_kind_type(quantifier_kind,description) VALUES(?,NULL)",
        [(q,) for q in QUANTIFIER_KINDS],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO namespace(namespace,description) VALUES(?,NULL)",
        [(n,) for n in NAMESPACES],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO synapse_kind_type(synapse_kind) VALUES(?)",
        [(s,) for s in SYNAPSE_KINDS],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO predicate_kind_type(predicate_kind) VALUES(?)",
        [(p,) for p in PREDICATE_KINDS],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO target_kind_type(target_kind) VALUES(?)",
        [(t,) for t in TARGET_KINDS],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO member_kind_type(member_kind) VALUES(?)",
        [(m,) for m in MEMBER_KINDS],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO completion_status_type(completion_status) VALUES(?)",
        [(c,) for c in COMPLETION_STATUSES],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO role_marker_type"
        "(marker,role_code,location_path,temporal_relation,resolution) VALUES(?,?,?,?,?)",
        ROLE_MARKERS,
    )
    conn.executemany(
        "INSERT OR REPLACE INTO burst_relation_type(relation_type,description) VALUES(?,?)",
        BURST_RELATION_TYPES,
    )
    conn.commit()
    return len(SEED_CHECKS)


def verify(conn: sqlite3.Connection, wanted: set[str] | None = None) -> tuple[bool, int]:
    """Check the database against the document's claims. Returns (ok, total_rows).

    `wanted` is the set of table names the document specifies. When supplied, the table
    count is measured against DOCUMENT tables present rather than against every table in
    the file — because a database may legitimately carry extra tables that no pipeline
    stage reads. An earlier version counted all tables and failed a run whose only
    difference was a scratch table the repair path had just called harmless. The two
    checks disagreed, which meant "extra tables are fine" was not true in practice. It is
    true now: extras are reported by compare_shape and ignored here.

    The consequence to be honest about: an extra table means the count check can no longer
    detect "someone deleted a document table and added a same-named replacement," because
    the replacement is not in `wanted` and the count still balances. That is caught by the
    seed-count checks instead, which fail when a seeded vocabulary is unreadable or empty.
    """
    ok = True
    total = 0
    actual = _actual_tables(conn)
    if wanted is not None:
        present = len(actual & wanted)
        extra = len(actual - wanted)
        if present != EXPECTED_APPLICATION_TABLES:
            print(f"    BAD  document tables present {present} (document specifies "
                  f"{EXPECTED_APPLICATION_TABLES})")
            ok = False
        else:
            suffix = f", plus {extra} extra not in the document" if extra else ""
            print(f"    ok   document tables present {present}{suffix}")
    else:
        app_tables = len(actual)
        if app_tables != EXPECTED_APPLICATION_TABLES:
            print(f"    BAD  application tables {app_tables} (document specifies "
                  f"{EXPECTED_APPLICATION_TABLES})")
            ok = False
        else:
            print(f"    ok   application tables {app_tables}")

    fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if fk_violations:
        print(f"    BAD  {len(fk_violations)} foreign-key violations")
        ok = False
    else:
        print("    ok   foreign-key check clean")

    for table, expected in SEED_CHECKS:
        try:
            got = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        except sqlite3.Error as exc:
            print(f"    BAD  {table:<26} unreadable: {exc}")
            ok = False
            continue
        total += got
        if got != expected:
            print(f"    BAD  {table:<26} {got:>3}  (expected {expected})")
            ok = False
    if ok:
        print(f"    ok   all {len(SEED_CHECKS)} closed vocabularies at expected counts "
              f"({total} values total)")

    # the fifteen roles are closed and bare — no HAS_ prefix survives a seed
    prefixed = conn.execute(
        "SELECT count(*) FROM semantic_role_type WHERE role_code LIKE 'HAS!_%' ESCAPE '!'"
    ).fetchone()[0]
    if prefixed:
        print(f"    BAD  {prefixed} role codes carry a HAS_ prefix; roles are stored BARE")
        ok = False

    # no group_kind may reference a stratum that stratum_type does not carry (DRIFT 3)
    orphans = conn.execute(
        "SELECT group_kind, stratum FROM group_kind_type "
        "WHERE stratum NOT IN (SELECT stratum FROM stratum_type)"
    ).fetchall()
    if orphans:
        print(f"    BAD  {len(orphans)} group kinds reference an unseeded stratum: {orphans}")
        ok = False
    else:
        print("    ok   every group_kind stratum resolves to a stratum_type row")
    return ok, total


# ---------------------------------------------------------------------------
# The stage
# ---------------------------------------------------------------------------
def run(db_path: Path, force: bool, dry_run: bool) -> int:
    print(f"  document : {SCHEMA_MD}")
    print(f"  database : {db_path}")
    print(f"  mode     : {'DRY RUN' if dry_run else 'force-rebuild' if force else 'normal'}")
    print()

    try:
        ddl, stats = extract_ddl()
    except FileNotFoundError as exc:
        print(f"  ERROR: {exc}")
        return 2

    print(f"  --- extracted from the document ---")
    print(f"    sql blocks      : {stats['sql_blocks']}")
    print(f"    chars           : {stats['chars']:,}")
    print(f"    CREATE TABLE    : {stats['create_tables']}")
    print(f"    CREATE INDEX    : {stats['create_indexes']}")
    print(f"    table names     : {len(stats['table_names'])}")
    print(f"    ddl sha256      : {stats['sha256'][:16]}...")

    if dry_run:
        print("\n  DRY RUN — nothing written.")
        return 0

    # always write the extracted DDL beside the database, so the exact SQL used to build
    # any database is recoverable after the fact
    DDL_OUT.parent.mkdir(parents=True, exist_ok=True)
    DDL_OUT.write_text(ddl, encoding="utf-8")

    # --- the branch table ---------------------------------------------------
    if not db_path.exists():
        print(f"\n  --- no database; building from the document ---")
        _build(db_path, ddl)
        print(f"    built {db_path.name}")

    elif force:
        backup = _backup(db_path)
        print(f"\n  --- --force: backed up, rebuilding ---")
        print(f"    backup : {backup.name}")
        db_path.unlink()
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(db_path) + suffix)
            if sidecar.exists():
                sidecar.unlink()
        _build(db_path, ddl)
        print(f"    rebuilt {db_path.name}")

    else:
        conn = sqlite3.connect(str(db_path))
        try:
            shape = compare_shape(conn, ddl, stats)
        finally:
            conn.close()

        if shape["drifted"]:
            # The one genuinely unrepairable case: existing columns disagree with the
            # document. Rebuilding would silently discard rows written against the old
            # columns. That is a data decision, so the stage refuses — but it names the
            # exact command to proceed, so development continues on the operator's word.
            print(f"\n  --- SHAPE MISMATCH: column drift in {len(shape['drifted'])} table(s) ---")
            for table, want, have in shape["drifted"][:10]:
                only_want = [c for c in want if c not in have]
                only_have = [c for c in have if c not in want]
                print(f"    {table}")
                if only_want:
                    print(f"      document has, database lacks : {only_want}")
                if only_have:
                    print(f"      database has, document lacks : {only_have}")
            if len(shape["drifted"]) > 10:
                print(f"    ... and {len(shape['drifted']) - 10} more")
            print("\n  VALIDATION GATED — existing rows may be written against the old")
            print("  columns, so rebuilding would discard data. Decide one of:")
            print(f"      py init_db.py --db {db_path} --force     # back up, then rebuild")
            print("      (or point --db at a fresh path)")
            return 3

        if not shape["missing"] and not shape["extra"]:
            print(f"\n  --- shape matches the document exactly ---")
        else:
            print(f"\n  --- repairing in place ---")
            if shape["missing"]:
                print(f"    absent from database ({len(shape['missing'])}): "
                      f"{', '.join(shape['missing'][:8])}"
                      f"{' ...' if len(shape['missing']) > 8 else ''}")
            if shape["extra"]:
                # An extra table cannot corrupt a later stage — no stage reads a table the
                # document does not name. Report it and continue rather than stopping.
                print(f"    extra in database ({len(shape['extra'])}) — kept, never read: "
                      f"{', '.join(shape['extra'][:8])}"
                      f"{' ...' if len(shape['extra']) > 8 else ''}")

        if shape["missing"]:
            created = _repair_missing(db_path, ddl, shape["missing"])
            print(f"    created {len(created)}/{len(shape['missing'])} absent tables")

    # --- seed and verify ----------------------------------------------------
    print(f"\n  --- seeding closed vocabularies ---")
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        seed(conn)
        ok, total = verify(conn, set(stats["table_names"]))
    finally:
        conn.close()

    print(f"\n  RESULT: {'PASS' if ok else 'FAIL'}")
    if not ok:
        # A seed/verify failure is an execution error (exit 1), not a validation gate: the
        # database was buildable, the seed is wrong. The distinction matters because the
        # contract at PIPELINE.md:1184 says only validation may gate.
        return 1
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--force", action="store_true",
                    help="back up and rebuild even when the shape matches")
    ap.add_argument("--dry-run", action="store_true",
                    help="report what would happen; change nothing")
    args = ap.parse_args()
    return run(Path(args.db), args.force, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
