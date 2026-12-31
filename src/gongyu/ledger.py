"""Local assignment evidence, lifecycle decisions, and the derived routing snapshot."""

import math
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import uuid
from collections import Counter
from contextlib import closing, contextmanager, nullcontext
from copy import copy
from datetime import datetime, timedelta, timezone
from difflib import get_close_matches
from itertools import islice
from pathlib import Path
from unicodedata import category

from . import harnesses, herdr, paths
from .guidance import follow
from .ledger_values import OUTCOME_ALIAS
from .scope import HARNESSES, UsageError, saved_record
from .text import printable


KEY = ("harness", "route", "model", "effort", "role")
FLAGS = (("is_primary", "primary"), ("active", "open"), ("reverify", "reverify"),
         ("cooldown", "cooldown"), ("owner_excluded", "excluded"))
MIN_PREFIX = 8
MAX_BYTES = 6000
NOTE_LIMIT = 500
HEADER = "# Routing Matrix\n\n| Role | Harness | Route | Model | Effort | State | Flags |\n|---|---|---|---|---|---|---|\n"
HIDDEN_ROUTE_HINT = "hidden on other routes. Use --all-routes."
SCHEMA = Path(__file__).with_name("schema-v2.sql").read_text(encoding="utf-8")
AGENT_KEY = KEY[:-1]
NOTES_DDL = f"""CREATE TABLE IF NOT EXISTS worker_notes (
    harness TEXT NOT NULL CHECK (trim(harness) <> ''),
    model TEXT NOT NULL DEFAULT '' CHECK (model = '' OR trim(model) <> ''),
    note TEXT NOT NULL CHECK (trim(note) <> '' AND length(note) <= {NOTE_LIMIT}),
    updated_at TEXT NOT NULL CHECK (updated_at <> ''),
    PRIMARY KEY (harness, model)
)"""
WORKERS_DDL = """CREATE TABLE IF NOT EXISTS workers (
    harness TEXT NOT NULL,
    model TEXT NOT NULL,
    effort TEXT NOT NULL,
    permission_mode TEXT,
    PRIMARY KEY (harness, model, effort)
)"""
BUILTIN_ROLES = {
    "lead": ("Coordinate and accept delegated work.", "Check dispatch, approvals, and final verification."),
    "design-consultation": ("Evaluate design choices against requirements.", "Check the trade-offs against primary evidence."),
    "implementation": ("Implement a scoped change.", "Check the diff and run the relevant tests."),
    "code-review": ("Find defects and regressions in code.", "Verify each finding against the code or a reproducer."),
    "doc-authoring": ("Write or revise documentation.", "Check instructions against the actual workflow."),
    "doc-fact-check": ("Verify claims in documentation.", "Check each claim against a primary source."),
    "investigation": ("Determine a cause or establish the current state.", "Trace the conclusion to direct evidence."),
    "live-ops": ("Execute an approved change on a live system.", "Check the target state before and after the change."),
}
BUILTIN_CAPABILITIES = {
    "web-search": ("Find public pages by query with a search tool. Recalled or known URLs do not qualify.",),
    "web-fetch": ("Read the content of a public URL with a fetch tool. Search snippets and shell HTTP clients do not qualify.",),
    "browser": ("Navigate a real browser tab, read its rendered page, and click or type. Fetch tools and tab screenshots alone do not qualify.",),
    "computer-use": ("Observe native OS apps through whole-desktop or window-scoped capture and use native input actions. Browser-tab-only, single-app-locked, and screenshot-only tools do not qualify.",),
    "image-input": ("Interpret a supplied image file as visual input. Metadata, OCR alone, and pixel parsing in code do not qualify.",),
    "image-generation": ("Create a raster image file from a prompt with an image generation tool. SVG, HTML, canvas, and plotting code do not qualify.",),
}


class LedgerError(ValueError):
    def __init__(self, code, message, hint=None):
        super().__init__(message)
        self.code = code
        self.hint = hint


def catalog_spec(table):
    if table == "roles":
        return ("definition", "verification"), BUILTIN_ROLES, "bindings", "role"
    return ("description",), BUILTIN_CAPABILITIES, "harness_capabilities", "capability"


def catalog(db, table):
    columns, packaged, _, _ = catalog_spec(table)
    if db is None:
        return [dict(name=name, builtin=True, **dict(zip(columns, values)))
                for name, values in sorted(packaged.items())]
    rows = []
    for row in db.execute(f"SELECT * FROM {table} ORDER BY name"):
        item = dict(row, builtin=bool(row["builtin"]))
        if not item["builtin"] and item["name"] in packaged:
            item["collision"] = True
        rows.append(item)
    return rows


def ledger_version(db):
    return db.execute("PRAGMA user_version").fetchone()[0]


def migrate_leads(db):
    # Use individual statements so DDL and the caller's write roll back together.
    old = db.execute("SELECT agent_id, updated_at FROM primary_lead").fetchall()
    db.execute("CREATE UNIQUE INDEX agent_harness ON agents(id, harness)")
    db.execute("""CREATE TABLE leads (
        harness TEXT NOT NULL PRIMARY KEY,
        agent_id INTEGER NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (agent_id, harness) REFERENCES agents(id, harness) ON DELETE RESTRICT
    )""")
    db.execute("""INSERT INTO leads SELECT a.harness, p.agent_id, p.updated_at
                  FROM primary_lead p JOIN agents a ON a.id=p.agent_id""")
    if db.execute("SELECT agent_id, updated_at FROM leads").fetchall() != old:
        raise LedgerError("invalid_ledger", "Could not verify the migrated Tech Lead.")
    db.execute("DROP TABLE primary_lead")
    db.execute("PRAGMA user_version=3")


def sync_catalogs(db):
    if ledger_version(db) == 2:
        migrate_leads(db)
    # Optional v2 tables are created only by writers.
    db.execute(NOTES_DDL)
    db.execute(WORKERS_DDL)
    for table in ("roles", "capabilities"):
        rows = {row["name"]: row for row in catalog(db, table)}
        columns, packaged, references, foreign_key = catalog_spec(table)
        for name, values in packaged.items():
            if name not in rows:
                insert(db, table, dict(name=name, builtin=1, **dict(zip(columns, values))))
            elif rows[name]["builtin"] and tuple(rows[name][col] for col in columns) != values:
                fields = ", ".join(f"{col}=?" for col in columns)
                db.execute(f"UPDATE {table} SET {fields} WHERE name=?", (*values, name))
        for name in rows.keys() - packaged.keys():
            if not rows[name]["builtin"]:
                continue
            if db.execute(f"SELECT 1 FROM {references} WHERE {foreign_key}=? LIMIT 1", (name,)).fetchone():
                db.execute(f"UPDATE {table} SET builtin=0 WHERE name=?", (name,))
            else:
                db.execute(f"DELETE FROM {table} WHERE name=?", (name,))


def require_catalog_name(db, table, name, *, args):
    rows = {row["name"]: row for row in catalog(db, table)}
    if name in rows:
        return rows[name]
    is_role = table == "roles"
    kind = "role" if is_role else "capability"
    matches = get_close_matches(name, rows, n=1, cutoff=0 if is_role else 0.6)
    query = "role list" if is_role else "capability list"
    suggestion = f"Did you mean {matches[0]!r}? " if matches else ""
    raise LedgerError("unknown_role" if is_role else "unknown_capability", f"Unknown {kind}: {name!r}.",
                      f"{suggestion}Run {follow(args, query)}.")


def require_new_catalog_use(row, table):
    if row.get("collision"):
        query = "role list" if table == "roles" else "capability list"
        raise LedgerError("catalog_collision", f"Local catalog name {row['name']!r} conflicts with a packaged name.",
                          f"Choose a different name with 'gongyu {query}'.")


def now():
    return datetime.now(timezone.utc)


