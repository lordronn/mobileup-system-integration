#!/usr/bin/env python3
"""Structured, project-local memory. No transcript or environment imports."""

import argparse
from collections import Counter
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import os
import uuid
from urllib.parse import urlsplit

from workflow_evidence import artifact_manifest, snapshot, validate_artifacts, validate_local_file
from project_identity import (safe_path, database_path, metadata_path, read_identity,
                              create_identity, read_db_uuid, probe_database)
from skill_integrity import require_skills

SCHEMA_VERSION = 4
KINDS = ("session", "task", "decision", "check", "event")
STATUSES = ("planned", "in_progress", "blocked", "done", "cancelled")
CHECK_STATUSES = ("passed", "failed", "blocked", "pending", "skipped")
SCHEMA = (
    """CREATE TABLE entries (
        id INTEGER PRIMARY KEY,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        kind TEXT NOT NULL CHECK(kind IN ('session','task','decision','check','event')),
        summary TEXT NOT NULL CHECK(length(summary) BETWEEN 1 AND 2000),
        task TEXT, status TEXT, actor TEXT NOT NULL, source TEXT NOT NULL,
        revision TEXT, model TEXT, effort TEXT
    )""",
    """CREATE TABLE tasks (
        id TEXT PRIMARY KEY, title TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('planned','in_progress','blocked','done','cancelled')),
        latest_entry INTEGER NOT NULL REFERENCES entries(id)
    )""",
    """CREATE TABLE links (
        entry_id INTEGER NOT NULL REFERENCES entries(id), kind TEXT NOT NULL,
        location TEXT NOT NULL, PRIMARY KEY(entry_id,kind,location)
    )""",
    "CREATE INDEX entries_kind_task ON entries(kind,task,id DESC)",
    """CREATE VIRTUAL TABLE entries_fts USING fts5(
        summary, task, actor, source, content='entries', content_rowid='id',
        tokenize='unicode61'
    )""",
    """CREATE TRIGGER entries_insert AFTER INSERT ON entries BEGIN
        INSERT INTO entries_fts(rowid,summary,task,actor,source)
        VALUES(new.id,new.summary,new.task,new.actor,new.source);
    END""",
)


# V2 is additive: v1 entries, task rows, artifact links and FTS history are retained.
SCHEMA_V2 = (
    """CREATE TABLE assignments (
        id INTEGER PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks(id),
        generation INTEGER NOT NULL CHECK(generation > 0), attempt TEXT NOT NULL,
        spec TEXT NOT NULL, spec_digest TEXT NOT NULL, contracts TEXT NOT NULL,
        owner TEXT, required_checks TEXT NOT NULL,
        payload TEXT NOT NULL, entry_id INTEGER NOT NULL REFERENCES entries(id),
        UNIQUE(task,generation), UNIQUE(task,attempt)
    )""",
    """CREATE TABLE runs (
        id INTEGER PRIMARY KEY, run TEXT NOT NULL UNIQUE,
        assignment_id INTEGER NOT NULL REFERENCES assignments(id), criterion TEXT NOT NULL,
        command TEXT NOT NULL, environment TEXT NOT NULL, actor TEXT NOT NULL, source TEXT NOT NULL,
        snapshot TEXT NOT NULL, payload TEXT NOT NULL, begin_entry INTEGER NOT NULL REFERENCES entries(id),
        finish_entry INTEGER REFERENCES entries(id), end_snapshot TEXT, status TEXT,
        disposition TEXT, artifacts TEXT
    )""",
    "CREATE INDEX runs_assignment_criterion ON runs(assignment_id,criterion,id DESC)",
    """CREATE TABLE deliveries (
        event_id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL,
        result TEXT NOT NULL, entry_id INTEGER NOT NULL REFERENCES entries(id)
    )""",
    """CREATE TABLE completions (
        assignment_id INTEGER PRIMARY KEY REFERENCES assignments(id),
        snapshot TEXT NOT NULL, entry_id INTEGER NOT NULL REFERENCES entries(id)
    )""",
)


SCHEMA_V3 = (
    """CREATE TABLE recovery (
        assignment_id INTEGER PRIMARY KEY REFERENCES assignments(id),
        state TEXT NOT NULL CHECK(state IN ('active','paused','blocked','interrupted','cancelled')),
        reason TEXT NOT NULL, last_step TEXT NOT NULL, next_action TEXT NOT NULL,
        artifacts TEXT NOT NULL, known_effect TEXT NOT NULL, retryable INTEGER NOT NULL,
        retry_count INTEGER NOT NULL CHECK(retry_count >= 0),
        retry_limit INTEGER NOT NULL CHECK(retry_limit >= 0),
        latest_entry INTEGER NOT NULL REFERENCES entries(id),
        no_commit INTEGER NOT NULL DEFAULT 0 CHECK(no_commit IN (0,1))
    )""",
    """CREATE TABLE commit_intents (
        intent TEXT PRIMARY KEY, assignment_id INTEGER NOT NULL UNIQUE REFERENCES assignments(id),
        snapshot TEXT NOT NULL, branch TEXT NOT NULL, parent TEXT, tree TEXT NOT NULL,
        entry_id INTEGER NOT NULL REFERENCES entries(id), commit_hash TEXT UNIQUE,
        association_entry INTEGER REFERENCES entries(id)
    )""",
)

DEFAULT_RETRY_LIMIT = 2


