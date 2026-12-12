"""Local assignment evidence, lifecycle decisions, and the derived routing snapshot."""

import math
import re
import shutil
import sqlite3
import stat
import tempfile
import uuid
from collections import Counter
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from itertools import islice
from pathlib import Path

from . import paths
from .guidance import follow
from .text import printable


KEY = ("harness", "route", "model", "effort", "role")
FLAGS = (("is_primary", "primary"), ("active", "open"), ("reverify", "reverify"),
         ("cooldown", "cooldown"), ("owner_excluded", "excluded"))
OUTCOMES = ("pass", "material_failure", "inconclusive")
ACTIONS = ("promote-primary", "clear-primary", "retire", "retest", "approve-grant", "cooldown")
MAX_BYTES = 6000
HEADER = "# Routing Matrix\n\n| Role | Harness | Route | Model | Effort | State | Flags |\n|---|---|---|---|---|---|---|\n"
SCHEMA = """
CREATE TABLE role_states (
    id INTEGER PRIMARY KEY, harness TEXT NOT NULL, route TEXT NOT NULL, model TEXT NOT NULL,
    effort TEXT NOT NULL, role TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'untested'
        CHECK (state IN ('untested','trial','qualified','retired')),
    is_primary INTEGER NOT NULL DEFAULT 0 CHECK (NOT is_primary OR state = 'qualified'),
    owner_excluded INTEGER NOT NULL DEFAULT 0, last_verified_at TEXT,
    verified_version TEXT NOT NULL DEFAULT '', version_changed INTEGER NOT NULL DEFAULT 0,
    UNIQUE(harness, route, model, effort, role)
);
CREATE UNIQUE INDEX one_primary ON role_states(role) WHERE is_primary;
CREATE TABLE events (
    id INTEGER PRIMARY KEY, role_id INTEGER REFERENCES role_states, created_at TEXT NOT NULL
);
CREATE INDEX role_events ON events(role_id, id);
CREATE TABLE assignments (
    event_id INTEGER UNIQUE NOT NULL REFERENCES events, attempt_id TEXT PRIMARY KEY NOT NULL,
    task_id TEXT NOT NULL, harness_version TEXT NOT NULL, complexity TEXT NOT NULL, mode TEXT NOT NULL,
    trust_level TEXT NOT NULL, capabilities TEXT NOT NULL, brief TEXT NOT NULL, reason TEXT NOT NULL,
    terminal_id TEXT NOT NULL, worktree TEXT NOT NULL
);
CREATE TABLE assessments (
    id INTEGER PRIMARY KEY REFERENCES events, attempt_id TEXT NOT NULL REFERENCES assignments,
    outcome TEXT NOT NULL, assessor TEXT NOT NULL, reason TEXT NOT NULL, evidence TEXT NOT NULL,
    target_rev TEXT NOT NULL, true_catches INTEGER NOT NULL, false_positives INTEGER NOT NULL,
    rework INTEGER NOT NULL, scope_clean INTEGER, elapsed_s REAL, supersedes INTEGER UNIQUE REFERENCES assessments,
    guardrail_breach INTEGER NOT NULL, lesson TEXT NOT NULL
);
CREATE INDEX assessed_attempt ON assessments(attempt_id);
CREATE TABLE decisions (
    id INTEGER PRIMARY KEY REFERENCES events, action TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL,
    attempt_id TEXT REFERENCES assignments, target TEXT, expires_at TEXT, evidence_ids TEXT NOT NULL
);
CREATE INDEX decision_expiry ON decisions(action, expires_at);
PRAGMA user_version=1;
PRAGMA application_id=0x474f4e47;
"""


def now():
    return datetime.now(timezone.utc)