def timestamp(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def redact(text):
    patterns = (r"\b(?:github_pat_|gh[pousr]_|sk-|xox[baprs]-)[\w-]{8,}", r"\bAKIA[A-Z0-9]{16}\b",
                r"\beyJ[\w-]+\.[\w-]+\.[\w-]+", r"(?i)\b(?:Bearer|Authorization:\s*Basic)\s+[\w/=.+\-]+",
                r'''(?i)\b(?:[\w-]+[_-])?(?:password|passwd|secret|token|api[_-]?key)["']?\s*[=:]\s*(?:"[^"]*"|'[^']*'|[^\s,;]+)''',
                r"(?s)-----BEGIN [^-]*PRIVATE KEY-----.*?(?:-----END [^-]*PRIVATE KEY-----|$)",
                r"(?i)(?<=://)[^/\s:@]+:[^/\s@]+@")
    for pattern in patterns:
        text = re.sub(pattern, "[redacted]", text)
    return text


def writer_sqlite_supported():
    return sqlite3.sqlite_version_info >= (3, 27)


def require_writer_sqlite():
    if not writer_sqlite_supported():
        version = ".".join(map(str, sqlite3.sqlite_version_info))
        raise LedgerError("unsupported_sqlite", f"Ledger writes require SQLite 3.27 or newer. Found {version}.",
                          "Use a Python installation linked to SQLite 3.27 or newer.")


def initial_database():
    require_writer_sqlite()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ledger.db"
        with closing(sqlite3.connect(path)) as db:
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise ValueError("SQLite WAL mode is unavailable")
            db.row_factory = sqlite3.Row
            db.executescript(SCHEMA)
            with db:
                db.execute("BEGIN IMMEDIATE")
                sync_catalogs(db)
        return path.read_bytes()


def database_info(path):
    database = paths.regular(path)
    if database and database.st_nlink != 1:
        raise ValueError(f"Expected an independent ledger file: {path}")
    for suffix in ("-wal", "-shm", "-journal"):
        item = path.with_name(path.name + suffix)
        part = paths.regular(item)
        if part and (part.st_nlink != 1 or database is None):
            raise ValueError(f"Expected an independent ledger file: {item}")
    return database


def check_database_creation(path):
    """Protect a surviving matrix snapshot before either writer initializes a ledger."""
    database = database_info(path)
    if database is None:
        matrix = path.with_name("matrix.md")
        if paths.regular(matrix) is not None:
            header = {line for line in HEADER.splitlines() if line.startswith("|")}
            with matrix.open(encoding="utf-8", errors="replace") as stream:
                for line in stream:
                    line = line.strip()
                    data_row = (line.startswith("|") and line.endswith("|") and line not in header
                                and not re.fullmatch(r"[|:\s-]+", line))
                    # A snapshot can contain only historical bindings hidden by the current-route view.
                    hidden_rows = re.fullmatch(r"[1-9][0-9]* rows? " + re.escape(HIDDEN_ROUTE_HINT), line)
                    if data_row or hidden_rows:
                        raise ValueError(f"Ledger database is missing and routing history may be lost. "
                                         f"Restore {path} or back up {matrix} before proceeding.")
    return database


@contextmanager
def read_database(path):
    """Never create SQLite sidecars in an inspected home, including on an idle WAL database."""
    database_info(path)
    wal = path.with_suffix(".db-wal")

    def signature():
        return [(s.st_ino, s.st_size, s.st_mtime_ns) if (s := paths.entry(p)) else None for p in (path, wal)]

    before = signature()
    with tempfile.TemporaryDirectory() if before[1] else nullcontext() as tmp:
        if tmp:
            copy = Path(tmp) / path.name
            shutil.copyfile(path, copy)
            shutil.copyfile(wal, copy.with_suffix(".db-wal"))
            uri = copy.as_uri() + "?mode=ro"
        else:
            uri = path.as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            validate_database(db, path)
            yield db
        if before != signature():
            raise ValueError("Ledger changed during inspection. Retry the command.")


def validate_database(db, path):
    application = db.execute("PRAGMA application_id").fetchone()[0]
    version = ledger_version(db)
    if application != 0x474F4E47 or version not in (2, 3):
        raise LedgerError("unsupported_schema", f"Ledger {path} has an unsupported schema. Convert it to keep using its history.",
                          "See 'Upgrade from 0.12' in 'gongyu show docs/usage.md'.")
    for table in ("roles", "agents", "bindings", "events", "assignments", "assessments", "transitions",
                  "decisions", "decision_evidence", "harness_settings", "capabilities", "harness_capabilities",
                  "acceptances"):
        db.execute(f"SELECT 1 FROM {table} LIMIT 0")
    expected = "primary_lead" if version == 2 else "leads"
    names = {row[0] for row in db.execute(
        "SELECT lower(name) FROM sqlite_master WHERE type='table' AND lower(name) IN ('primary_lead','leads')")}
    if names != {expected}:
        raise LedgerError("invalid_ledger", f"Unexpected Tech Lead tables in ledger v{version}.")
    condition = "p.id=1" if version == 2 else "p.harness=a.harness"
    references = db.execute(f"""SELECT a.harness, a.route, a.model, a.effort, p.updated_at
        FROM {expected} p LEFT JOIN agents a ON a.id=p.agent_id AND {condition}""")
    for reference in references:
        if reference[0] not in HARNESSES or not all(isinstance(value, str) for value in reference):
            raise LedgerError("invalid_ledger", "Invalid Tech Lead agent or harness reference.")
    if has_worker_notes(db):
        db.execute("SELECT harness, model, note, updated_at FROM worker_notes LIMIT 0")
    if has_workers(db):
        db.execute("SELECT harness, model, effort, permission_mode FROM workers LIMIT 0")


@contextmanager
def write_database(path):
    """Open an existing ledger in a write transaction while the caller holds the home lock."""
    uri = path.as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        validate_database(db, path)
        db.execute("BEGIN IMMEDIATE")
        workers(db)
        yield db


UNREVOKED = "NOT EXISTS (SELECT 1 FROM decisions revoke WHERE revoke.revokes=d.event_id)"
ACTIVE_DECISIONS = f"""d.action IN ('approve-grant','cooldown') AND d.expires_at>:at AND e.created_at<=:at
    AND {UNREVOKED}"""
BINDINGS = """SELECT b.*, g.harness, g.route, g.model, g.effort FROM bindings b JOIN agents g ON g.id=b.agent_id"""
PENDING = "NOT EXISTS (SELECT 1 FROM assessments s WHERE s.attempt_id=a.attempt_id)"
EVENTS = {"assignment": "assignments", "assessment": "assessments", "transition": "transitions", "decision": "decisions"}


def latest_acceptances(db):
    return [dict(row) for row in db.execute("""
        SELECT id, harness, route, launch_mode, result, harness_version, created_at
        FROM acceptances WHERE id IN (
            SELECT MAX(id) FROM acceptances GROUP BY harness, route, launch_mode)
        ORDER BY harness, route, launch_mode""")]


def canonical_utc(raw):
    if not isinstance(raw, str) or not raw.endswith("Z"):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if timestamp(parsed) == raw else None


def diagnostics(local, *, include_acceptances=False, ownership=None):
    path = local / "ledger.db"
    result = dict(exists=False, valid=False, open_attempts=0, matrix_bytes=0, active_decisions=0)
    registered = []
    latest = []
    worker_rows = []
    grants = set()
    routes = {}
    try:
        result["exists"] = paths.regular(path) is not None
        matrix = paths.regular(local / "matrix.md")
        result["matrix_bytes"] = matrix.st_size if matrix else 0
        if result["exists"]:
            with read_database(path) as db:
                result["open_attempts"] = db.execute("SELECT COUNT(*) FROM assignments a WHERE NOT EXISTS "
                    "(SELECT 1 FROM assessments s WHERE s.attempt_id=a.attempt_id)").fetchone()[0]
                at = now()
                for row in db.execute(f"""
                    SELECT d.action, d.actor, d.grant_target, d.attempt_id, e.binding_id, e.created_at, d.expires_at
                    FROM decisions d JOIN events e ON e.id=d.event_id
                    WHERE d.action IN ('approve-grant','cooldown') AND e.kind='decision' AND {UNREVOKED}
                """):
                    created, expires = canonical_utc(row["created_at"]), canonical_utc(row["expires_at"])
                    if created is None or expires is None or not created <= at < expires:
                        continue
                    result["active_decisions"] += 1
                    if (row["action"] == "approve-grant" and row["actor"] == "owner"
                            and row["attempt_id"] is None and row["binding_id"] is None):
                        grants.add(row["grant_target"])
                check = db.execute("PRAGMA quick_check").fetchone()[0]
                if check != "ok":
                    raise ValueError(check)
                routes = configured_routes(db)
                registered = leads(db)
                worker_rows = workers(db, ownership=ownership)
                result["valid"] = True
                if include_acceptances:
                    try:
                        latest = latest_acceptances(db)
                    except sqlite3.Error as exc:
                        # An unreadable drill history does not invalidate an independently verified lead.
                        result.update(valid=False, error=str(exc).split("\n", 1)[0][:256])
        elif ownership:
            workers(None, ownership=ownership)
    except (OSError, sqlite3.Error, ValueError) as exc:
        result.update(valid=False, open_attempts=0, active_decisions=0, error=str(exc).split("\n", 1)[0][:256])
        registered = []
        latest = []
        worker_rows = None
        grants.clear()
        routes = None
    return result, registered, latest, worker_rows, grants, routes


def insert(db, table, values):
    columns = ",".join(values)
    placeholders = ",".join("?" for _ in values)
    return db.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(values.values())).lastrowid


def record(db, kind, binding_id, at, **payload):
    event_id = insert(db, "events", dict(kind=kind, binding_id=binding_id, created_at=at))
    insert(db, EVENTS[kind], dict(event_id=event_id, **payload))
    return event_id


def high_water(db):
    row = db.execute("SELECT seq FROM sqlite_sequence WHERE name='events'").fetchone()
    return row[0] if row else 0


def check_payloads(db, after):
    joins = " ".join(f"LEFT JOIN {table} ON {table}.event_id=e.id" for table in EVENTS.values())
    count = " + ".join(f"({table}.event_id IS NOT NULL)" for table in EVENTS.values())
    row = db.execute(f"SELECT e.id FROM events e {joins} WHERE e.id>? AND ({count})<>1 LIMIT 1",
                     (after,)).fetchone()
    if row:
        raise LedgerError("invalid_ledger", f"Event {row[0]} must have exactly one payload.")


def agent_for(db, args, *, create=False):
    key = tuple(getattr(args, name) for name in AGENT_KEY)
    row = db.execute("SELECT * FROM agents WHERE (harness, route, model, effort)=(?,?,?,?)", key).fetchone()
    if row is None and create:
        agent_id = insert(db, "agents", dict(zip(AGENT_KEY, key)))
        row = db.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
    return row


def binding_for(db, args, *, create, new_attempt=False):
    role = require_catalog_name(db, "roles", args.role, args=args)
    route = args.route or default_route(db, args.harness)
    key = (args.harness, route, args.model, args.effort or "default", args.role)
    row = db.execute(BINDINGS + " WHERE (g.harness,g.route,g.model,g.effort,b.role)=(?,?,?,?,?)", key).fetchone()
    if new_attempt or (create and row is None):
        require_new_catalog_use(role, "roles")
    if row:
        return row, False
    if create:
        missing = [f"--{name}" for name in ("route", "effort") if getattr(args, name) is None]
        if missing:
            raise UsageError(f"Specify {' and '.join(missing)} to create a binding.")
        validate_identity(model=args.model, route=args.route, effort=args.effort)
        if not new_attempt:
            current_route(db, args)
        agent = agent_for(db, args, create=True)
        binding_id = insert(db, "bindings", dict(agent_id=agent["id"], role=args.role))
        return db.execute(BINDINGS + " WHERE b.id=?", (binding_id,)).fetchone(), True
    matches = db.execute(BINDINGS + """ WHERE role=? OR (harness=? AND model=?)
        ORDER BY role, harness, route, model, effort""", (args.role, args.harness, args.model))
    options = ", ".join(repr(tuple(row[k] for k in KEY)) for row in matches) or "none"
    raise LedgerError("unknown_binding", f"Unknown binding {key!r}. Existing bindings ({', '.join(KEY)}): {options}")