def git_output(root, *arguments):
    try:
        return subprocess.check_output(
            ["git", "-C", str(root), *arguments], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def project_root(checkout=None):
    checkout = Path(checkout or Path(__file__).resolve().parent.parent).resolve()
    top = git_output(checkout, "rev-parse", "--show-toplevel")
    if top and Path(top).resolve() == checkout:
        common = git_output(checkout, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if common:
            common_dir = Path(common).resolve()
            if common_dir.name == ".git":
                return common_dir.parent
    return checkout


def memory_path(root=None):
    return project_root(root) / ".project-memory" / "history.sqlite3"


@contextmanager
def transaction(connection):
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


SCHEMA_V4 = ("""CREATE TABLE project_identity (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), project_id TEXT NOT NULL
)""",)


def legacy_backup_matches(connection, backup):
    # Legacy adoption is explicit and compares the exact historical schema/rows
    # to an exclusive, quiet SQLite backup before mutating the canonical file.
    with closing(sqlite3.connect(database_path(backup).as_uri() + "?mode=ro&immutable=1", uri=True)) as saved:
        integrity(saved, (1, 2, 3))
        integrity(connection, (1, 2, 3))
        if connection.execute("PRAGMA user_version").fetchone()[0] != saved.execute("PRAGMA user_version").fetchone()[0]:
            raise ValueError("Legacy backup schema differs")
        query = "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
        schema = [tuple(row) for row in connection.execute(query)]
        if schema != [tuple(row) for row in saved.execute(query)]:
            raise ValueError("Legacy backup schema differs")
        for kind, name, _, _ in schema:
            if kind != "table":
                continue
            quoted = '"' + name.replace('"', '""') + '"'
            query = f"SELECT * FROM {quoted}"
            if Counter(tuple(row) for row in connection.execute(query)) != Counter(tuple(row) for row in saved.execute(query)):
                raise ValueError("Legacy backup rows differ")


def connect(path, project_id=None, legacy_backup=None):
    # Internal constructor, called after the public CLI's ownership guard.
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA_VERSION:
            with transaction(connection):
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    if connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                        raise ValueError("Unknown unversioned database; refusing to migrate")
                    stages = SCHEMA + SCHEMA_V2 + SCHEMA_V3 + SCHEMA_V4
                elif version in (1, 2, 3):
                    if legacy_backup is not None:
                        legacy_backup_matches(connection, legacy_backup)
                    stages = ((SCHEMA_V2 if version == 1 else ()) +
                              (SCHEMA_V3 if version < 3 else ()) + SCHEMA_V4)
                elif version == SCHEMA_VERSION:
                    stages = ()
                else:
                    raise ValueError(f"Unsupported memory schema {version}")
                for statement in stages:
                    connection.execute(statement)
                if stages:
                    connection.execute("INSERT INTO project_identity VALUES(1,?)", (project_id or str(uuid.uuid4()),))
                    connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        if project_id is not None and read_db_uuid(connection) != project_id:
            raise ValueError("Database belongs to another project")
        connection.execute("PRAGMA journal_mode=WAL").fetchall()
        return connection
    except BaseException:
        connection.close()
        raise


def validate_link(value, kind, canonical_root):
    if value.startswith("https://") and urlsplit(value).hostname:
        if kind == "artifact":
            raise ValueError("Artifact links must point to local canonical project files")
        parsed = urlsplit(value)
        if parsed.username or parsed.password or parsed.query:
            raise ValueError("Use public source URLs without credentials or query")
        return value
    if kind == "source" and re.fullmatch(r"[0-9a-fA-F]{7,64}", value):
        return value  # Explicit Git object reference, not a file path.
    if kind == "artifact":
        artifact_manifest(canonical_root, [value])
        return value
    name, separator, fragment = value.partition("#")
    if separator and (not fragment or "\n" in fragment or "\r" in fragment):
        raise ValueError("Invalid document fragment")
    path = Path(name)
    # Historical acceptance reports are explicit local documents even though
    # excluded from source snapshots to keep those snapshots stable.
    report = len(path.parts) == 2 and path.parts[0] == "docs" and path.name.endswith("ACCEPTANCE.md")
    validate_local_file(canonical_root, name, source=not report)
    return name + (separator + fragment if separator else "")


def clean_summary(value):
    summary = value.strip()
    if not 1 <= len(summary) <= 2000 or "\n" in summary or "\r" in summary:
        raise ValueError("Use a single concise summary (1–2000 characters), not a transcript")
    return summary


def insert_entry(connection, kind, summary, task, status, actor, source, revision=None,
                 model=None, effort=None, links=()):
    entry_id = connection.execute(
        """INSERT INTO entries(kind,summary,task,status,actor,source,revision,model,effort)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (kind, clean_summary(summary), task, status, actor, source, revision, model, effort),
    ).lastrowid
    connection.executemany("INSERT INTO links VALUES (?,?,?)",
                           ((entry_id, kind, location) for kind, location in sorted(set(links))))
    return entry_id


def record(connection, args, revision=None, canonical_root=None):
    if args.kind == "task":
        raise ValueError("Use assign, report and complete for task state; record cannot change it")
    if args.kind == "check":
        if args.status not in CHECK_STATUSES:
            raise ValueError("Check records require a check --status")
    elif args.status:
        raise ValueError("Only check records support --status; use report for task status")
    canonical_root = Path(canonical_root or project_root()).resolve()
    links = {(kind, validate_link(location, kind, canonical_root))
             for kind, values in (("document", args.document), ("artifact", args.artifact),
                                  ("source", args.reference)) for location in values}
    with transaction(connection):
        if args.task:
            if not connection.execute("SELECT 1 FROM tasks WHERE id=?", (args.task,)).fetchone():
                raise ValueError("First create the task with assign")
            if current_assignment(connection, args.task):
                raise ValueError("Versioned task: use report, run-begin/run-finish or complete")
        return insert_entry(connection, args.kind, args.summary, args.task, args.status,
                            args.actor, args.source, revision, args.model, args.effort, links)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def current_assignment(connection, task):
    return connection.execute(
        """SELECT a.*, t.status AS task_status FROM assignments a JOIN tasks t ON a.task=t.id
           WHERE a.task=? ORDER BY a.generation DESC LIMIT 1""", (task,)
    ).fetchone()


def assignment_for(connection, task, generation, attempt):
    return connection.execute(
        "SELECT * FROM assignments WHERE task=? AND generation=? AND attempt=?",
        (task, generation, attempt),
    ).fetchone()


def assignment_state(connection, assignment):
    current = current_assignment(connection, assignment["task"])
    if current["id"] != assignment["id"]:
        return "stale"
    if current["task_status"] in ("done", "cancelled"):
        return "terminal"
    if current["task_status"] == "blocked":
        return "suspended"
    return "current"


def require_text(value, name):
    if not value or not value.strip() or "\n" in value or "\r" in value or "\0" in value:
        raise ValueError(f"{name} must be a nonempty single line")
    return value


def source_hash(tree, name):
    path = Path(name)
    if path.is_absolute() or not path.parts or ".." in path.parts or path.as_posix() != name:
        raise ValueError("Assignment input must be a normalized project-relative source file")
    for item in tree["files"]:
        if item["path"] == name:
            return item["sha256"]
    raise ValueError(f"Assignment input missing or outside the included snapshot: {name}")


def spec_hash(tree, spec):
    if Path(spec).suffix != ".md":
        raise ValueError("SPEC must be a Markdown source file")
    return source_hash(tree, spec)


def check_assignment_inputs(assignment, tree):
    if spec_hash(tree, assignment["spec"]) != assignment["spec_digest"]:
        raise ValueError("Assigned SPEC changed; reassign affected task")
    for contract in json.loads(assignment["contracts"]):
        if source_hash(tree, contract["path"]) != contract["sha256"]:
            raise ValueError(f"Assigned contract changed; reassign affected task: {contract['path']}")


def assign(connection, args, checkout, revision=None):
    for name in ("task", "title", "attempt", "source"):
        require_text(getattr(args, name), name)
    owner = require_text(args.owner, "owner") if args.owner is not None else None
    contracts = sorted(set(args.contract))
    if args.actor != "lead":
        raise ValueError("Task assignments are recorded by lead")
    checks = sorted(set(require_text(check, "check") for check in args.require_check))
    if not checks:
        raise ValueError("At least one required check is needed")
    if args.expected_generation < 0:
        raise ValueError("Expected generation must be nonnegative")
    authorization = getattr(args, "authorization", None)
    if authorization is not None:
        require_text(authorization, "authorization")
    payload = encode(dict(task=args.task, title=args.title, spec=args.spec, attempt=args.attempt,
                          expected_generation=args.expected_generation, required_checks=checks,
                          contracts=contracts, owner=owner, source=args.source, actor=args.actor,
                          **({"authorization": authorization} if authorization else {})))
    with transaction(connection):
        prior = connection.execute("SELECT * FROM assignments WHERE task=? AND attempt=?",
                                   (args.task, args.attempt)).fetchone()
        if prior:
            if prior["payload"] != payload:
                raise ValueError("Attempt ID already used with a different assignment")
            return assignment_result(prior, duplicate=True)
        current = current_assignment(connection, args.task)
        generation = current["generation"] if current else 0
        if generation != args.expected_generation:
            raise ValueError("Current generation differs; reread context before assigning")
        tree = snapshot(checkout)
        digest = spec_hash(tree, args.spec)
        contract_hashes = [{"path": path, "sha256": source_hash(tree, path)} for path in contracts]
        changed_scope = False
        if current:
            old_contracts = json.loads(current["contracts"])
            changed_scope = (digest != current["spec_digest"] or
                sorted(item["sha256"] for item in contract_hashes) != sorted(item["sha256"] for item in old_contracts))
            pending = connection.execute("SELECT 1 FROM commit_intents WHERE assignment_id=? AND commit_hash IS NULL",
                                         (current["id"],)).fetchone()
            if pending:
                raise ValueError("Pending commit intent: recover before replacing assignment")
            if current["task_status"] == "cancelled" and not authorization:
                raise ValueError("Cancelled task requires explicit new user authorization")
            if current["task_status"] == "blocked":
                if not changed_scope or not authorization:
                    raise ValueError("Suspended task: use resume or explicitly authorize changed assignment inputs")
        elif connection.execute("SELECT 1 FROM tasks WHERE id=? AND status='cancelled'", (args.task,)).fetchone() and not authorization:
            raise ValueError("Cancelled task requires explicit new user authorization")
        result = create_assignment(connection, args.task, args.title, generation + 1, args.attempt,
                                   args.spec, digest, contract_hashes, owner, checks, payload, args.source, revision)
        if current:
            previous_recovery = recovery_row(connection, current)
            if (previous_recovery and current["task_status"] != "cancelled" and
                    not (changed_scope and authorization)):
                replacement = assignment_for(connection, args.task, generation + 1, args.attempt)
                save_checkpoint(connection, replacement, "active", "Explicit new assignment",
                    previous_recovery["last_step"], previous_recovery["next_action"],
                    json.loads(previous_recovery["artifacts"]), previous_recovery["known_effect"],
                    bool(previous_recovery["retryable"]), previous_recovery["retry_limit"], result["entry_id"],
                    retry_count=previous_recovery["retry_count"])
        return result


def create_assignment(connection, task, title, generation, attempt, spec, digest, contracts,
                      owner, checks, payload, source, revision):
    entry_id = insert_entry(connection, "task", f"Assignment {attempt}, generation {generation}",
                            task, "in_progress", "lead", source, revision,
                            links=[("document", spec), *(("document", item["path"]) for item in contracts)])
    connection.execute(
        """INSERT INTO tasks(id,title,status,latest_entry) VALUES (?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET title=excluded.title,status=excluded.status,
           latest_entry=excluded.latest_entry""", (task, title, "in_progress", entry_id))
    row_id = connection.execute(
        """INSERT INTO assignments(task,generation,attempt,spec,spec_digest,contracts,owner,required_checks,payload,entry_id)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (task, generation, attempt, spec, digest, encode(contracts), owner, encode(checks), payload, entry_id),
    ).lastrowid
    return assignment_result(connection.execute("SELECT * FROM assignments WHERE id=?", (row_id,)).fetchone())


def assignment_result(row, duplicate=False):
    return dict(task=row["task"], generation=row["generation"], attempt=row["attempt"],
                spec=row["spec"], spec_digest=row["spec_digest"], contracts=json.loads(row["contracts"]),
                owner=row["owner"], required_checks=json.loads(row["required_checks"]),
                entry_id=row["entry_id"], disposition="assigned", duplicate=duplicate)


def replay(connection, event_id, kind, payload):
    require_text(event_id, "event ID")
    prior = connection.execute("SELECT * FROM deliveries WHERE event_id=?", (event_id,)).fetchone()
    if prior:
        if prior["kind"] != kind or prior["payload"] != payload:
            raise ValueError("Event ID already used with a different payload")
        return dict(json.loads(prior["result"]), duplicate=True)
    return None


def save_delivery(connection, event_id, kind, payload, result):
    connection.execute("INSERT INTO deliveries VALUES (?,?,?,?,?)",
                       (event_id, kind, payload, encode(result), result["entry_id"]))
    return result


RECOVERY_STATES = ("active", "paused", "blocked", "interrupted", "cancelled")


def recovery_row(connection, assignment):
    return connection.execute("SELECT * FROM recovery WHERE assignment_id=?", (assignment["id"],)).fetchone()


def recovery_result(row):
    return dict(row, artifacts=json.loads(row["artifacts"]), retryable=bool(row["retryable"])) if row else None


def save_checkpoint(connection, assignment, state, reason, last_step, next_action, artifacts,
                    known_effect, retryable, retry_limit, entry_id, retry_count=None):
    prior = recovery_row(connection, assignment)
    count = prior["retry_count"] if prior else 0
    limit = prior["retry_limit"] if prior else DEFAULT_RETRY_LIMIT
    if retry_limit is not None:
        if retry_limit < 0 or (prior and retry_limit != limit):
            raise ValueError("Retry limit must be nonnegative and cannot change within a recovery chain")
        limit = retry_limit
    if retry_count is not None:
        count = retry_count
    connection.execute(
        """INSERT INTO recovery(assignment_id,state,reason,last_step,next_action,artifacts,
             known_effect,retryable,retry_count,retry_limit,latest_entry) VALUES (?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(assignment_id) DO UPDATE SET state=excluded.state,reason=excluded.reason,
             last_step=excluded.last_step,next_action=excluded.next_action,artifacts=excluded.artifacts,
             known_effect=excluded.known_effect,retryable=excluded.retryable,retry_count=excluded.retry_count,
             retry_limit=excluded.retry_limit,latest_entry=excluded.latest_entry""",
        (assignment["id"], state, reason, last_step, next_action, encode(artifacts), known_effect,
         int(retryable), count, limit, entry_id))
    return recovery_result(recovery_row(connection, assignment))


def checkpoint(connection, args, checkout, canonical_root, revision=None):
    for field in ("task", "attempt", "source", "reason", "last_step", "next_action"):
        require_text(getattr(args, field), field)
    if args.state not in RECOVERY_STATES:
        raise ValueError("Invalid recovery state")
    known_effect = clean_summary(args.known_effect) if args.known_effect else ""
    paths = sorted(set(args.artifact))
    payload = encode(dict(task=args.task, generation=args.generation, attempt=args.attempt, state=args.state,
                          reason=args.reason, last_step=args.last_step, next_action=args.next_action,
                          known_effect=known_effect, retryable=args.retryable, retry_limit=args.retry_limit,
                          artifacts=paths, source=args.source))
    with transaction(connection):
        prior = replay(connection, args.event_id, "checkpoint", payload)
        if prior:
            return prior
        assignment = assignment_for(connection, args.task, args.generation, args.attempt)
        if not assignment:
            raise ValueError("Unknown assignment")
        disposition = assignment_state(connection, assignment)
        if disposition == "current" and args.state == "active":
            check_assignment_inputs(assignment, snapshot(checkout))
        # A current suspended task can be cancelled explicitly, but may not be reopened via checkpoint.
        accepted = disposition == "current" or (disposition == "suspended" and args.state == "cancelled")
        if disposition == "suspended" and not recovery_row(connection, assignment) and args.state in ("blocked", "interrupted", "paused"):
            accepted = True  # A blocked V2 task can record its first recovery checkpoint.
        manifest = artifact_manifest(canonical_root, paths) if accepted else []
        status = ("in_progress" if args.state == "active" else "cancelled" if args.state == "cancelled" else "blocked")
        entry_id = insert_entry(connection, "task" if accepted else "event", args.reason,
                                args.task, status if accepted else None, "lead", args.source, revision,
                                links=[("artifact", item["path"]) for item in manifest])
        result = dict(entry_id=entry_id, disposition="accepted" if accepted else disposition,
                      state=args.state, duplicate=False)
        if accepted:
            result["recovery"] = save_checkpoint(connection, assignment, args.state, args.reason,
                args.last_step, args.next_action, manifest, known_effect, args.retryable, args.retry_limit, entry_id)
            connection.execute("UPDATE tasks SET status=?,latest_entry=? WHERE id=?", (status, entry_id, args.task))
        return save_delivery(connection, args.event_id, "checkpoint", payload, result)


def resume(connection, args, checkout, canonical_root, revision=None):
    for name in ("task", "attempt", "new_attempt", "source", "condition"):
        require_text(getattr(args, name), name)
    payload = encode(dict(task=args.task, generation=args.generation, attempt=args.attempt,
                          new_attempt=args.new_attempt, source=args.source, condition=args.condition))
    with transaction(connection):
        prior = replay(connection, args.event_id, "resume", payload)
        if prior:
            return prior
        assignment = assignment_for(connection, args.task, args.generation, args.attempt)
        if not assignment or assignment_state(connection, assignment) != "suspended":
            raise ValueError("Resume requires the current suspended assignment")
        state = recovery_row(connection, assignment)
        if not state or state["state"] not in ("paused", "blocked", "interrupted"):
            raise ValueError("Record an explicit suspended recovery checkpoint before resuming")
        retry = state["state"] in ("blocked", "interrupted")
        if retry and (not state["retryable"] or state["retry_count"] >= state["retry_limit"]):
            raise ValueError("Recovery retry unavailable or exhausted; inspect blocker")
        check_assignment_inputs(assignment, snapshot(checkout))
        manifest = json.loads(state["artifacts"])
        validate_artifacts(canonical_root, manifest)
        if connection.execute("SELECT 1 FROM assignments WHERE task=? AND attempt=?", (args.task, args.new_attempt)).fetchone():
            raise ValueError("Replacement attempt ID already used")
        title = connection.execute("SELECT title FROM tasks WHERE id=?", (args.task,)).fetchone()[0]
        result = create_assignment(connection, args.task, title, args.generation + 1, args.new_attempt,
                    assignment["spec"], assignment["spec_digest"], json.loads(assignment["contracts"]),
                    assignment["owner"], json.loads(assignment["required_checks"]),
                    encode(dict(resume=payload)), args.source, revision)
        new = assignment_for(connection, args.task, args.generation + 1, args.new_attempt)
        entry_id = result["entry_id"]
        result["recovery"] = save_checkpoint(connection, new, "active", args.condition, state["last_step"],
            state["next_action"], manifest, state["known_effect"], bool(state["retryable"]), state["retry_limit"],
            entry_id, retry_count=state["retry_count"] + int(retry))
        return save_delivery(connection, args.event_id, "resume", payload, result)


def report(connection, args, checkout, revision=None):
    for name in ("task", "attempt", "source", "actor"):
        require_text(getattr(args, name), name)
    if args.status not in ("in_progress", "blocked", "cancelled"):
        raise ValueError("Report status must be in_progress, blocked or cancelled")
    summary = clean_summary(args.summary)
    payload = encode(dict(task=args.task, generation=args.generation, attempt=args.attempt,
                          status=args.status, summary=summary, source=args.source, actor=args.actor))
    with transaction(connection):
        prior = replay(connection, args.event_id, "report", payload)
        if prior:
            return prior
        assignment = assignment_for(connection, args.task, args.generation, args.attempt)
        if not assignment:
            raise ValueError("Unknown assignment")
        disposition = assignment_state(connection, assignment)
        if disposition == "current":
            try:
                check_assignment_inputs(assignment, snapshot(checkout))
            except (ValueError, OSError):
                disposition = "stale"
        accepted = disposition == "current"
        if accepted and args.status == "cancelled" and args.actor != "lead":
            raise ValueError("Only the lead may cancel a current assignment")
        entry_id = insert_entry(connection, "task" if accepted else "event", summary,
                                args.task, args.status if accepted else None, args.actor, args.source, revision)
        if accepted:
            if args.status in ("blocked", "cancelled"):
                previous = recovery_row(connection, assignment)
                last_step = previous["last_step"] if previous else "See prior reports and runs"
                proof = json.loads(previous["artifacts"]) if previous else []
                effect = previous["known_effect"] if previous else ""
                save_checkpoint(connection, assignment, args.status, summary, last_step,
                                "Inspect blocker and explicitly resume" if args.status == "blocked" else "Do not resume cancelled task",
                                proof, effect, args.status == "blocked", None, entry_id)
            connection.execute("UPDATE tasks SET status=?,latest_entry=? WHERE id=?",
                               (args.status, entry_id, args.task))
        result = dict(entry_id=entry_id, disposition="accepted" if accepted else disposition, duplicate=False)
        return save_delivery(connection, args.event_id, "report", payload, result)


def run_begin(connection, args, checkout, revision=None):
    fields = ("task", "attempt", "run", "check", "check_command", "environment", "actor", "source")
    payload = encode(dict(generation=args.generation, **{
        name: require_text(getattr(args, name), name) for name in fields
    }))
    with transaction(connection):
        prior = connection.execute("SELECT * FROM runs WHERE run=?", (args.run,)).fetchone()
        if prior:
            if prior["payload"] != payload:
                raise ValueError("Run ID already used with a different payload")
            return dict(run=args.run, snapshot=prior["snapshot"], entry_id=prior["begin_entry"], duplicate=True)
        assignment = assignment_for(connection, args.task, args.generation, args.attempt)
        if not assignment or assignment_state(connection, assignment) != "current":
            raise ValueError("Run requires a current nonterminal assignment")
        tree = snapshot(checkout)
        check_assignment_inputs(assignment, tree)
        entry_id = insert_entry(connection, "check", f"Run {args.run} started: {args.check}", args.task,
                                "pending", args.actor, args.source, revision)
        connection.execute(
            """INSERT INTO runs(run,assignment_id,criterion,command,environment,actor,source,snapshot,payload,begin_entry)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (args.run, assignment["id"], args.check, args.check_command, args.environment, args.actor, args.source,
             tree["digest"], payload, entry_id),
        )
        return dict(run=args.run, snapshot=tree["digest"], entry_id=entry_id, duplicate=False)


def run_finish(connection, args, checkout, canonical_root, revision=None):
    require_text(args.source, "source")
    if args.status not in ("passed", "failed", "blocked", "skipped"):
        raise ValueError("Invalid run-finish status")
    summary = clean_summary(args.summary)
    paths = sorted(set(args.artifact))
    payload = encode(dict(run=args.run, status=args.status, summary=summary, source=args.source, artifact=paths))
    with transaction(connection):
        prior = replay(connection, args.event_id, "run-finish", payload)
        if prior:
            return prior
        run = connection.execute("SELECT * FROM runs WHERE run=?", (args.run,)).fetchone()
        if not run or run["finish_entry"] is not None:
            raise ValueError("Unknown run or run already finished")
        assignment = connection.execute("SELECT * FROM assignments WHERE id=?", (run["assignment_id"],)).fetchone()
        disposition = assignment_state(connection, assignment)
        try:
            tree = snapshot(checkout)
            end_snapshot = tree["digest"]
            if disposition == "current":
                check_assignment_inputs(assignment, tree)
                if end_snapshot != run["snapshot"]:
                    disposition = "stale"
        except (OSError, ValueError):
            end_snapshot = None
            disposition = "stale"
        if args.status == "passed" and not paths:
            raise ValueError("Passed runs require at least one artifact")
        artifacts = artifact_manifest(canonical_root, paths)
        for item in artifacts:
            previous = connection.execute(
                """SELECT 1 FROM links l JOIN entries e ON e.id=l.entry_id
                   LEFT JOIN deliveries d ON d.entry_id=e.id AND d.kind='checkpoint'
                   WHERE l.kind='artifact' AND l.location=? AND (e.kind='check' OR d.event_id IS NOT NULL) LIMIT 1""",
                (item["path"],),
            ).fetchone()
            if previous:
                raise ValueError(f"Artifact path already belongs to another check: {item['path']}")
        entry_id = insert_entry(connection, "check", summary, assignment["task"], args.status, run["actor"],
                                args.source, revision, links=[("artifact", item["path"]) for item in artifacts])
        disposition = "accepted" if disposition == "current" else disposition
        connection.execute(
            """UPDATE runs SET finish_entry=?,end_snapshot=?,status=?,disposition=?,artifacts=? WHERE id=?""",
            (entry_id, end_snapshot, args.status, disposition, encode(artifacts), run["id"]),
        )
        result = dict(run=args.run, entry_id=entry_id, status=args.status, disposition=disposition,
                      snapshot=end_snapshot, duplicate=False)
        return save_delivery(connection, args.event_id, "run-finish", payload, result)


def gate(connection, args, checkout, canonical_root):
    reasons = []
    checks = []
    result = dict(task=args.task, generation=args.generation, attempt=args.attempt,
                  passed=False, reasons=reasons, checks=checks, snapshot=None)
    assignment = assignment_for(connection, args.task, args.generation, args.attempt)
    if not assignment:
        reasons.append("Unknown assignment")
        return result
    current = current_assignment(connection, args.task)
    if current["id"] != assignment["id"] or current["task_status"] == "cancelled":
        reasons.append("Assignment is stale or cancelled")
        return result
    try:
        tree = snapshot(checkout)
        result["snapshot"] = tree["digest"]
        check_assignment_inputs(assignment, tree)
    except (ValueError, OSError) as error:
        reasons.append(f"Snapshot unavailable: {error}")
        return result
    completed = connection.execute("SELECT snapshot FROM completions WHERE assignment_id=?", (assignment["id"],)).fetchone()
    if current["task_status"] == "blocked":
        reasons.append("Task is suspended; use checkpoint and explicit resume")
    if current["task_status"] == "done" and (not completed or completed["snapshot"] != tree["digest"]):
        reasons.append("Completed snapshot no longer matches")
    for criterion in json.loads(assignment["required_checks"]):
        run = connection.execute(
            "SELECT * FROM runs WHERE assignment_id=? AND criterion=? ORDER BY id DESC LIMIT 1",
            (assignment["id"], criterion),
        ).fetchone()
        if not run:
            reasons.append(f"{criterion}: missing required run")
            continue
        checks.append(dict(check=criterion, run=run["run"], status=run["status"] or "pending"))
        if run["status"] != "passed" or run["disposition"] != "accepted":
            reasons.append(f"{criterion}: latest run not passed/current ({run['status'] or 'pending'})")
            continue
        if run["snapshot"] != tree["digest"] or run["end_snapshot"] != tree["digest"]:
            reasons.append(f"{criterion}: stale source snapshot")
            continue
        try:
            artifacts = json.loads(run["artifacts"])
            if not artifacts or not validate_artifacts(canonical_root, artifacts):
                reasons.append(f"{criterion}: missing or invalid artifacts")
        except (ValueError, OSError) as error:
            reasons.append(f"{criterion}: invalid artifacts ({error})")
    result["passed"] = not reasons
    return result


def complete(connection, args, checkout, canonical_root, revision=None):
    with transaction(connection):
        result = gate(connection, args, checkout, canonical_root)
        if not result["passed"]:
            return result
        assignment = assignment_for(connection, args.task, args.generation, args.attempt)
        prior = connection.execute("SELECT entry_id FROM completions WHERE assignment_id=?", (assignment["id"],)).fetchone()
        if prior:
            recovery = recovery_row(connection, assignment)
            if bool(recovery and recovery["no_commit"]) != args.no_commit:
                raise ValueError("Completion already recorded with a different commit requirement")
            return dict(result, entry_id=prior["entry_id"], duplicate=True)
        entry_id = insert_entry(connection, "task", args.summary, args.task, "done", "lead", args.source, revision)
        connection.execute("INSERT INTO completions VALUES (?,?,?)", (assignment["id"], result["snapshot"], entry_id))
        if not recovery_row(connection, assignment):
            save_checkpoint(connection, assignment, "active", "Acceptance recorded", "Checks passed", "Prepare commit if needed",
                            [], "", False, None, entry_id)
        if args.no_commit:
            connection.execute("UPDATE recovery SET no_commit=1 WHERE assignment_id=?", (assignment["id"],))
        connection.execute("UPDATE tasks SET status='done',latest_entry=? WHERE id=?", (entry_id, args.task))
        return dict(result, entry_id=entry_id, duplicate=False)



def intent_result(row, duplicate=False):
    return dict(intent=row["intent"], status="associated" if row["commit_hash"] else "pending",
                branch=row["branch"], parent=row["parent"], tree=row["tree"], commit=row["commit_hash"],
                snapshot=row["snapshot"], marker=f"Workflow-Intent: {row['intent']}",
                entry_id=row["association_entry"] or row["entry_id"], duplicate=duplicate)


def intent_inputs(args):
    for name in ("task", "attempt", "intent", "source"):
        require_text(getattr(args, name), name)
    return encode(dict(task=args.task, generation=args.generation, attempt=args.attempt,
                       intent=args.intent, source=args.source))


def prepare_commit(connection, args, checkout, canonical_root, revision=None):
    from workflow_commit import prepare_intent
    payload = intent_inputs(args)
    with transaction(connection):
        prior = replay(connection, args.event_id, "prepare-commit", payload)
        if prior:
            return prior
        assignment = assignment_for(connection, args.task, args.generation, args.attempt)
        if not assignment or current_assignment(connection, args.task)["id"] != assignment["id"]:
            raise ValueError("Commit intent requires current assignment")
        completed = connection.execute("SELECT snapshot FROM completions WHERE assignment_id=?", (assignment["id"],)).fetchone()
        if not completed or current_assignment(connection, args.task)["task_status"] != "done":
            raise ValueError("Complete the current assignment before preparing a commit")
        recovery = recovery_row(connection, assignment)
        if recovery and recovery["no_commit"]:
            raise ValueError("Assignment was completed without a commit requirement")
        existing = connection.execute("SELECT * FROM commit_intents WHERE intent=? OR assignment_id=?",
                                      (args.intent, assignment["id"])).fetchall()
        if existing:
            raise ValueError("Commit intent already exists; use recover-commit or replay original event")
        gate_result = gate(connection, args, checkout, canonical_root)
        if not gate_result["passed"]:
            raise ValueError("Commit intent requires fresh acceptance: " + "; ".join(gate_result["reasons"]))
        git = prepare_intent(checkout)
        if not gate(connection, args, checkout, canonical_root)["passed"]:
            raise ValueError("Source changed while preparing commit")
        entry_id = insert_entry(connection, "event", f"Prepared commit intent {args.intent}", args.task,
                                None, "lead", args.source, revision)
        connection.execute("INSERT INTO commit_intents VALUES (?,?,?,?,?,?,?,NULL,NULL)",
                            (args.intent, assignment["id"], completed["snapshot"], git["branch"], git["parent"], git["tree"], entry_id))
        row = connection.execute("SELECT * FROM commit_intents WHERE intent=?", (args.intent,)).fetchone()
        return save_delivery(connection, args.event_id, "prepare-commit", payload, intent_result(row))


def recover_commit(connection, args, checkout, canonical_root, revision=None):
    from workflow_commit import inspect_intent
    payload = intent_inputs(args)
    with transaction(connection):
        prior = replay(connection, args.event_id, "recover-commit", payload)
        if prior:
            return prior
        assignment = assignment_for(connection, args.task, args.generation, args.attempt)
        intent = connection.execute("SELECT * FROM commit_intents WHERE intent=?", (args.intent,)).fetchone()
        if not assignment or not intent or intent["assignment_id"] != assignment["id"]:
            raise ValueError("Unknown commit intent for this assignment")
        if intent["commit_hash"]:
            return save_delivery(connection, args.event_id, "recover-commit", payload, intent_result(intent, duplicate=True))
        gate_result = gate(connection, args, checkout, canonical_root)
        if not gate_result["passed"] or gate_result["snapshot"] != intent["snapshot"]:
            status, commit, reason = "blocked", None, "Acceptance no longer current: " + "; ".join(gate_result["reasons"])
        else:
            result = inspect_intent(checkout, intent["intent"], intent["branch"], intent["parent"], intent["tree"])
            status, commit, reason = result["status"], result["commit"], result["reason"]
        if status == "match":
            recheck = gate(connection, args, checkout, canonical_root)
            if not recheck["passed"] or recheck["snapshot"] != intent["snapshot"]:
                status, commit, reason = "blocked", None, "Acceptance changed during recovery"
            else:
                status = "associated"
        entry_id = insert_entry(connection, "event", f"Commit recovery {args.intent}: {status}; {reason}", args.task,
                                None, "lead", args.source, commit if status == "associated" else revision,
                                links=[("source", commit)] if status == "associated" else [])
        if status == "associated":
            connection.execute("UPDATE commit_intents SET commit_hash=?,association_entry=? WHERE intent=?",
                               (commit, entry_id, args.intent))
        result = dict(entry_id=entry_id, intent=args.intent, status=status, commit=commit, reason=reason, duplicate=False)
        return save_delivery(connection, args.event_id, "recover-commit", payload, result)


def with_links(connection, records):
    entries = []
    for row in records:
        entry = dict(row)
        entry["links"] = [
            dict(link) for link in connection.execute(
                "SELECT kind,location FROM links WHERE entry_id=? ORDER BY kind,location",
                (row["id"],)
            )
        ]
        delivery = connection.execute("SELECT event_id,kind,result FROM deliveries WHERE entry_id=?", (row["id"],)).fetchone()
        if delivery:
            entry["delivery"] = dict(event_id=delivery["event_id"], kind=delivery["kind"], result=json.loads(delivery["result"]))
        entries.append(entry)
    return entries


def search(connection, query="", kind=None, task=None, limit=20):
    clauses, parameters = [], []
    if query:
        tokens = re.findall(r"\w+", query, flags=re.UNICODE)
        if not tokens:
            raise ValueError("Search requires at least one word")
        clauses.append("e.id IN (SELECT rowid FROM entries_fts WHERE entries_fts MATCH ?)")
        parameters.append(" AND ".join('"' + token + '"' for token in tokens))
    if kind:
        clauses.append("e.kind=?")
        parameters.append(kind)
    if task:
        clauses.append("e.task=?")
        parameters.append(task)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    return with_links(connection, connection.execute(
        f"SELECT e.* FROM entries e {where} ORDER BY e.id DESC LIMIT ?",
        (*parameters, limit)
    ))


def context(connection, canonical_root=None):
    canonical_root = Path(canonical_root or project_root()).resolve()
    tasks = [dict(row) for row in connection.execute(
        """SELECT t.id,t.title,t.status,e.summary,e.created_at
           FROM tasks t JOIN entries e ON t.latest_entry=e.id
           WHERE t.status NOT IN ('done','cancelled') ORDER BY e.id DESC LIMIT 20"""
    )]
    for task in tasks:
        assignment = current_assignment(connection, task["id"])
        task["assignment"] = assignment_result(assignment) if assignment else None
        task["recovery"] = recovery_result(recovery_row(connection, assignment)) if assignment else None
        if assignment and task["recovery"] is None:
            task["recovery_hint"] = "Inspect the assignment and actual effects; record a checkpoint if interrupted before continuing"
        task["pending_runs"] = [dict(row) for row in connection.execute(
            "SELECT run,criterion,actor,begin_entry FROM runs WHERE assignment_id=? AND finish_entry IS NULL ORDER BY id",
            (assignment["id"],))] if assignment else []
        task["superseded_pending_runs"] = [dict(row) for row in connection.execute(
            """SELECT r.run,r.criterion,a.generation,a.attempt,r.begin_entry FROM runs r
               JOIN assignments a ON a.id=r.assignment_id
               WHERE a.task=? AND a.id<>? AND r.finish_entry IS NULL ORDER BY r.id""",
            (task["id"], assignment["id"]))] if assignment else []
    cancelled = [dict(row) for row in connection.execute(
        """SELECT t.id,t.title,a.id AS assignment_id,a.generation,a.attempt,r.reason,r.last_step,
                  r.next_action,r.known_effect,r.artifacts FROM tasks t JOIN assignments a ON a.task=t.id
           JOIN recovery r ON r.assignment_id=a.id WHERE t.status='cancelled' AND r.latest_entry=t.latest_entry
           ORDER BY t.latest_entry DESC LIMIT 5"""
    )]
    for task in cancelled:
        task["artifacts"] = json.loads(task["artifacts"])
        task["pending_runs"] = [dict(row) for row in connection.execute(
            "SELECT run,criterion,begin_entry FROM runs WHERE assignment_id=? AND finish_entry IS NULL ORDER BY id",
            (task.pop("assignment_id"),))]
    pending_intents = [dict(row) for row in connection.execute(
        """SELECT i.*,a.task,a.generation,a.attempt FROM commit_intents i JOIN assignments a ON a.id=i.assignment_id
           WHERE commit_hash IS NULL ORDER BY i.entry_id""")]
    latest_observations = {}
    for delivery in connection.execute("SELECT result FROM deliveries WHERE kind='recover-commit' ORDER BY entry_id DESC"):
        result = json.loads(delivery["result"])
        latest_observations.setdefault(result["intent"], result)
    for intent in pending_intents:
        intent["latest_observation"] = latest_observations.get(intent["intent"])
    return {
        "project_id": read_db_uuid(connection),
        "canonical_root": str(canonical_root),
        "open_task_count": connection.execute(
            "SELECT count(*) FROM tasks WHERE status NOT IN ('done','cancelled')"
        ).fetchone()[0],
        "open_tasks": tasks,
        "recent_cancelled": cancelled,
        "pending_commit_preparation": [dict(row) for row in connection.execute(
            """SELECT a.task,a.generation,a.attempt,c.snapshot,c.entry_id FROM completions c
               JOIN assignments a ON a.id=c.assignment_id JOIN tasks t ON t.id=a.task
               JOIN recovery r ON r.assignment_id=a.id
               LEFT JOIN commit_intents i ON i.assignment_id=a.id
               WHERE t.status='done' AND t.latest_entry=c.entry_id AND r.no_commit=0 AND i.intent IS NULL ORDER BY c.entry_id""")],
        "pending_commit_intents": pending_intents,
        "latest_session": search(connection, kind="session", limit=1),
        "recent_decisions": search(connection, kind="decision", limit=5),
        "recent_checks": search(connection, kind="check", limit=5),
        "recent_events": search(connection, kind="event", limit=3),
        "primary_documents": [name for name in (
            "AGENTS.md", "SKILLS.md", "docs/SPEC.md", "GLOSSARY.md", "philosophy.md"
        ) if (canonical_root / name).exists()]
    }


def integrity(connection, supported_versions=(SCHEMA_VERSION,)):
    status = [row[0] for row in connection.execute("PRAGMA integrity_check")]
    foreign_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
    if status != ["ok"] or foreign_errors:
        raise ValueError("Database integrity check failed")
    if connection.execute("PRAGMA user_version").fetchone()[0] not in supported_versions:
        raise ValueError("Backup schema version does not match this tool")


def copy_database(source, destination, project_id=None):
    """Backup API provides a consistent snapshot even with a live WAL."""
    source = database_path(source)
    destination = database_path(destination, missing=True)
    if not source.is_file():
        raise ValueError(f"Database does not exist: {source}")
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
        original.execute("BEGIN")
        if project_id is not None and read_db_uuid(original) != project_id:
            raise ValueError("Database belongs to another project")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb"):
            pass
        try:
            with closing(sqlite3.connect(destination)) as copied:
                original.backup(copied)
                if project_id is not None and read_db_uuid(copied) != project_id:
                    raise ValueError("Backup project identity mismatch")
                copied.execute("PRAGMA journal_mode=DELETE")
                integrity(copied, (1, 2, 3, SCHEMA_VERSION))
        except BaseException:
            destination.unlink(missing_ok=True)
            raise


def export(connection):
    return {
        "project_id": read_db_uuid(connection),
        "schema_version": SCHEMA_VERSION,
        "tasks": [dict(row) for row in connection.execute("SELECT * FROM tasks ORDER BY id")],
        "entries": with_links(connection, connection.execute("SELECT * FROM entries ORDER BY id")),
        "assignments": [dict(row) for row in connection.execute("SELECT * FROM assignments ORDER BY id")],
        "runs": [dict(row) for row in connection.execute("SELECT * FROM runs ORDER BY id")],
        "deliveries": [dict(row) for row in connection.execute("SELECT * FROM deliveries ORDER BY entry_id")],
        "completions": [dict(row) for row in connection.execute("SELECT * FROM completions ORDER BY assignment_id")],
        "recovery": [recovery_result(row) for row in connection.execute("SELECT * FROM recovery ORDER BY assignment_id")],
        "commit_intents": [dict(row) for row in connection.execute("SELECT * FROM commit_intents ORDER BY entry_id")]
    }


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, help="Explicit same-project backup for inspection")
    parser.add_argument("--project-id", help="Expected project UUID for versioned workflow handoffs")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("init", "context", "export", "integrity", "root"):
        commands.add_parser(command)
    adoption = commands.add_parser("adopt")
    adoption.add_argument("--backup", type=Path, required=True)
    recorder = commands.add_parser("record")
    recorder.add_argument("--kind", choices=KINDS, required=True)
    recorder.add_argument("--summary", required=True)
    recorder.add_argument("--task")
    recorder.add_argument("--title")
    recorder.add_argument("--status")
    recorder.add_argument("--actor", default="lead")
    recorder.add_argument("--source", required=True, help="Session/check/assignment provenance")
    recorder.add_argument("--model")
    recorder.add_argument("--effort")
    for field in ("document", "artifact", "reference"):
        recorder.add_argument("--" + field, action="append", default=[])
    assignment = commands.add_parser("assign")
    assignment.add_argument("--task", required=True)
    assignment.add_argument("--title", required=True)
    assignment.add_argument("--spec", required=True)
    assignment.add_argument("--attempt", required=True)
    assignment.add_argument("--expected-generation", type=int, required=True)
    assignment.add_argument("--require-check", action="append", required=True)
    assignment.add_argument("--contract", action="append", default=[])
    assignment.add_argument("--owner")
    assignment.add_argument("--source", required=True)
    assignment.add_argument("--actor", default="lead")
    assignment.add_argument("--authorization")

    def assignment_args(command):
        command.add_argument("--task", required=True)
        command.add_argument("--generation", type=int, required=True)
        command.add_argument("--attempt", required=True)

    checkpoint_parser = commands.add_parser("checkpoint")
    assignment_args(checkpoint_parser)
    for field in ("event-id", "reason", "last-step", "next-action", "source"):
        checkpoint_parser.add_argument("--" + field, required=True)
    checkpoint_parser.add_argument("--state", choices=RECOVERY_STATES, required=True)
    checkpoint_parser.add_argument("--artifact", action="append", default=[])
    checkpoint_parser.add_argument("--known-effect", default="")
    checkpoint_parser.add_argument("--retryable", action="store_true")
    checkpoint_parser.add_argument("--retry-limit", type=int)
    resume_parser = commands.add_parser("resume")
    assignment_args(resume_parser)
    for field in ("new-attempt", "event-id", "source", "condition"):
        resume_parser.add_argument("--" + field, required=True)
    for name in ("prepare-commit", "recover-commit"):
        intent_parser = commands.add_parser(name)
        assignment_args(intent_parser)
        for field in ("intent", "event-id", "source"):
            intent_parser.add_argument("--" + field, required=True)

    reporter = commands.add_parser("report")
    assignment_args(reporter)
    reporter.add_argument("--event-id", required=True)
    reporter.add_argument("--status", choices=("in_progress", "blocked", "cancelled"), required=True)
    reporter.add_argument("--summary", required=True)
    reporter.add_argument("--source", required=True)
    reporter.add_argument("--actor", default="lead")
    begin = commands.add_parser("run-begin")
    assignment_args(begin)
    for field in ("run", "check", "environment", "actor", "source"):
        begin.add_argument("--" + field, required=True)
    begin.add_argument("--command", dest="check_command", required=True)
    finish = commands.add_parser("run-finish")
    for field in ("run", "event-id", "summary", "source"):
        finish.add_argument("--" + field, required=True)
    finish.add_argument("--status", choices=("passed", "failed", "blocked", "skipped"), required=True)
    finish.add_argument("--artifact", action="append", default=[])
    gate_parser = commands.add_parser("gate")
    assignment_args(gate_parser)
    completion = commands.add_parser("complete")
    assignment_args(completion)
    completion.add_argument("--source", default="lead-completion")
    completion.add_argument("--summary", default="Accepted current assignment and evidence")
    completion.add_argument("--no-commit", action="store_true", help="Explicitly close a read-only task without a Git intent")
    finder = commands.add_parser("search")
    finder.add_argument("query", nargs="?", default="")
    finder.add_argument("--kind", choices=KINDS)
    finder.add_argument("--task")
    finder.add_argument("--limit", type=int, default=20)
    backup = commands.add_parser("backup")
    backup.add_argument("destination", type=Path)
    restore = commands.add_parser("restore")
    restore.add_argument("source", type=Path)
    return parser.parse_args()


WORKFLOW_COMMANDS = {"assign", "report", "run-begin", "run-finish", "gate", "complete",
                     "resume", "prepare-commit", "recover-commit"}
WRITE_COMMANDS = WORKFLOW_COMMANDS - {"gate"} | {"record", "checkpoint"}


def bootstrap(args, root, canonical):
    if args.db is not None:
        raise ValueError("Init/adopt requires the canonical project database, without --db")
    metadata = metadata_path(root)
    if os.path.lexists(metadata):
        if args.command != "init":
            raise ValueError("Project already has identity metadata")
        project_id = read_identity(root)
        probe_database(canonical, project_id)
        return project_id
    path = database_path(canonical, missing=True)
    project_id = str(uuid.uuid4())
    if args.command == "adopt":
        if not path.is_file():
            raise ValueError("No existing canonical legacy database to adopt")
        backup = database_path(args.backup)
        if backup == path:
            raise ValueError("A separate verified legacy backup is required")
        # Reject already-bound databases without metadata. A legacy file has no
        # project UUID; the caller explicitly attests this is the own history.
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as probe:
            version = probe.execute("PRAGMA user_version").fetchone()[0]
            if version not in (1, 2, 3):
                raise ValueError("Adopt requires a canonical legacy v1/v2/v3 database")
        with closing(connect(path, project_id, legacy_backup=backup)):
            pass
    else:
        if os.path.lexists(path):
            raise ValueError("Existing database without project identity; explicit adoption or restore required")
        path.parent.mkdir(parents=True, exist_ok=True)
        safe_path(path.parent, directory=True)
        with path.open("xb"):
            pass
        with closing(connect(path, project_id)):
            pass
    # Closing the initialization connection releases FTS locks before checkpoint.
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        if connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] != 0:
            raise ValueError("Cannot checkpoint project identity; inspect before continuing")
    probe_database(path, project_id)
    create_identity(root, project_id)
    return project_id


def main():
    args = parse_args()
    checkout = Path(__file__).resolve().parent.parent
    canonical_root = project_root(checkout)
    canonical = memory_path(checkout)
    path = Path(args.db or canonical).absolute()
    revision = git_output(checkout, "rev-parse", "HEAD")
    if args.command in ("init", "adopt"):
        project_id = bootstrap(args, canonical_root, canonical)
        result = {"database": str(canonical), "schema_version": SCHEMA_VERSION, "project_id": project_id}
    else:
        project_id = read_identity(canonical_root)
        if args.command in (WORKFLOW_COMMANDS | {"checkpoint"}) and args.project_id != project_id:
            raise ValueError("Expected --project-id does not match current project")
        if args.project_id is not None and args.project_id != project_id:
            raise ValueError("Expected project ID does not match current project")
        if args.command in (WRITE_COMMANDS | {"gate"}) and path != canonical:
            raise ValueError("Writes require the canonical project database")
        if args.command == "restore":
            source = probe_database(args.source, project_id)
            destination = database_path(path, missing=True)
            if not destination.is_relative_to(canonical.parent) or destination == canonical.parent:
                raise ValueError("Restore destination must be inside this project's .project-memory directory")
            copy_database(source, destination, project_id)
            result = {"restored": str(destination), "integrity": "ok", "project_id": project_id}
        else:
            path = probe_database(path, project_id)
            if args.command in WORKFLOW_COMMANDS:
                require_skills(checkout)
            if args.command == "root":
                result = {"canonical_root": str(canonical_root), "database": str(path), "project_id": project_id}
            elif args.command == "backup":
                destination = database_path(args.destination, missing=True)
                if not destination.is_relative_to(canonical.parent) or destination == canonical.parent:
                    raise ValueError("Backup destination must be inside this project's .project-memory directory")
                copy_database(path, destination, project_id)
                result = {"backup": str(Path(args.destination).absolute()), "integrity": "ok", "project_id": project_id}
            else:
                # Same-id backup inspection uses read-only connections and never runs migration.
                connection = (connect(path, project_id) if args.command in WRITE_COMMANDS else
                              sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, isolation_level=None))
                with closing(connection):
                    connection.row_factory = sqlite3.Row
                    if read_db_uuid(connection) != project_id:
                        raise ValueError("Database belongs to another project")
                    if args.command in ("search", "context", "export", "integrity", "gate"):
                        connection.execute("BEGIN")
                    if args.command == "record":
                        result = {"entry_id": record(connection, args, revision, canonical_root)}
                    elif args.command == "assign":
                        result = assign(connection, args, checkout, revision)
                    elif args.command == "checkpoint":
                        result = checkpoint(connection, args, checkout, canonical_root, revision)
                    elif args.command == "resume":
                        result = resume(connection, args, checkout, canonical_root, revision)
                    elif args.command == "prepare-commit":
                        result = prepare_commit(connection, args, checkout, canonical_root, revision)
                    elif args.command == "recover-commit":
                        result = recover_commit(connection, args, checkout, canonical_root, revision)
                    elif args.command == "report":
                        result = report(connection, args, checkout, revision)
                    elif args.command == "run-begin":
                        result = run_begin(connection, args, checkout, revision)
                    elif args.command == "run-finish":
                        result = run_finish(connection, args, checkout, canonical_root, revision)
                    elif args.command == "gate":
                        result = gate(connection, args, checkout, canonical_root)
                    elif args.command == "complete":
                        result = complete(connection, args, checkout, canonical_root, revision)
                    elif args.command == "search":
                        if not 1 <= args.limit <= 100:
                            raise ValueError("Limit must be between 1 and 100")
                        result = search(connection, args.query, args.kind, args.task, args.limit)
                    elif args.command == "context":
                        result = context(connection)
                    elif args.command == "integrity":
                        integrity(connection)
                        result = {"integrity": "ok"}
                    else:
                        result = export(connection)
    result.setdefault("project_id", project_id) if isinstance(result, dict) else None
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if (args.command in ("gate", "complete") and not result["passed"]) or (args.command == "recover-commit" and result["status"] == "blocked"):
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, sqlite3.Error) as error:
        print(f"memory: {error}", file=sys.stderr)
        sys.exit(1)