def timestamp(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def redact(text):
    patterns = (r"\b(?:github_pat_|gh[pousr]_|sk-|xox[baprs]-)[\w-]{8,}", r"\bAKIA[A-Z0-9]{16}\b",
                r"\beyJ[\w-]+\.[\w-]+\.[\w-]+", r"(?i)\b(?:Bearer|Authorization:\s*Basic)\s+[\w/=.+\-]+",
                r'''(?i)\b(?:[\w-]+[_-])?(?:password|passwd|secret|token|api[_-]?key)["']?\s*[=:]\s*(?:"[^"]*"|'[^']*'|[^\s,;]+)''',
                r"(?s)-----BEGIN [^-]*PRIVATE KEY-----.*?(?:-----END [^-]*PRIVATE KEY-----|$)",
                r"(?i)(?<=://)[^/\s:@]+:[^/\s@]+@")
    for pattern in patterns:
        text = re.sub(pattern, "[redacted]", text)
    return text


def initial_database():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ledger.db"
        with closing(sqlite3.connect(path)) as db:
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise ValueError("SQLite WAL mode is unavailable")
            db.executescript(SCHEMA)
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
                    if not (line.startswith("|") and line.endswith("|")):
                        continue
                    if line not in header and not re.fullmatch(r"[|:\s-]+", line):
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
            validate_database(db)
            yield db
        if before != signature():
            raise ValueError("Ledger changed during inspection. Retry the command.")


def validate_database(db):
    application = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if application != 0x474F4E47 or version != 1:
        raise ValueError("Unknown ledger schema")
    for table in ("events", "role_states", "assignments", "assessments", "decisions"):
        db.execute(f"SELECT 1 FROM {table} LIMIT 0")


ACTIVE_DECISIONS = "action IN ('approve-grant','cooldown') AND (expires_at IS NULL OR expires_at>?)"


def diagnostics(local):
    path = local / "ledger.db"
    result = dict(exists=False, valid=False, open_attempts=0, matrix_bytes=0, active_decisions=0)
    try:
        result["exists"] = paths.regular(path) is not None
        matrix = paths.regular(local / "matrix.md")
        result["matrix_bytes"] = matrix.st_size if matrix else 0
        if result["exists"]:
            with read_database(path) as db:
                result["open_attempts"] = db.execute("SELECT COUNT(*) FROM assignments a WHERE NOT EXISTS "
                    "(SELECT 1 FROM assessments s WHERE s.attempt_id=a.attempt_id)").fetchone()[0]
                result["active_decisions"] = db.execute(
                    f"SELECT COUNT(*) FROM decisions WHERE {ACTIVE_DECISIONS}", (timestamp(now()),)).fetchone()[0]
                check = db.execute("PRAGMA quick_check").fetchone()[0]
                if check != "ok":
                    raise ValueError(check)
                result["valid"] = True
    except (OSError, sqlite3.Error, ValueError) as exc:
        result.update(valid=False, open_attempts=0, active_decisions=0, error=str(exc).split("\n", 1)[0][:256])
    return result


def event(db, role_id, at):
    return db.execute("INSERT INTO events(role_id,created_at) VALUES (?,?)", (role_id, at)).lastrowid


def insert(db, table, values):
    columns = ",".join(values)
    placeholders = ",".join("?" for _ in values)
    db.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(values.values()))


def role_for(db, args):
    key = tuple(getattr(args, name) for name in KEY)
    if any(not value or not value.strip() for value in (args.harness, args.model, args.role, args.route)):
        raise ValueError("Specify --harness, --model and --role, or identify an assignment with --attempt-id")
    columns = ",".join(KEY)
    db.execute(f"INSERT INTO role_states({columns}) VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING", key)
    return db.execute(f"SELECT * FROM role_states WHERE ({columns})=(?,?,?,?,?)", key).fetchone()


def assignment(db, attempt_id):
    return db.execute("""SELECT a.*, e.created_at, e.role_id, r.harness, r.route, r.model, r.effort, r.role
        FROM assignments a JOIN events e ON e.id=a.event_id JOIN role_states r ON r.id=e.role_id
        WHERE attempt_id=?""", (attempt_id,)).fetchone()


def unknown_attempt(args):
    return ValueError(f"Unknown attempt ID: {args.attempt_id!r}. "
                      f"Run {follow(args, 'ledger open')} to find pending attempts "
                      "or check the original assign receipt.")


def version_changed(verified, observed):
    return bool(verified and observed and verified != observed)