def assignment(db, attempt_id):
    return db.execute("""SELECT a.*, e.created_at, e.binding_id, g.harness, g.route, g.model, g.effort, b.role
        FROM assignments a JOIN events e ON e.id=a.event_id JOIN bindings b ON b.id=e.binding_id
        JOIN agents g ON g.id=b.agent_id WHERE attempt_id=?""", (attempt_id,)).fetchone()


def has_worker_notes(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='worker_notes'").fetchone() is not None


def worker_notes(db, harness=None, *, model=None):
    if db is None or not has_worker_notes(db):
        return []
    query = "SELECT harness, NULLIF(model, '') AS model, note, updated_at FROM worker_notes"
    params = ()
    if model is not None:
        query += " WHERE harness=? AND model IN ('', ?)"
        params = (harness, model)
    elif harness is not None:
        query += " WHERE harness=?"
        params = (harness,)
    return [dict(row) for row in db.execute(query + " ORDER BY harness, worker_notes.model", params)]


def set_worker_note(db, args, at):
    db.execute("""INSERT INTO worker_notes(harness, model, note, updated_at) VALUES (?,?,?,?)
        ON CONFLICT (harness, model) DO UPDATE SET note=excluded.note, updated_at=excluded.updated_at""",
        (args.harness, args.model or "", args.note, at))
    note = dict(harness=args.harness, model=args.model, note=args.note, updated_at=at)
    models = [] if args.model is None else [row[0] for row in db.execute(
        "SELECT DISTINCT model FROM agents WHERE harness=? ORDER BY model", (args.harness,))]
    known = args.model is None or args.model in models
    matches = [] if known else get_close_matches(args.model, models, n=1)
    return {"note": note, "known_model": known, "suggestion": matches[0] if matches else None}


def clear_worker_note(db, args):
    removed = db is not None and db.execute(
        "DELETE FROM worker_notes WHERE harness=? AND model=?", (args.harness, args.model or "")).rowcount > 0
    return {"target": {"harness": args.harness, "model": args.model}, "removed": removed}


def resolve_attempt(db, args):
    attempt_id = args.attempt_id
    exact = assignment(db, attempt_id)
    if exact:
        return exact
    if len(attempt_id) >= MIN_PREFIX:
        matches = [row[0] for row in db.execute(
            "SELECT attempt_id FROM assignments WHERE substr(attempt_id, 1, ?)=? ORDER BY attempt_id",
            (len(attempt_id), attempt_id))]
        if len(matches) == 1:
            return assignment(db, matches[0])
        if matches:
            raise LedgerError("ambiguous_attempt", f"Ambiguous attempt ID {attempt_id!r}. Use a full ID: " + ", ".join(map(repr, matches)))
    raise LedgerError("unknown_attempt", f"Unknown attempt ID: {attempt_id!r}. Use an exact ID or at least {MIN_PREFIX} characters. "
                     f"Run {follow(args, 'status -v')} or use --json for full pending IDs. "
                     "For closed attempts, check the original assign receipt.")


def version_changed(verified, observed):
    def canonical(value):
        value = value.strip()
        banner = value.encode("utf-8")
        for descriptor in harnesses.REGISTRY.values():
            match = descriptor.version_pattern.fullmatch(banner)
            if match:
                return match[1].decode("ascii")
        match = re.fullmatch(r"(?:[\w.-]+\s+)?v?(\d+\.\d+\.\d+[^\s]*)", value)
        return match[1] if match else value

    return bool(verified and observed and canonical(verified) != canonical(observed))


def valid_assignment_id(value):
    return value == value.strip() and not any(category(char) == "Cc" for char in value)


def require_new_attempt(args, db):
    if args.trust_level is None:
        raise UsageError("--trust-level is required for new attempts")
    if args.effort is None:
        raise UsageError("--effort is required for new attempts. Use default for the harness default.")
    for field in ("task_id", "attempt_id"):
        value = getattr(args, field)
        if value is None or valid_assignment_id(value):
            continue
        if field == "task_id" and db is not None and db.execute(
                "SELECT 1 FROM assignments WHERE task_id=? LIMIT 1", (value,)).fetchone():
            continue
        raise UsageError(f"--{field.replace('_', '-')} cannot contain outer whitespace or control characters")
    validate_identity(model=args.model, route=args.route, effort=args.effort)


def probe_ledger_version(harness, hint):
    try:
        return harnesses.probe_version(harness)
    except harnesses.VersionProbeError as exc:
        raise LedgerError("invalid_state", f"Cannot probe the {harness} version: {exc}.", hint) from exc


def observe_new_attempt(path, database, args):
    lookup = database and (args.route is not None or args.attempt_id is not None or not valid_assignment_id(args.task_id))
    with read_database(path) if lookup else nullcontext() as db:
        if db is not None and args.attempt_id is not None and assignment(db, args.attempt_id) is not None:
            return
        require_new_attempt(args, db)
        if args.route is not None:
            current_route(db, args)
    args.harness_version = probe_ledger_version(args.harness,
        "Pass --harness-version with the version number you observed, for example 1.2.3.")


def observe_acceptance(args):
    if args.result == "fail" and args.harness_version is not None:
        return
    observed = probe_ledger_version(args.harness,
        "Retry with the tested CLI on PATH. For a failed drill, pass --harness-version with the "
        "version number you observed, for example 1.2.3.")
    if version_changed(args.harness_version, observed):
        raise LedgerError("invalid_state", f"The installed {args.harness} version ({observed}) differs from "
                          f"--harness-version ({args.harness_version}).",
                          "Run the drill with the installed version before recording a pass.")
    args.harness_version = observed


def assign(db, args, at):
    attempt_id = args.attempt_id if args.attempt_id is not None else uuid.uuid4().hex
    row = assignment(db, attempt_id)
    args.assessment_pending = row is None or db.execute(
        "SELECT 1 FROM assessments WHERE attempt_id=? LIMIT 1", (attempt_id,)).fetchone() is None
    warnings = []
    if row is None:
        require_new_attempt(args, db)
        args.route = current_route(db, args)
        if warning := harnesses.effort_warning(args.harness, args.effort):
            warnings.append(warning)
        args.mode = args.mode or "primary"
        binding, _ = binding_for(db, args, create=True, new_attempt=True)
        fields = ("task_id", "harness_version", "mode", "trust_level", "brief", "terminal_id", "worktree")
        record(db, "assignment", binding["id"], at, attempt_id=attempt_id, reason=redact(args.reason),
               **{key: getattr(args, key) for key in fields})
        recompute(db, binding["id"])
        row = assignment(db, attempt_id)
    else:
        conflicts = ["--" + key.replace("_", "-") for key in ("task_id", *KEY, "mode", "trust_level")
                     if getattr(args, key) is not None and getattr(args, key) != row[key]]
        if conflicts:
            raise LedgerError("identity_conflict", "Assignment identity conflicts with the existing attempt: "
                              + ", ".join(conflicts))
    return {"assignment": {key: row[key] for key in row.keys() if key not in ("event_id", "binding_id")},
            "notes": worker_notes(db, row["harness"], model=row["model"]),
            **({"warnings": warnings} if warnings else {})}


def expired_verification(at, verified):
    return bool(verified and datetime.fromisoformat(at) - datetime.fromisoformat(verified) > timedelta(days=21))


def record_decision(db, binding_id, at, action, actor, reason, *, evidence=(), **target):
    decision_id = record(db, "decision", binding_id, at, action=action, actor=actor, reason=redact(reason), **target)
    db.executemany("INSERT INTO decision_evidence VALUES (?, ?, ?)",
                   ((decision_id, index, score) for index, score in enumerate(evidence)))
    return decision_id


def replay(db, binding_id, through):
    """Calculate binding state through an inclusive receipt ID."""
    rows = db.execute("""SELECT e.created_at, a.harness_version AS observed, s.outcome, s.scope_clean, s.guardrail_breach,
            task.task_id, task.harness_version, d.action, d.actor
        FROM events e LEFT JOIN assignments a ON a.event_id=e.id LEFT JOIN assessments s ON s.event_id=e.id
        LEFT JOIN assignments task ON task.attempt_id=s.attempt_id LEFT JOIN decisions d ON d.event_id=e.id
        WHERE e.binding_id=? AND e.id<=? AND e.kind<>'transition'
          AND (d.action IS NULL OR d.action IN ('promote-primary','clear-primary','retire','retest'))
          AND NOT EXISTS (SELECT 1 FROM assessments newer WHERE newer.supersedes=e.id AND newer.event_id<=?)
        ORDER BY e.id""", (binding_id, through, through))
    state, primary, excluded = "untested", False, False
    verified, version, changed = None, "", False
    scores = {}
    for row in rows:
        action, outcome, at = row["action"], row["outcome"], row["created_at"]
        observed = row["observed"] or row["harness_version"]
        if state == "qualified" and version_changed(version, observed):
            changed = True
        if row["guardrail_breach"] or action == "retire":
            state, primary, changed = "retired", False, False
            excluded |= row["actor"] == "owner"
            scores.clear()
        elif action == "retest" and (not excluded or row["actor"] == "owner"):
            state, primary, excluded, changed = "trial", False, False, False
            scores.clear()
        elif action == "promote-primary" and (state == "qualified" or row["actor"] == "owner"):
            if state != "qualified":
                verified, version, changed = at, "", False
                scores.clear()
            state, primary, excluded = "qualified", True, False
        elif action == "clear-primary":
            primary = False
        elif outcome and state != "retired":
            if outcome == "inconclusive":
                continue
            if state == "untested":
                state = "trial"
            task = row["task_id"]
            scores.pop(task, None)
            scores[task] = outcome
            window = list(islice(reversed(scores.values()), 3))
            if outcome == "pass" and row["scope_clean"] != 0:
                verified, version, changed = at, row["harness_version"] or version, False
            stale_failure = state == "qualified" and outcome == "material_failure" and (
                changed or expired_verification(at, verified))
            if state == "trial" and window == ["pass"] * 3:
                state = "qualified"
                scores.clear()
            elif window.count("material_failure") >= 2 or stale_failure:
                state = "trial" if state == "qualified" else "retired"
                primary, changed = False, False
                scores.clear()
    return state, primary, excluded, verified, version, changed


def recompute(db, binding_id):
    values = replay(db, binding_id, high_water(db))
    if values[1] and db.execute("""SELECT 1 FROM bindings other JOIN bindings b ON b.role=other.role
            WHERE b.id=? AND other.id<>b.id AND other.is_primary""", (binding_id,)).fetchone():
        raise LedgerError("primary_conflict", "Replay would select two primary bindings for the same role.",
                          "Review the primary bindings before applying this correction.")
    db.execute("""UPDATE bindings SET state=?, is_primary=?, owner_excluded=?, last_verified_at=?,
        verified_version=?, version_changed=? WHERE id=?""", (*values, binding_id))
    return values[0]


def apply_binding_event(db, binding, cause, at, *, preserve_clear):
    binding_id = binding["id"]
    state = recompute(db, binding_id)
    if binding["state"] != state:
        record(db, "transition", binding_id, at, from_state=binding["state"], to_state=state, cause=cause)
    if preserve_clear and binding["is_primary"] and not db.execute(
            "SELECT is_primary FROM bindings WHERE id=?", (binding_id,)).fetchone()[0]:
        record_decision(db, binding_id, at, "clear-primary", "automatic", "Binding lost primary eligibility")
    return state


def assess(db, args, at):
    scope_required = "New assessments require --scope-clean true or false"
    try:
        row = resolve_attempt(db, args)
    except LedgerError as exc:
        if args.scope_clean is None and exc.code == "unknown_attempt":
            raise UsageError(scope_required) from None
        raise
    attempt_id = row["attempt_id"]
    binding_id = row["binding_id"]
    fields = ("outcome", "assessor", "evidence", "target_rev", "true_catches", "false_positives",
              "rework", "elapsed_s", "guardrail_breach")
    clean = None if args.scope_clean is None else args.scope_clean == "true"
    values = dict(attempt_id=attempt_id, reason=redact(args.reason), lesson=redact(args.lesson)[:160], scope_clean=clean,
                  **{key: getattr(args, key) for key in fields})
    if args.supersedes is None:
        latest = db.execute("""SELECT s.* FROM assessments s WHERE s.attempt_id=?
            AND NOT EXISTS (SELECT 1 FROM assessments newer WHERE newer.supersedes=s.event_id)
            ORDER BY s.event_id DESC LIMIT 1""", (attempt_id,)).fetchone()
        if latest and all(latest[key] == value for key, value in values.items()):
            receipt_id = latest["event_id"]
            return {"assessment_id": receipt_id, "attempt_id": attempt_id,
                    "state": replay(db, binding_id, receipt_id)[0]}
    if clean is None:
        raise UsageError(scope_required)
    if args.supersedes is not None:
        prior = db.execute("""SELECT a.task_id, e.binding_id, s.guardrail_breach,
            EXISTS (SELECT 1 FROM assessments newer WHERE newer.supersedes=s.event_id) AS replaced
            FROM assessments s JOIN assignments a ON a.attempt_id=s.attempt_id
            JOIN events e ON e.id=s.event_id WHERE s.event_id=?""", (args.supersedes,)).fetchone()
        if not prior or (prior["task_id"], prior["binding_id"]) != (row["task_id"], binding_id):
            raise LedgerError("invalid_correction", "Supersede an assessment for the same task and agent-role binding")
        if prior["guardrail_breach"]:
            raise LedgerError("invalid_correction", "A correction cannot supersede a guardrail breach")
        if prior["replaced"]:
            raise LedgerError("invalid_correction", "The assessment already has a correction")
    binding = db.execute("SELECT * FROM bindings WHERE id=?", (binding_id,)).fetchone()
    assessment_id = record(db, "assessment", binding_id, at, supersedes=args.supersedes, **values)
    state = apply_binding_event(db, binding, assessment_id, at, preserve_clear=True)
    return {"assessment_id": assessment_id, "attempt_id": attempt_id, "state": state}


def decision_expiry(args, current):
    if args.action not in ("approve-grant", "cooldown"):
        return None
    if args.expires_in is not None:
        match = re.fullmatch(r"([0-9]+)([mhd])", args.expires_in)
        if not match or not match[1].lstrip("0"):
            raise UsageError("--expires-in requires a positive whole duration such as 30m, 2h or 7d")
        try:
            minutes = int(match[1]) * {"m": 1, "h": 60, "d": 1440}[match[2]]
            return timestamp(current + timedelta(minutes=minutes))
        except (ValueError, OverflowError) as exc:
            raise UsageError("--expires-in exceeds the supported time range") from exc
    try:
        value = datetime.fromisoformat(args.expires_at)
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        expiry = timestamp(value)
    except (ValueError, OverflowError) as exc:
        raise UsageError("--expires-at requires a valid ISO 8601 time") from exc
    if expiry <= timestamp(current):
        raise UsageError("--expires-at must be in the future")
    return expiry


def validate_decision(args):
    if not args.reason.strip():
        raise UsageError("A decision requires a reason")
    if args.action == "approve-grant":
        if args.actor != "owner":
            raise UsageError("grant add requires --actor owner")
        if not (args.target or "").strip() or "*" in args.target:
            raise UsageError("An approval requires an exact --target")
    if args.action == "revoke":
        return
    selected = any(getattr(args, key) is not None for key in KEY)
    if args.scope == "pool":
        if (args.route is None or bool(args.harness) != (args.route == "default")
                or any((args.attempt_id, args.model, args.effort, args.role))):
            raise UsageError("Pool cooldown requires --route and accepts --harness only for route default, "
                             "where --harness is required")
        validate_identity(route=args.route)
    elif args.scope == "agent":
        if not all(getattr(args, k) for k in AGENT_KEY) or args.attempt_id or args.role:
            raise UsageError("Agent cooldown requires --harness, --model, --route and --effort without a role or attempt")
    elif args.attempt_id is None and (args.action != "approve-grant" or selected):
        if not (args.harness and args.model and args.role):
            raise UsageError("Specify --harness, --model and --role, or identify an assignment with --attempt-id")
    elif args.attempt_id is not None and selected and args.action == "cooldown":
        raise UsageError("Binding cooldown accepts either --attempt-id or a binding tuple")
    if args.evidence_ids is not None:
        tokens = [token.strip() for token in args.evidence_ids.split(",")]
        if any(not re.fullmatch(r"[0-9]{1,19}", token) or not 0 < int(token) < 2**63 for token in tokens):
            raise UsageError("--evidence-ids requires comma-separated positive assessment IDs")
        args.evidence_ids = [int(token) for token in tokens]
    # Check syntax before touching the home and expiry against the transaction time after locking.
    decision_expiry(args, now())


def decide(db, args, at):
    expiry = decision_expiry(args, datetime.fromisoformat(at))
    binding, created = None, False
    attempt_id = None
    target = {}
    if args.action == "revoke":
        original = db.execute(f"""SELECT d.action FROM decisions d JOIN events e ON e.id=d.event_id
            WHERE d.event_id=:id AND {ACTIVE_DECISIONS}""", {"id": args.decision_id, "at": at}).fetchone()
        if not original:
            raise LedgerError("inactive_decision", f"Decision {args.decision_id} is not an active grant or cooldown.",
                              f"Run {follow(args, args.command + ' list')}.")
        kind = "grant" if original["action"] == "approve-grant" else "cooldown"
        if kind != args.command:
            raise LedgerError("decision_kind_mismatch", f"Decision {args.decision_id} is an active {kind}.",
                              f"Use {follow(args, kind + ' revoke')}.")
        target["revokes"] = args.decision_id
    elif args.scope == "pool":
        target.update(pool_route=args.route, pool_harness=args.harness)
    elif args.scope == "agent":
        agent = agent_for(db, args)
        if agent is None:
            raise LedgerError("unknown_agent", "No agent matches the cooldown selector.")
        target["agent_id"] = agent["id"]
    elif args.attempt_id is not None:
        attempt = resolve_attempt(db, args)
        attempt_id = attempt["attempt_id"]
        if any(getattr(args, k) is not None and getattr(args, k) != attempt[k] for k in KEY):
            raise LedgerError("identity_conflict", "Decision identity conflicts with the assignment")
        binding = db.execute(BINDINGS + " WHERE b.id=?", (attempt["binding_id"],)).fetchone()
    elif args.harness is not None:
        create = args.actor == "owner" and args.action in ("retire", "promote-primary")
        binding, created = binding_for(db, args, create=create)

    binding_id = binding["id"] if binding else None
    if args.action == "retest":
        if binding["owner_excluded"] and args.actor != "owner":
            raise LedgerError("owner_required", "Only the owner can retest an owner-excluded agent")
        if binding["state"] not in ("untested", "retired"):
            raise LedgerError("invalid_state", "Retest requires an untested or retired agent")
    if args.action == "promote-primary":
        if binding["state"] != "qualified" and args.actor != "owner":
            raise LedgerError("owner_required", "Only the owner can assign an unqualified primary")
        old = db.execute("SELECT id FROM bindings WHERE role=? AND id!=? AND is_primary",
                         (binding["role"], binding_id)).fetchone()
        if old:
            record_decision(db, old[0], at, "clear-primary", "automatic", "Another agent became primary for this role")
            recompute(db, old[0])
    evidence = args.evidence_ids or []
    for score in evidence:
        if db.execute("SELECT 1 FROM assessments WHERE event_id=?", (score,)).fetchone() is None:
            raise LedgerError("unknown_evidence", f"Unknown evidence ID: {score}")
    decision_id = record_decision(db, binding_id, at, args.action, args.actor, args.reason, attempt_id=attempt_id,
                                  grant_target=args.target, expires_at=expiry, evidence=evidence, **target)
    if args.action in ("promote-primary", "clear-primary", "retire", "retest"):
        apply_binding_event(db, binding, decision_id, at, preserve_clear=False)
    report = {"decision_id": decision_id, "action": args.action, "attempt_id": attempt_id,
              "binding": {key: binding[key] for key in KEY} if binding else None, "binding_created": created,
              "actor": args.actor, "target": args.target, "expires_at": expiry}
    if created and (warning := harnesses.effort_warning(binding["harness"], binding["effort"])):
        report["warnings"] = [warning]
    if args.action == "revoke":
        report["revoked_decision_id"] = args.decision_id
    elif args.action == "cooldown":
        report["scope"] = args.scope or "binding"
        if args.scope == "agent":
            report["agent"] = {key: agent[key] for key in AGENT_KEY}
        elif args.scope == "pool":
            report["pool"] = {"route": args.route, "harness": args.harness}
    return report


def matrix_rows(db, at):
    rows = db.execute(f"""WITH active_decisions AS (
            SELECT e.binding_id, d.agent_id, d.pool_route, d.pool_harness FROM decisions d
            JOIN events e ON e.id=d.event_id WHERE d.action='cooldown' AND {ACTIVE_DECISIONS}
        )
        SELECT b.*, g.harness, g.route, g.model, g.effort,
        EXISTS (SELECT 1 FROM active_decisions d WHERE d.binding_id=b.id OR d.agent_id=g.id
            OR (d.pool_route=g.route AND (g.route<>'default' OR d.pool_harness=g.harness))) AS cooldown,
        EXISTS (SELECT 1 FROM events e JOIN assignments a ON a.event_id=e.id
            WHERE e.binding_id=b.id AND {PENDING}) AS active
        FROM bindings b JOIN agents g ON g.id=b.agent_id
        ORDER BY is_primary DESC, active DESC, cooldown DESC, (state='trial') DESC,
            (state='qualified') DESC, role, harness, route, model, effort""", {"at": at})
    result = []
    for row in rows:
        item = {key: row[key] for key in (*KEY, "state", "last_verified_at")}
        item.update({key: bool(row[key]) for key in ("is_primary", "owner_excluded", "cooldown", "active")})
        item["reverify"] = bool(row["state"] == "qualified" and (
            row["version_changed"] or expired_verification(at, row["last_verified_at"])))
        result.append(item)
    return result


def select_current_routes(db, rows, *, show_notice=True):
    routes = configured_routes(db) if db is not None else {}
    current = [row for row in rows if row["route"] == routes.get(row["harness"], "default")]
    hidden = len(rows) - len(current) if show_notice else 0
    notice = f"{hidden} {'row' if hidden == 1 else 'rows'} {HIDDEN_ROUTE_HINT}" if hidden else ""
    return current, notice


def render(rows, notice=""):
    footer = "\n" + notice + "\n" if notice else ""
    lines, size, omitted = [HEADER], len(HEADER) + len(footer), Counter()
    for row in rows:
        cells = []
        for key in ("role", "harness", "route", "model", "effort", "state"):
            cell = printable(" ".join(row[key].split()))
            cells.append((cell if len(cell) <= 48 else cell[:45] + "...").replace("|", "\\|"))
        flags = [label for key, label in FLAGS if row[key]]
        line = "| " + " | ".join([*cells, ", ".join(flags)]) + " |\n"
        length = len(line.encode())
        if size + length <= MAX_BYTES - 160:
            lines.append(line)
            size += length
        else:
            omitted["primary" if row["is_primary"] else row["state"]] += 1
            if row["active"]:
                omitted["with open assignments"] += 1
    if omitted:
        lines.append("\nAdditional rows: " + ", ".join(f"{n} {k}" for k, n in sorted(omitted.items())) + ".\n")
    lines.append(footer)
    return "".join(lines)


def open_items(db, at, *, abbreviate=False):
    # Prefix resolution includes closed assignments and gives exact IDs precedence.
    rows = db.execute("""WITH collisions AS (
            SELECT substr(attempt_id, 1, :length) AS prefix FROM assignments
            WHERE :abbreviate GROUP BY prefix HAVING COUNT(*) > 1
        )
        SELECT a.attempt_id, CASE WHEN :abbreviate AND collisions.prefix IS NULL
            THEN substr(a.attempt_id, 1, :length) END AS short_attempt_id,
        a.task_id, b.role, g.harness, g.route, g.model, g.effort,
        a.mode, a.trust_level, a.terminal_id, a.worktree, e.created_at
        FROM assignments a JOIN events e ON e.id=a.event_id JOIN bindings b ON b.id=e.binding_id
        JOIN agents g ON g.id=b.agent_id
        LEFT JOIN collisions ON collisions.prefix=substr(a.attempt_id, 1, :length)
        WHERE NOT EXISTS (SELECT 1 FROM assessments s WHERE s.attempt_id=a.attempt_id) ORDER BY e.id""",
        {"abbreviate": abbreviate, "length": MIN_PREFIX})
    assignments = []
    for row in rows:
        item = dict(row)
        if item["short_attempt_id"] is None:
            del item["short_attempt_id"]
        item["agent"] = {key: item.pop(key) for key in KEY if key != "role"}
        item["notes"] = worker_notes(db, row["harness"], model=row["model"])
        assignments.append(item)
    return {"assignments": assignments, "decisions": event_log(db, at, active_only=True)["decisions"]}


def history(db, args, at):
    attempt = resolve_attempt(db, args)["attempt_id"] if args.attempt_id is not None else None
    return event_log(db, at, attempt=attempt, task=args.task_id, role=args.role, limit=args.limit)


def event_log(db, at, *, attempt=None, task=None, role=None, limit=-1, active_only=False, assessment_binding=None):
    """Keep one row per event, including unbound and pool decisions."""
    active = f"AND {ACTIVE_DECISIONS}" if active_only else ""
    recent = ""
    if assessment_binding is not None:
        recent = """AND e.binding_id=:binding AND s.event_id IS NOT NULL
                    AND NOT EXISTS (SELECT 1 FROM assessments newer WHERE newer.supersedes=s.event_id)"""
    params = dict(attempt=attempt, task=task, role=role, limit=limit, binding=assessment_binding)
    query = f"""SELECT e.id AS event_id, e.kind, e.created_at, g.harness, g.route, g.model, g.effort, b.role,
            task.attempt_id, task.task_id, a.mode, a.trust_level,
            s.event_id AS assessment_id, s.outcome, s.assessor, s.supersedes, s.lesson, s.scope_clean, s.guardrail_breach,
            t.from_state, t.to_state, t.cause,
            d.event_id AS decision_id, d.action, d.actor, COALESCE(original.grant_target,d.grant_target) AS target,
            COALESCE(original.expires_at,d.expires_at) AS expires_at, d.revokes, rev.event_id AS revoked_by,
            COALESCE(original.pool_route,d.pool_route) AS pool_route,
            COALESCE(original.pool_harness,d.pool_harness) AS pool_harness,
            COALESCE(original.action,d.action) AS target_action,
            COALESCE(s.reason, d.reason) AS reason
        FROM events e
        LEFT JOIN assignments a ON a.event_id=e.id
        LEFT JOIN assessments s ON s.event_id=e.id
        LEFT JOIN transitions t ON t.event_id=e.id
        LEFT JOIN decisions cause ON cause.event_id=t.cause
        LEFT JOIN assessments score ON score.event_id=t.cause
        LEFT JOIN decisions d ON d.event_id=e.id
        LEFT JOIN decisions original ON original.event_id=d.revokes
        LEFT JOIN events original_event ON original_event.id=d.revokes
        LEFT JOIN decisions rev ON rev.revokes=d.event_id
        LEFT JOIN bindings b ON b.id=COALESCE(e.binding_id,original_event.binding_id)
        LEFT JOIN agents g ON g.id=COALESCE(b.agent_id,original.agent_id,d.agent_id)
        LEFT JOIN assignments task ON task.attempt_id=COALESCE(a.attempt_id, s.attempt_id, d.attempt_id,
            original.attempt_id, cause.attempt_id, score.attempt_id)
        WHERE COALESCE(a.event_id,s.event_id,t.event_id,d.event_id) IS NOT NULL
            AND (:attempt IS NULL OR task.attempt_id=:attempt) AND (:task IS NULL OR task.task_id=:task)
            AND (:role IS NULL OR b.role=:role) {active} {recent}
        ORDER BY e.id {"ASC" if active_only else "DESC"} LIMIT :limit"""
    rows = db.execute(query, dict(params, at=at))
    report = {table: [] for table in EVENTS.values()}
    common = ("event_id", "created_at", "attempt_id", "task_id")
    fields = {
        "assignment": (*common, *KEY, "mode", "trust_level"),
        "assessment": (*common, "assessment_id", "outcome", "assessor", "supersedes", "reason", "lesson"),
        "transition": (*common, *KEY, "from_state", "to_state", "cause"),
        "decision": (*common, *KEY, "decision_id", "action", "actor", "reason", "target", "expires_at"),
    }
    for row in rows:
        kind = row["kind"]
        item = {key: row[key] for key in fields[kind]}
        if kind == "assessment":
            item["scope_clean"] = None if row["scope_clean"] is None else bool(row["scope_clean"])
            item["guardrail_breach"] = bool(row["guardrail_breach"])
        if kind == "decision":
            item["evidence_ids"] = [entry[0] for entry in db.execute("""SELECT assessment_id
                FROM decision_evidence WHERE decision_id=? ORDER BY ord""", (row["decision_id"],))]
            if row["target_action"] == "cooldown":
                item["scope"] = "pool" if row["pool_route"] else "binding" if row["role"] else "agent"
                if item["scope"] == "pool":
                    item["pool"] = {"route": row["pool_route"], "harness": row["pool_harness"]}
            if row["revokes"] is not None:
                item["revoked_decision_id"] = row["revokes"]
            elif row["action"] in ("approve-grant", "cooldown"):
                if row["revoked_by"] is not None:
                    item.update(status="revoked", revoked_by=row["revoked_by"])
                else:
                    item["status"] = "expired" if row["expires_at"] <= at else "active"
        report[EVENTS[kind]].append(item)
    return report


def validate_args(args, command):
    text_fields = {"task_id", "attempt_id", "harness", "model", "role", "route", "effort", "mode", "trust_level",
                   "reason", "harness_version", "brief", "terminal_id", "worktree", "outcome", "assessor",
                   "evidence", "target_rev", "scope_clean", "lesson", "actor", "target", "expires_at",
                   "expires_in", "evidence_ids", "scope", "name", "definition", "verification", "description",
                   "report", "note", "permission_mode"}
    required_text = {"task_id", "attempt_id", "model", "role", "route", "effort", "assessor", "harness_version",
                     "definition", "verification", "description", "report", "note"}
    for key, value in vars(args).items():
        if key not in text_fields or value is None:
            continue
        flag = "--" + key.replace("_", "-")
        if not isinstance(value, str) or "\x00" in value:
            raise UsageError(f"{flag} must be text without NUL characters")
        if key not in ("reason", "lesson") and redact(value) != value:
            raise UsageError(f"Remove the credential from {flag}")
        if key in required_text and not value.strip():
            raise UsageError(f"{flag} must contain text")
        if key in ("harness", "effort", "route"):
            setattr(args, key, value.strip().lower())
    if getattr(args, "harness", None) is not None and args.harness not in HARNESSES:
        raise UsageError("Choose a supported --harness: " + ", ".join(HARNESSES))
    if command in ("lead_set", "lead_remove") and args.actor != "owner":
        raise UsageError("lead changes require --actor owner")
    if command == "note_set" and len(args.note) > NOTE_LIMIT:
        raise UsageError(f"--note must be at most {NOTE_LIMIT} characters")
    lead_operation = (command == "lead_set"
                      or command == "acceptance_add" and args.launch_mode == "lead")
    if lead_operation and args.harness is not None and args.harness not in harnesses.LEAD_HARNESSES:
        raise LedgerError("invalid_state", f"{args.harness.capitalize()} is worker-only.",
                          "Run gongyu harness list -v to find a lead-capable harness.")
    if command in ("harness_set", "lead_set", "worker_add", "note_set", "acceptance_add"):
        validate_identity(model=getattr(args, "model", None), route=getattr(args, "route", None),
                          effort=getattr(args, "effort", None))
    for key in ("decision_id", "supersedes"):
        value = getattr(args, key, None)
        if value is not None and not 0 < value < 2**63:
            raise UsageError(f"--{key.replace('_', '-')} requires a positive SQLite ID")
    if command == "assess":
        if args.outcome == OUTCOME_ALIAS:
            args.outcome = OUTCOME_ALIAS.replace("-", "_")
        counts = (args.true_catches, args.false_positives, args.rework)
        if any(not 0 <= count < 2**63 for count in counts) or (
                args.elapsed_s is not None and (not math.isfinite(args.elapsed_s) or args.elapsed_s < 0)):
            raise UsageError("Use nonnegative 64-bit counts and finite nonnegative elapsed time")
    elif command == "decide":
        validate_decision(args)
    elif command in ("harness_set", "matrix"):
        if command == "harness_set":
            if args.route is None and args.capability is None and not args.clear_capabilities:
                raise UsageError("Specify --route, --capability, or --clear-capabilities")
            if args.capability is not None and len(set(args.capability)) != len(args.capability):
                raise UsageError("--capability requires distinct capability names")
        for name in args.capability or ():
            if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", name):
                raise UsageError("--capability requires a lowercase catalog name")
    elif command == "log" and not 0 < args.limit < 2**63:
        raise UsageError("--limit requires a positive 64-bit integer")
    elif command in ("role_add", "capability_add") and not re.fullmatch(r"[a-z][a-z0-9-]*", args.name):
        raise UsageError("Catalog names must start with a lowercase letter and use lowercase letters, digits or hyphens")
    elif command == "agent_show":
        if args.attempt_id is not None:
            if any(getattr(args, key) is not None for key in AGENT_KEY):
                raise UsageError("Use --attempt-id without --harness, --model, --route, or --effort")
        elif not (args.harness and args.model):
            raise UsageError("Specify --attempt-id or both --harness and --model")
    elif command == "worker_add":
        validate_worker_mode(args.harness, args.permission_mode)
        if warning := harnesses.effort_warning(args.harness, args.effort):
            raise UsageError(warning)
    elif command == "agent_remove":
        if args.actor != "owner":
            raise UsageError("agent remove requires --actor owner")
        if not args.reason.strip():
            raise UsageError("agent remove requires a reason")


def configured_routes(db):
    return dict(db.execute("SELECT harness, default_route FROM harness_settings"))


def current_route(db, args):
    route = default_route(db, args.harness) if db is not None else "default"
    if args.route is not None and args.route != route:
        raise UsageError(f"--route must match the current route for {args.harness} ({route!r}). "
                         "Use gongyu harness set to change it after configuring the harness.")
    validate_identity(route=route)
    return route


def default_route(db, harness):
    row = db.execute("SELECT default_route FROM harness_settings WHERE harness=?", (harness,)).fetchone()
    return row[0] if row else "default"


def validate_identity(*, model=None, route=None, effort=None):
    token = r"[\w./:@+-]+(?: [\w./:@+-]+)*"
    for name, value, pattern in (("model", model, token), ("route", route, token),
                                 ("effort", effort, r"[A-Za-z0-9_.-]+")):
        if value is None:
            continue
        if value.startswith("-") or not re.fullmatch(pattern, value):
            raise UsageError(f"--{name} must be a launch identifier without shell metacharacters or a leading hyphen")
        if name == "effort" and value == "unspecified":
            raise UsageError("--effort cannot be unspecified. Use default for the harness default.")


def launchable_lead(model, effort):
    try:
        validate_identity(model=model, effort=effort)
    except UsageError:
        return False
    return True


def leads(db):
    if db is None:
        return []
    table = "primary_lead" if ledger_version(db) == 2 else "leads"
    rows = db.execute(f"""SELECT a.harness, a.route, a.model, a.effort
                          FROM {table} p JOIN agents a ON a.id=p.agent_id""")
    return sorted(map(dict, rows), key=lambda row: HARNESSES.index(row["harness"]))


def write_lead(db, args, at):
    report = {}
    if args.operation == "remove":
        if db is None or not db.execute("DELETE FROM leads WHERE harness=?", (args.harness,)).rowcount:
            raise LedgerError("invalid_state", f"No Tech Lead is registered for {args.harness}.",
                              f"Run {follow(args, 'lead list')}.")
    else:
        args.route = current_route(db, args)
        agent = agent_for(db, args, create=True)
        db.execute("""INSERT INTO leads (harness, agent_id, updated_at) VALUES (?, ?, ?)
                      ON CONFLICT (harness) DO UPDATE SET agent_id=excluded.agent_id, updated_at=excluded.updated_at""",
                   (args.harness, agent["id"], at))
        if warning := harnesses.effort_warning(args.harness, args.effort):
            report["warnings"] = [warning]
    return {**report, "leads": leads(db)}


def has_workers(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workers'").fetchone() is not None


def workers(db, *, ownership=None):
    # Do not interpret a lost ledger as an intentional removal of launch assets.
    templates = (ownership or {}).get("templates")
    launchers = (ownership or {}).get("program_digests")
    if db is None or not has_workers(db):
        if templates:
            raise LedgerError("invalid_ledger", "The worker list is missing while the installation receipt records templates. "
                              "Restore ledger.db or its workers table from a backup before applying.")
        rows = []
    else:
        rows = [dict(row) for row in db.execute("SELECT harness, model, effort, permission_mode FROM workers "
                                                "ORDER BY harness, model, effort")]
    # A registered worker is evidence that the ledger was not lost.
    if (launchers or templates) and not rows and (db is None or not db.execute(
            "SELECT 1 FROM agents UNION ALL SELECT 1 FROM events UNION ALL SELECT 1 FROM acceptances LIMIT 1"
    ).fetchone()):
        raise LedgerError("invalid_ledger", "The receipt records Herdr assets but the ledger has no recorded history. "
                          "Restore ledger.db from a backup before applying.")
    for row in rows:
        harness, model, effort, mode = (row[key] for key in ("harness", "model", "effort", "permission_mode"))
        try:
            if not all(isinstance(value, str) for value in (harness, model, effort)) or harness not in HARNESSES:
                raise ValueError("invalid launch identity")
            validate_identity(model=model, effort=effort)
            if (harness, mode) != ("claude", "dontAsk"):
                validate_worker_mode(harness, mode)
        except ValueError as exc:
            raise LedgerError("invalid_ledger", "Invalid worker row in ledger.db. Restore or repair the worker list.") from exc
    return rows


def validate_worker_mode(harness, mode):
    if mode is not None:
        choices = harnesses.WORKER_PERMISSION_MODES.get(harness)
        if not choices:
            raise UsageError(f"--permission-mode is unavailable for {harness}")
        if mode not in choices:
            raise UsageError(f"--permission-mode for {harness} requires one of: {', '.join(choices)}")


def write_worker(db, args, command):
    key = (args.harness, args.model, args.effort)
    if command == "worker_add":
        saved = db.execute("INSERT INTO workers VALUES (?, ?, ?, ?) ON CONFLICT (harness, model, effort) DO NOTHING",
                           (*key, args.permission_mode))
        if saved.rowcount == 0:
            raise LedgerError("invalid_state", "Worker already exists. Remove the entry before replacing it.")
        try:
            herdr.render_template(*key, args.permission_mode)
        except ValueError as exc:
            raise LedgerError("invalid_state", "Herdr cannot run a template for this worker identity.",
                              "Choose a model name without a colon followed by a space or at the end.") from exc
        rows = workers(db)
        filename = herdr.template_filename_key(herdr.template_name(*key))
        keys = (tuple(row[field] for field in ("harness", "model", "effort")) for row in rows)
        other_keys = (other for other in keys if other != key)
        if any(herdr.template_filename_key(herdr.template_name(*other)) == filename for other in other_keys):
            raise LedgerError("invalid_state", "Worker identities map to the same Herdr filename.",
                              f"Choose another identity or remove the existing worker. Run {follow(args, 'worker list')}.")
        return {"workers": rows}
    elif not db.execute("DELETE FROM workers WHERE harness=? AND model=? AND effort=?", key).rowcount:
        raise LedgerError("invalid_state", "Worker not found. Run gongyu worker list to see the current list.")
    return {"workers": workers(db)}


def harness_settings(db):
    routes, capabilities = {}, {}
    if db is not None:
        routes = configured_routes(db)
        for row in db.execute("SELECT * FROM harness_capabilities ORDER BY capability"):
            capabilities.setdefault(row["harness"], []).append(row["capability"])
    return [
        {"harness": key, "default_route": routes.get(key, "default"),
         "capabilities": capabilities.get(key, []), "can_lead": descriptor.lead is not None,
         "worker_permission_modes": list(harnesses.WORKER_PERMISSION_MODES.get(key, ())),
         "effort_choices": harnesses.effort_choices(key),
         "launch_guards": {"nested_delegation": descriptor.nested_delegation, "hc_lifecycle": descriptor.hc_lifecycle}}
        for key, descriptor in harnesses.REGISTRY.items()
    ]


def worker_report(db):
    registered = workers(db)
    warnings = [
        f"Claude worker {row['model']} ({row['effort']}) uses legacy dontAsk. "
        "Remove and re-register the worker before dispatch."
        for row in registered if (row["harness"], row["permission_mode"]) == ("claude", "dontAsk")
    ]
    return {"workers": registered, **({"warnings": warnings} if warnings else {})}


def matches_decision(row, identity):
    if row.get("scope") == "pool":
        pool = row["pool"]
        return pool["route"] == identity["route"] and (
            pool["route"] != "default" or pool["harness"] == identity["harness"])
    # Unbound grants do not confer authority on an agent.
    return all(row[key] == identity[key] for key in AGENT_KEY)


def agent_cards(db, args):
    if args.attempt_id is not None:
        if db is None:
            raise LedgerError("unknown_attempt", "No ledger exists for this attempt.")
        attempt = resolve_attempt(db, args)
        harness, route, model, effort = (attempt[k] for k in AGENT_KEY)
    else:
        harness, model, effort = args.harness, args.model, args.effort
        route = args.route or (default_route(db, harness) if db is not None else None)
    agents = [] if db is None else db.execute("""
        SELECT * FROM agents WHERE harness=? AND route=? AND model=? AND (? IS NULL OR effort=?)
        ORDER BY effort""", (harness, route, model, effort, effort)).fetchall()
    if not agents:
        raise LedgerError("unknown_agent", "No agent matches the selector.",
                          f"Run {follow(args, 'worker list')} for registered workers and {follow(args, 'harness list')} for default routes.")

    at = timestamp(now())
    registered_leads, registered_workers = leads(db), workers(db)
    settings = next((row for row in harness_settings(db) if row["harness"] == harness), None)
    notes = worker_notes(db, harness, model=model)
    acceptances = [row for row in latest_acceptances(db) if (row["harness"], row["route"]) == (harness, route)]
    decisions = event_log(db, at, active_only=True)["decisions"]
    matrix = matrix_rows(db, at)
    cards = []
    for agent in agents:
        identity = {key: agent[key] for key in AGENT_KEY}
        is_lead = identity in registered_leads
        worker = next((row for row in registered_workers
                       if all(row[k] == identity[k] for k in ("harness", "model", "effort"))), None)
        if worker:
            worker = dict(worker, shared_across_routes=True,
                          template_name=herdr.template_name(harness, model, identity["effort"]))
        bindings = []
        ids = dict(db.execute("SELECT role, id FROM bindings WHERE agent_id=?", (agent["id"],)))
        for row in matrix:
            if all(row[key] == identity[key] for key in AGENT_KEY):
                scores = event_log(db, at, assessment_binding=ids[row["role"]], limit=5)["assessments"]
                bindings.append({**{k: v for k, v in row.items() if k not in AGENT_KEY}, "assessments": scores})
        cards.append(dict(identity=identity, is_lead=is_lead, worker=worker, bindings=bindings,
                          notes=notes, settings=settings, acceptances=acceptances,
                          decisions=[row for row in decisions if matches_decision(row, identity)],
                          launcher_key=herdr.PROGRAM_KEYS.get(harness) if is_lead else None))
    return {"cards": cards}


def set_harness(db, args, at):
    report = {}
    if args.capability is not None or args.clear_capabilities:
        capabilities = args.capability or []
        for name in capabilities:
            row = require_catalog_name(db, "capabilities", name, args=args)
            require_new_catalog_use(row, "capabilities")
        db.execute("""INSERT INTO harness_settings(harness,updated_at) VALUES (?,?)
            ON CONFLICT (harness) DO UPDATE SET updated_at=excluded.updated_at""", (args.harness, at))
        db.execute("DELETE FROM harness_capabilities WHERE harness=?", (args.harness,))
        db.executemany("INSERT INTO harness_capabilities VALUES (?,?)", ((args.harness, v) for v in capabilities))
    if args.route is not None:
        previous = default_route(db, args.harness)
        if previous != args.route:
            report["warnings"] = [
                f"Route changed from {previous!r} to {args.route!r}. Capability tags and acceptance for the old "
                "route do not verify the new route. Run harness-probe again before using them."
            ]
        db.execute("""INSERT INTO harness_settings(harness,default_route,updated_at) VALUES (?,?,?)
            ON CONFLICT (harness) DO UPDATE SET default_route=excluded.default_route, updated_at=excluded.updated_at""",
            (args.harness, args.route, at))
    report["settings"] = next(row for row in harness_settings(db) if row["harness"] == args.harness)
    return report


def add_catalog_row(db, table, args):
    columns, _, _, _ = catalog_spec(table)
    if db.execute(f"SELECT 1 FROM {table} WHERE name=?", (args.name,)).fetchone():
        raise LedgerError("catalog_collision", f"Catalog name {args.name!r} already exists.")
    item = dict(name=args.name, builtin=False, **{col: getattr(args, col) for col in columns})
    insert(db, table, item)
    return item


def matrix_report(db, rows, args):
    capabilities = args.capability or []
    for name in capabilities:
        require_catalog_name(db, "capabilities", name, args=args)
    if args.role is not None:
        require_catalog_name(db, "roles", args.role, args=args)
        rows = [row for row in rows if row["role"] == args.role]
    notice = ""
    if not args.all_routes:
        rows, notice = select_current_routes(db, rows, show_notice=not capabilities)
    tags = {row["harness"]: row["capabilities"] for row in harness_settings(db)} if capabilities or args.json else {}
    if capabilities:
        required = set(capabilities)
        rows = [row for row in rows if required.issubset(tags.get(row["harness"], ()))]
    report = {"rows": rows, "markdown": render(rows, notice), "routes": "all" if args.all_routes else "current"}
    if args.json:
        roles = {args.role} if args.role is not None else {row["role"] for row in rows}
        report["roles"] = [{key: row[key] for key in ("name", "definition", "verification")}
                           for row in catalog(db, "roles") if row["name"] in roles]
        report["capabilities"] = {key: tags.get(key, []) for key in sorted({row["harness"] for row in rows})}
    if notice and not args.json:
        report["route_notice"] = notice
    return report


def prepare_removal(db, args):
    agent = agent_for(db, args)
    if agent is None:
        raise LedgerError("unknown_agent", "No agent matches the removal selector.")
    agent_id = agent["id"]
    if {key: agent[key] for key in AGENT_KEY} in leads(db):
        raise LedgerError("removal_blocked", "This agent is a registered Tech Lead.")
    pending = db.execute(f"""SELECT a.attempt_id FROM assignments a JOIN events e ON e.id=a.event_id
        JOIN bindings b ON b.id=e.binding_id WHERE b.agent_id=? AND {PENDING} ORDER BY e.id""", (agent_id,))
    attempts = [repr(row[0]) for row in pending]
    if attempts:
        raise LedgerError("removal_blocked", "Open attempts block agent removal: " + ", ".join(attempts))
    db.execute("CREATE TEMP TABLE removal_events (id INTEGER PRIMARY KEY)")
    db.execute("""INSERT INTO removal_events SELECT e.id FROM events e LEFT JOIN bindings b ON b.id=e.binding_id
        LEFT JOIN decisions d ON d.event_id=e.id WHERE b.agent_id=? OR d.agent_id=?""", (agent_id, agent_id))
    # A revoke belongs to its original grant or cooldown. The original defines its scope.
    db.execute("""INSERT INTO removal_events SELECT event_id FROM decisions
        WHERE revokes IN (SELECT id FROM removal_events) AND event_id NOT IN (SELECT id FROM removal_events)""")
    refs = db.execute("""SELECT decision_id, assessment_id, 'evidence' FROM decision_evidence
        WHERE assessment_id IN (SELECT id FROM removal_events) AND decision_id NOT IN (SELECT id FROM removal_events)
        UNION ALL SELECT event_id, revokes, 'revoke' FROM decisions
        WHERE revokes IN (SELECT id FROM removal_events) AND event_id NOT IN (SELECT id FROM removal_events)
        ORDER BY 1, 2""")
    dependencies = [f"decision #{src} {kind} to event #{dest}" for src, dest, kind in refs]
    if dependencies:
        raise LedgerError("removal_blocked", "Surviving references block agent removal: " + ", ".join(dependencies))
    return agent


def archive_database(path, at):
    directory = path.parent / "archive"
    if not paths.directory(directory):
        directory.mkdir(mode=0o700)
    stamp = datetime.fromisoformat(at).strftime("%Y%m%dT%H%M%S%fZ")
    fd, name = tempfile.mkstemp(dir=directory, prefix=f"ledger-{stamp}-", suffix=".db")
    os.close(fd)
    archive = Path(name)
    try:
        # The caller holds the home lock and an IMMEDIATE transaction on the source.
        # VACUUM must run on a separate connection outside that connection's transaction.
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source:
            validate_database(source, path)
            source.execute("VACUUM INTO ?", (str(archive),))
        with read_database(archive) as snapshot:
            if [row[0] for row in snapshot.execute("PRAGMA integrity_check")] != ["ok"]:
                raise LedgerError("archive_failed", f"Integrity check failed for ledger archive {archive}.")
        with archive.open("r+b") as stream:
            os.fsync(stream.fileno())
    except (ValueError, OSError, sqlite3.Error):
        archive.unlink(missing_ok=True)
        raise
    return archive


def delete_agent(db, agent):
    agent_id = agent["id"]
    db.execute("UPDATE bindings SET is_primary=0 WHERE agent_id=?", (agent_id,))
    db.execute("DELETE FROM decision_evidence WHERE decision_id IN (SELECT id FROM removal_events)")
    for table in ("decisions", "transitions", "assessments", "assignments"):
        db.execute(f"DELETE FROM {table} WHERE event_id IN (SELECT id FROM removal_events)")
    db.execute("DELETE FROM events WHERE id IN (SELECT id FROM removal_events)")
    db.execute("DELETE FROM bindings WHERE agent_id=?", (agent_id,))
    db.execute("DELETE FROM agents WHERE id=?", (agent_id,))
    db.execute("""DELETE FROM worker_notes WHERE harness=? AND model=? AND model<>'' AND NOT EXISTS (
        SELECT 1 FROM agents WHERE agents.harness=worker_notes.harness AND agents.model=worker_notes.model)""",
        (agent["harness"], agent["model"]))
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise LedgerError("invalid_ledger", "Foreign key check failed during agent removal.")
    through = high_water(db)
    for row in db.execute("""SELECT id,state,is_primary,owner_excluded,last_verified_at,verified_version,version_changed
                              FROM bindings ORDER BY id"""):
        if tuple(row)[1:] != replay(db, row["id"], through):
            raise LedgerError("invalid_ledger", f"Surviving binding #{row['id']} does not match its replayed history.")


def read_report(db, args, command):
    if command == "note_list":
        return {"notes": worker_notes(db, args.harness)}
    if command == "acceptance_list":
        if db is None:
            return {"acceptances": []}
        query = "SELECT * FROM acceptances"
        params = ()
        if args.harness is not None:
            query += " WHERE harness=?"
            params = (args.harness,)
        return {"acceptances": [dict(row) for row in db.execute(query + " ORDER BY id DESC", params)]}
    if command == "harness_list":
        return {"harnesses": harness_settings(db)}
    if command == "lead_list":
        return {"leads": leads(db)}
    if command == "worker_list":
        return worker_report(db)
    if command == "agent_show":
        return agent_cards(db, args)
    if command in ("role_list", "capability_list"):
        table = "roles" if command == "role_list" else "capabilities"
        return {table: catalog(db, table)}
    at = timestamp(now())
    if command == "matrix":
        return matrix_report(db, matrix_rows(db, at) if db is not None else [], args)
    if command in ("grant_list", "cooldown_list"):
        action = "approve-grant" if command == "grant_list" else "cooldown"
        decisions = event_log(db, at, active_only=True)["decisions"] if db is not None else []
        return {"decisions": [row for row in decisions if row["action"] == action]}
    if command == "log" and args.role is not None:
        require_catalog_name(db, "roles", args.role, args=args)
    if db is None:
        report = {"assignments": [], "decisions": [], "missing": True}
        if command == "log":
            report.update(assessments=[], transitions=[])
        return report
    if command == "status":
        return open_items(db, at, abbreviate=not (args.json or args.verbose))
    return history(db, args, at)


def publish_matrix(db, matrix, info, rows):
    previous = matrix.read_bytes() if info else None
    paths.atomic_file(matrix, render(*select_current_routes(db, rows)).encode(), 0o600, info)
    try:
        db.commit()
    except sqlite3.Error:
        if previous is None:
            matrix.unlink()
        else:
            paths.atomic_file(matrix, previous, stat.S_IMODE(info.st_mode), paths.regular(matrix))
        raise


def remove_agent(db, args, at, path, matrix, info):
    agent = prepare_removal(db, args)
    archive = archive_database(path, at)
    try:
        delete_agent(db, agent)
        publish_matrix(db, matrix, info, matrix_rows(db, at))
    except (OSError, ValueError, sqlite3.Error) as exc:
        exc.add_note(f"Verified archive: {archive}")
        raise
    return {"agent": {k: getattr(args, k) for k in AGENT_KEY}, "archive": str(archive),
            "reason": redact(args.reason), "actor": args.actor}


def write_report(db, args, command, at):
    if command == "note_set":
        return set_worker_note(db, args, at)
    if command == "note_remove":
        return clear_worker_note(db, args)
    if command == "acceptance_add":
        route = current_route(db, args)
        row = dict(harness=args.harness, harness_version=args.harness_version,
                   route=route, launch_mode=args.launch_mode,
                   result=args.result, report=args.report, actor=args.actor, created_at=at)
        row["id"] = insert(db, "acceptances", row)
        return {"acceptance": row}
    if command == "assign":
        return assign(db, args, at)
    if command == "assess":
        return assess(db, args, at)
    if command == "decide":
        return decide(db, args, at)
    if command in ("lead_set", "lead_remove"):
        return write_lead(db, args, at)
    if command in ("worker_add", "worker_remove"):
        return write_worker(db, args, command)
    if command == "harness_set":
        return set_harness(db, args, at)
    if command in ("role_add", "capability_add"):
        table = "roles" if command == "role_add" else "capabilities"
        key = "role" if command == "role_add" else "capability"
        return {key: add_catalog_row(db, table, args)}
    return {}


def run(home, args):
    command = args.command
    if getattr(args, "action", None) is not None:
        command = "decide"
    elif getattr(args, "operation", None) is not None:
        command += "_" + args.operation
    validate_args(args, command)
    local = home / ".agents/local"
    path, matrix = local / "ledger.db", local / "matrix.md"
    if command == "agent_remove" and args.dry_run:
        if database_info(path) is None:
            raise LedgerError("unknown_agent", "No agent matches the removal selector.")
        with read_database(path) as db:
            db.execute("PRAGMA temp_store=MEMORY")
            agent = prepare_removal(db, args)
            bindings = [dict(row) for row in db.execute("SELECT * FROM bindings WHERE agent_id=? ORDER BY id", (agent["id"],))]
            events = [dict(row) for row in db.execute("SELECT * FROM events WHERE id IN (SELECT id FROM removal_events) ORDER BY id")]
            details = {}
            for table in ("assignments", "assessments", "transitions", "decisions"):
                details[table] = [dict(row) for row in db.execute(f"SELECT * FROM {table} WHERE event_id IN (SELECT id FROM removal_events) ORDER BY event_id")]
            details["decision_evidence"] = [dict(row) for row in db.execute("SELECT * FROM decision_evidence WHERE decision_id IN (SELECT id FROM removal_events) ORDER BY decision_id")]
            notes = []
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='worker_notes'").fetchone():
                notes = [dict(row) for row in db.execute("""SELECT * FROM worker_notes WHERE harness=? AND model=? AND model<>''
                    AND NOT EXISTS (SELECT 1 FROM agents WHERE harness=? AND model=? AND id<>?)""",
                    (agent["harness"], agent["model"], agent["harness"], agent["model"], agent["id"]))]
            return {"dry_run": True, "agent": {k: agent[k] for k in AGENT_KEY}, "bindings": bindings,
                    "events": events, "details": details, "worker_notes": notes,
                    "archive_directory": str(path.parent / "archive"), "matrix": str(matrix)}
    if command.endswith("_list") or command in ("status", "log", "agent_show") or (
            command == "matrix" and not args.refresh):
        if database_info(path) is None:
            return read_report(None, args, command)
        with read_database(path) as db:
            return read_report(db, args, command)

    with paths.installation_lock(home, timeout=5):
        if command == "note_remove" and database_info(path) is None:
            return clear_worker_note(None, args)
        if command == "lead_remove" and database_info(path) is None:
            return write_lead(None, args, None)
        if command in ("worker_add", "lead_set"):
            record = home / ".agents/gongyu.json"
            try:
                receipt = saved_record(record)
            except ValueError as exc:
                raise ValueError(f"Cannot use {record}: {exc}") from exc
            selected = receipt["harnesses"] if receipt else []
            if args.harness not in selected:
                if command == "lead_set":
                    raise LedgerError("invalid_state", f"Tech Lead harness {args.harness} is not selected in the installation receipt.",
                                      "Run gongyu apply to select the harness, then retry gongyu lead set.")
                expanded = ",".join([*selected, args.harness])
                raise LedgerError("invalid_state", f"Worker harness {args.harness} is not selected in the installation receipt.",
                                  f"Run {follow(args, f'apply --harnesses {expanded}')} with the intended runtime "
                                  "and installation home flags, then retry gongyu worker add.")
        require_writer_sqlite()
        database = check_database_creation(path)
        if command == "assign" and args.harness_version is None:
            observe_new_attempt(path, database, args)
        elif command == "acceptance_add":
            if args.route is not None:
                with read_database(path) if database else nullcontext() as db:
                    current_route(db, args)
            observe_acceptance(args)
        if not database:
            # Validate against the same fresh schema before publishing a ledger or matrix.
            with closing(sqlite3.connect(":memory:")) as empty:
                empty.row_factory = sqlite3.Row
                empty.executescript(SCHEMA)
                empty.execute("BEGIN IMMEDIATE")
                sync_catalogs(empty)
                if command == "matrix":
                    matrix_report(empty, [], args)
                elif command == "agent_remove":
                    prepare_removal(empty, args)
                else:
                    write_report(empty, copy(args), command, timestamp(now()))
            local.mkdir(parents=True, exist_ok=True)
            paths.atomic_file(path, initial_database(), 0o600, None)
        with write_database(path) as db:
            at = timestamp(now())
            after = high_water(db)
            sync_catalogs(db)
            route_update = command == "harness_set" and args.route is not None
            rebuild = command in ("assess", "decide", "matrix", "agent_remove") or route_update
            info = paths.regular(matrix) if rebuild else None
            if route_update and info is None:
                rebuild = False  # A route change refreshes an existing snapshot; it does not create one.
            if info and info.st_nlink != 1:
                raise ValueError("Expected an independent matrix file")
            if command == "agent_remove":
                return remove_agent(db, args, at, path, matrix, info)
            report = write_report(db, args, command, at)
            check_payloads(db, after)
            if not rebuild:
                db.commit()
                return report
            rows = matrix_rows(db, at)
            if command == "matrix":
                report = matrix_report(db, rows, args)
            publish_matrix(db, matrix, info, rows)
            return report