def assign(db, args, at):
    attempt_id = args.attempt_id if args.attempt_id is not None else uuid.uuid4().hex
    if not attempt_id.strip() or not args.task_id.strip():
        raise ValueError("Task and attempt IDs must contain text")
    row = assignment(db, attempt_id)
    if row is None:
        for key, default in (("route", "default"), ("effort", ""), ("mode", "primary"), ("trust_level", "trusted")):
            if getattr(args, key) is None:
                setattr(args, key, default)
        role = role_for(db, args)
        fields = ("task_id", "harness_version", "complexity", "mode", "trust_level", "capabilities", "brief",
                  "terminal_id", "worktree")
        insert(db, "assignments", dict(event_id=event(db, role["id"], at), attempt_id=attempt_id,
               reason=redact(args.reason), **{key: getattr(args, key) for key in fields}))
        if role["state"] == "qualified" and version_changed(role["verified_version"], args.harness_version):
            db.execute("UPDATE role_states SET version_changed=1 WHERE id=?", (role["id"],))
        row = assignment(db, attempt_id)
    else:
        conflicts = ["--" + key.replace("_", "-") for key in ("task_id", *KEY, "mode", "trust_level")
                     if getattr(args, key) is not None and getattr(args, key) != row[key]]
        if conflicts:
            raise ValueError("Assignment identity conflicts with the existing attempt: " + ", ".join(conflicts))
    return {"assignment": {key: row[key] for key in row.keys() if key not in ("event_id", "role_id")}}


def expired_verification(at, verified):
    return bool(verified and datetime.fromisoformat(at) - datetime.fromisoformat(verified) > timedelta(days=21))


def record_decision(db, role_id, at, action, actor, reason, *, attempt_id=None, target=None, expires_at=None, evidence=()):
    decision_id = event(db, role_id, at)
    insert(db, "decisions", dict(id=decision_id, action=action, actor=actor, reason=redact(reason),
           attempt_id=attempt_id, target=target, expires_at=expires_at, evidence_ids=",".join(map(str, evidence))))
    return decision_id


def recompute(db, role_id, *, through=None):
    """Update a binding from its events, or read its historical state through a receipt ID."""
    rows = db.execute("""SELECT e.created_at, a.harness_version AS observed, s.outcome, s.scope_clean, s.guardrail_breach,
            task.task_id, task.harness_version, d.action, d.actor
        FROM events e LEFT JOIN assignments a ON a.event_id=e.id LEFT JOIN assessments s ON s.id=e.id
        LEFT JOIN assignments task ON task.attempt_id=s.attempt_id LEFT JOIN decisions d ON d.id=e.id
        WHERE e.role_id=? AND e.id<=COALESCE(?, e.id) AND (s.guardrail_breach=1 OR NOT EXISTS (
            SELECT 1 FROM assessments newer WHERE newer.supersedes=e.id AND newer.id<=COALESCE(?, newer.id)))
        ORDER BY e.id""", (role_id, through, through))
    state, primary, excluded = "untested", False, False
    verified, version, changed = None, "", False
    scores = {}
    for row in rows:
        action, outcome, at = row["action"], row["outcome"], row["created_at"]
        observed = row["observed"] or row["harness_version"]
        if state == "qualified" and version_changed(version, observed):
            changed = True
        if row["actor"] == "automatic" and action != "clear-primary":
            continue  # These rows audit transitions already derived from evidence.
        if row["guardrail_breach"] or action == "retire":
            state, primary, changed = "retired", False, False
            excluded |= row["actor"] == "owner"
            scores.clear()
        elif action == "retest":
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
    if through is None:
        db.execute("""UPDATE role_states SET state=?, is_primary=?, owner_excluded=?, last_verified_at=?,
            verified_version=?, version_changed=? WHERE id=?""", (state, primary, excluded, verified, version, changed, role_id))
    return state


def assess(db, args, at):
    row = assignment(db, args.attempt_id)
    if row is None:
        raise unknown_attempt(args)
    if min(args.true_catches, args.false_positives, args.rework) < 0 or (
            args.elapsed_s is not None and (not math.isfinite(args.elapsed_s) or args.elapsed_s < 0)):
        raise ValueError("Assessment counts and elapsed time must be finite and nonnegative")
    if args.supersedes is not None:
        prior = db.execute("""SELECT a.task_id, e.role_id FROM assessments s JOIN assignments a ON a.attempt_id=s.attempt_id
            JOIN events e ON e.id=s.id WHERE s.id=?""", (args.supersedes,)).fetchone()
        if not prior or tuple(prior) != (row["task_id"], row["role_id"]):
            raise ValueError("Supersede an assessment for the same task and agent-role binding")
    role_id = row["role_id"]
    fields = ("attempt_id", "outcome", "assessor", "evidence", "target_rev", "true_catches", "false_positives",
              "rework", "elapsed_s", "guardrail_breach")
    clean = None if args.scope_clean is None else args.scope_clean == "true"
    values = dict(reason=redact(args.reason), lesson=redact(args.lesson)[:160], scope_clean=clean,
                  **{key: getattr(args, key) for key in fields})
    if args.supersedes is None:
        latest = db.execute("""SELECT s.* FROM assessments s WHERE s.attempt_id=? AND (
            s.guardrail_breach=1 OR NOT EXISTS (SELECT 1 FROM assessments newer WHERE newer.supersedes=s.id))
            ORDER BY s.id DESC LIMIT 1""", (args.attempt_id,)).fetchone()
        if latest and all(latest[key] == value for key, value in values.items()):
            return {"assessment_id": latest["id"], "state": recompute(db, role_id, through=latest["id"])}
    before = db.execute("SELECT state FROM role_states WHERE id=?", (role_id,)).fetchone()[0]
    assessment_id = event(db, role_id, at)
    insert(db, "assessments", dict(id=assessment_id, supersedes=args.supersedes, **values))
    state = recompute(db, role_id)
    if before != state:
        record_decision(db, role_id, at, state, "automatic", f"{before} -> {state}",
                        attempt_id=args.attempt_id, evidence=[assessment_id])
    return {"assessment_id": assessment_id, "state": state}


def decide(db, args, at):
    if not args.reason.strip():
        raise ValueError("A decision requires a reason")
    if args.attempt_id is not None:
        attempt = assignment(db, args.attempt_id)
        if attempt is None:
            raise unknown_attempt(args)
        if any(getattr(args, k) and getattr(args, k) != attempt[k] for k in KEY if k != "route") or (
                args.route is not None and args.route != attempt["route"]):
            raise ValueError("Decision identity conflicts with the assignment")
        role = db.execute("SELECT * FROM role_states WHERE id=?", (attempt["role_id"],)).fetchone()
    elif args.action == "approve-grant" and not any(getattr(args, k) for k in KEY):
        role = None
    else:
        args.route = args.route or "default"
        role = role_for(db, args)
    role_id = role["id"] if role else None
    expiry = None
    if args.expires_at:
        value = datetime.fromisoformat(args.expires_at)
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        expiry = timestamp(value)
    if args.action == "approve-grant":
        if args.actor != "owner":
            raise ValueError("approve-grant requires --actor owner")
        if not (args.target or "").strip() or "*" in args.target:
            raise ValueError("An approval requires an exact --target")
    if args.action in ("approve-grant", "cooldown") and not expiry:
        raise ValueError(f"{args.action} requires --expires-at")
    if args.action == "retest":
        if role["owner_excluded"] and args.actor != "owner":
            raise ValueError("Only the owner can retest an owner-excluded agent")
        if role["state"] not in ("untested", "retired"):
            raise ValueError("Retest requires an untested or retired agent")
    if args.action == "promote-primary":
        if role["state"] != "qualified" and args.actor != "owner":
            raise ValueError("Only the owner can assign an unqualified primary")
        old = db.execute("SELECT id FROM role_states WHERE role=? AND id!=? AND is_primary",
                         (role["role"], role_id)).fetchone()
        if old:
            record_decision(db, old[0], at, "clear-primary", "automatic", "Another agent became primary for this role")
            db.execute("UPDATE role_states SET is_primary=0 WHERE id=?", (old[0],))
    evidence = []
    if args.evidence_ids:
        for token in args.evidence_ids.split(","):
            item = db.execute("SELECT id FROM assessments WHERE id=?", (token.strip(),)).fetchone()
            if item is None:
                raise ValueError("Unknown evidence ID")
            evidence.append(item[0])
    decision_id = record_decision(db, role_id, at, args.action, args.actor, args.reason, attempt_id=args.attempt_id,
                                  target=args.target, expires_at=expiry, evidence=evidence)
    if role and args.action not in ("approve-grant", "cooldown"):
        recompute(db, role_id)
    return {"decision_id": decision_id, "action": args.action}


def matrix_rows(db, at):
    rows = db.execute("""SELECT r.*, EXISTS (SELECT 1 FROM events e JOIN decisions d ON d.id=e.id
            WHERE e.role_id=r.id AND d.action='cooldown' AND d.expires_at>?) AS cooldown,
        EXISTS (SELECT 1 FROM events e JOIN assignments a ON a.event_id=e.id WHERE e.role_id=r.id
            AND NOT EXISTS (SELECT 1 FROM assessments s WHERE s.attempt_id=a.attempt_id)) AS active
        FROM role_states r ORDER BY is_primary DESC, active DESC, cooldown DESC, (state='trial') DESC,
            (state='qualified') DESC, role, harness, route, model, effort""", (at,))
    result = []
    for row in rows:
        item = {key: row[key] for key in (*KEY, "state", "last_verified_at")}
        item.update({key: bool(row[key]) for key in ("is_primary", "owner_excluded", "cooldown", "active")})
        item["reverify"] = bool(row["state"] == "qualified" and (
            row["version_changed"] or expired_verification(at, row["last_verified_at"])))
        result.append(item)
    return result


def render(rows):
    lines, size, omitted = [HEADER], len(HEADER), Counter()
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
    return "".join(lines)


def open_items(db, at):
    rows = db.execute("""SELECT a.attempt_id, a.task_id, r.role, r.harness, r.route, r.model, r.effort,
        a.mode, a.trust_level, a.terminal_id, a.worktree, e.created_at
        FROM assignments a JOIN events e ON e.id=a.event_id JOIN role_states r ON r.id=e.role_id
        WHERE NOT EXISTS (SELECT 1 FROM assessments s WHERE s.attempt_id=a.attempt_id) ORDER BY e.id""")
    assignments = []
    for row in rows:
        item = dict(row)
        item["agent"] = {key: item.pop(key) for key in KEY if key != "role"}
        assignments.append(item)
    active = db.execute(f"""SELECT d.*, e.created_at, r.harness, r.route, r.model, r.effort, r.role
        FROM decisions d JOIN events e ON e.id=d.id LEFT JOIN role_states r ON r.id=e.role_id
        WHERE {ACTIVE_DECISIONS} ORDER BY d.id""", (at,))
    return {"assignments": assignments, "decisions": list(map(dict, active))}


def run(home, args):
    for key, value in vars(args).items():
        if key not in ("reason", "lesson", "home") and isinstance(value, str) and redact(value) != value:
            raise ValueError(f"Remove the credential from --{key.replace('_', '-')}")
    local = home / ".agents/local"
    path, matrix = local / "ledger.db", local / "matrix.md"
    with paths.installation_lock(home, timeout=5):
        if not check_database_creation(path):
            local.mkdir(parents=True, exist_ok=True)
            paths.atomic_file(path, initial_database(), 0o600, None)
        with closing(sqlite3.connect(path, isolation_level=None)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            validate_database(db)
            db.execute("BEGIN IMMEDIATE")
            at = timestamp(now())
            command = args.ledger_command
            if command == "assign":
                return assign(db, args, at)
            if command == "open":
                return open_items(db, at)
            info = paths.regular(matrix)
            if info and info.st_nlink != 1:
                raise ValueError("Expected an independent matrix file")
            report = {}
            if command == "assess":
                report = assess(db, args, at)
            elif command == "decide":
                report = decide(db, args, at)
            rows = matrix_rows(db, at)
            text = render(rows)
            previous = matrix.read_bytes() if info else None
            paths.atomic_file(matrix, text.encode(), 0o600, info)
            try:
                db.commit()
            except sqlite3.Error:
                if previous is None:
                    matrix.unlink()
                else:
                    paths.atomic_file(matrix, previous, stat.S_IMODE(info.st_mode), paths.regular(matrix))
                raise
            if command == "matrix":
                if args.role is not None:
                    rows = [row for row in rows if row["role"] == args.role]
                report.update(rows=rows, markdown=render(rows))
            return report
