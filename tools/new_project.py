#!/usr/bin/env python3
"""Create an independent local project from the reviewed Skeleton template."""

import argparse
from contextlib import closing, ExitStack
import fnmatch
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import subprocess
import sys
import uuid

from memory import git_output, memory_path, project_root
from workflow_evidence import validate_local_file, copy_regular_file, _private_path
from skill_integrity import require_skills
from project_identity import safe_path, read_identity, probe_database

ROOT = Path(__file__).resolve().parent.parent
PORT_KEYS = ("FRONTEND_PORT", "API_PORT", "POSTGRES_PORT")
DEFAULT_PORTS = {3000, 3001, 5433}
MANIFEST = (
    "AGENTS.md", "SKILLS.md", "README.md", "GLOSSARY.md", "philosophy.md",
    "package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml", "compose.yaml",
    ".env.example", ".gitignore", ".node-version", ".nvmrc", ".prettierignore",
    "tsconfig.json", "eslint.config.*", "prettier.config.*", "playwright.config.*",
    "docs/SPEC.md", "docs/DESIGN-SKILLS.md", "docs/MEMORY.md", "docs/SKILL-PROVENANCE.md",
    "docs/AGENTS.md", "docs/TEAM.md", "docs/WORKFLOW.md", "docs/FEATURES.md", "docs/MODELS.md", "docs/ADR/*.md",
    "docs/SKILL-BASELINE.json",
    "apps/**", "scripts/**", "tests/**", "tools/**",
    ".codex/config.toml", ".codex/agents/*.toml", ".agents/skills/**",
)
EXCLUDED_PARTS = {
    ".git", ".project-memory", ".codex-state", "node_modules", ".nuxt", ".output",
    "dist", "coverage", "test-results", "playwright-report", ".cache", "__pycache__",
    "artifacts", "evidence", "reports", "generated", ".data", "data", "backups", "tmp",
}
SOURCE_SUFFIXES = {
    ".json", ".yaml", ".yml", ".toml", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".vue", ".css", ".scss", ".html", ".md", ".txt", ".py", ".sh", ".sql", ".prisma",
    ".svg", ".png", ".jpg", ".jpeg", ".webp", ".woff2", ".woff",
}
SAFE_SPECIAL_NAMES = {".gitignore", ".env.example", ".node-version", ".nvmrc",
                      ".prettierignore", "LICENSE", "NOTICE", "Dockerfile", "robots.txt"}


def slug(name):
    value = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return value[:30] or "project"


def _reusable(relative):
    name = relative.as_posix()
    if not any(name.startswith(pattern[:-2]) if pattern.endswith("/**") else
               len(relative.parts) == len(Path(pattern).parts) and fnmatch.fnmatchcase(name, pattern)
               for pattern in MANIFEST):
        return False
    if _private_path(relative) or any(
            part.casefold() in EXCLUDED_PARTS
            or (part.startswith(".") and part not in SAFE_SPECIAL_NAMES and part not in (".agents", ".codex"))
            for part in relative.parts):
        return False
    return (relative.parts[:2] == (".agents", "skills") or relative.suffix in SOURCE_SUFFIXES
            or relative.name in SAFE_SPECIAL_NAMES or relative.name.startswith(("LICENSE-", "NOTICE-")))


def _git(root, *args):
    try:
        return subprocess.check_output(["git", "--no-replace-objects", "-C", str(root), *args], stderr=subprocess.PIPE)
    except (OSError, subprocess.CalledProcessError) as error:
        raise ValueError("Could not inspect reusable source Git index") from error


def reusable_manifest(root):
    """Only reusable staged or committed regular files whose bytes match the index."""
    if Path(os.fsdecode(_git(root, "rev-parse", "--show-toplevel").rstrip(b"\n"))).resolve() != root:
        raise ValueError("Source must be an exact Git checkout root")
    results = {}
    for record in _git(root, "ls-files", "--stage", "-z").split(b"\0"):
        if not record:
            continue
        index, name = record.split(b"\t", 1)
        mode, oid, stage = index.decode("ascii").split()
        path = Path(os.fsdecode(name))
        if not _reusable(path):
            continue
        if stage != "0" or mode not in {"100644", "100755"}:
            raise ValueError(f"Unsupported or unresolved reusable index entry: {path}")
        actual = validate_local_file(root, path.as_posix(), source=True)
        staged = hashlib.sha256(_git(root, "cat-file", "blob", oid)).hexdigest()
        if actual["sha256"] != staged or bool(actual["mode"] & 0o100) != (mode == "100755"):
            raise ValueError(f"Reusable source differs from Git index: {path}")
        results[path] = actual
    for name in _git(root, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
        if name and _reusable(Path(os.fsdecode(name))):
            raise ValueError(f"Reusable source is not staged: {os.fsdecode(name)}")
    return dict(sorted(results.items()))


def paths_from_manifest(root):
    return list(reusable_manifest(safe_path(root, directory=True)))


def existing_ports(env_path):
    ports = set()
    env_path = safe_path(env_path, missing=True)
    if env_path.exists():
        fd = os.open(env_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "r") as environment:
            info = os.fstat(environment.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Environment must be a regular non-linked file")
            for line in environment:
                key, separator, value = line.partition("=")
                if separator and key.strip() in PORT_KEYS:
                    try:
                        ports.add(int(value.strip().strip("'\042")))
                    except ValueError:
                        pass
    return ports


def allocate_ports(excluded):
    ports = []
    with ExitStack() as reservations:
        for _ in PORT_KEYS:
            for _attempt in range(300):
                port = 12000 + secrets.randbelow(36000)
                if port in excluded or port in ports:
                    continue
                sock = reservations.enter_context(closing(socket.socket()))
                try:
                    sock.bind(("127.0.0.1", port))
                except PermissionError as error:
                    raise ValueError("Loopback binding is blocked by the execution environment") from error
                except OSError:
                    sock.close()
                    continue
                ports.append(port)
                break
            else:
                raise ValueError("Could not allocate three available loopback ports")
    return ports


def configure(root, name, template_root):
    """Serialize allocations per template and never replace a user .env."""
    owner = project_root(template_root)
    probe_database(memory_path(owner), read_identity(owner))
    target_owner = project_root(root)
    probe_database(memory_path(target_owner), read_identity(target_owner))
    env_path = safe_path(root / ".env", missing=True)
    if env_path.exists():
        return False
    registry = owner / ".project-memory" / "port-allocations.json"
    safe_path(registry.parent, missing=True, directory=True)
    registry.parent.mkdir(parents=True, exist_ok=True)
    lock = registry.with_suffix(".lock")
    safe_path(lock, missing=True)
    lock_fd = os.open(lock, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(lock_fd, "a") as lock_file:
        metadata = os.fstat(lock_file.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise ValueError("Invalid port allocation lock")
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        safe_path(registry, missing=True)
        if registry.exists():
            fd = os.open(registry, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "r") as registry_file:
                metadata = os.fstat(registry_file.fileno())
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                    raise ValueError("Invalid port allocation registry")
                allocations = json.load(registry_file)
        else:
            allocations = {}
        # Drop allocations for deleted instances; retain those still configured.
        if not isinstance(allocations, dict):
            raise ValueError("Invalid port allocation registry")
        allocations = {folder: values for folder, values in allocations.items()
                       if Path(folder).is_dir() and not Path(folder).is_symlink()}
        excluded = DEFAULT_PORTS | existing_ports(template_root / ".env")
        for values in allocations.values():
            if not isinstance(values, list) or not all(type(value) is int for value in values):
                raise ValueError("Invalid port allocation registry")
            excluded.update(values)
        ports = allocate_ports(excluded)
        values = dict(zip(PORT_KEYS, ports))
        values["COMPOSE_PROJECT_NAME"] = f"{slug(name)}-{uuid.uuid4().hex[:12]}"
        values["POSTGRES_PASSWORD"] = secrets.token_hex(24)
        content = "\n".join(f"{key}={value}" for key, value in values.items()) + "\n"
        fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as env_file:
            env_file.write(content)
        allocations[str(root.resolve())] = ports
        temporary = registry.with_name(f".port-allocations-{uuid.uuid4().hex}.tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as registry_file:
            registry_file.write(json.dumps(allocations, indent=2) + "\n")
        temporary.replace(registry)
        return True


def create_acceptance_report(destination):
    specification = destination / "docs" / "SPEC.md"
    criteria = re.findall(r"^\|\s*(V1-\d+|D-\d+)\s*\|", specification.read_text(), re.MULTILINE)
    lines = [
        "# Приёмка независимого экземпляра",
        "",
        "Новый экземпляр создан из Skeleton. Проверки этого экземпляра ещё не выполнялись.",
        "Критерии описаны в [SPEC.md](SPEC.md); собственные наблюдения и доказательства добавляет ведущий.",
        "",
        "| ID | Состояние | Доказательство / оставшаяся проверка |",
        "| --- | --- | --- |",
    ]
    lines.extend(f"| {criterion} | Ожидает | Проверить в этом экземпляре. |" for criterion in criteria)
    with (destination / "docs" / "ACCEPTANCE.md").open("x") as report:
        report.write("\n".join(lines) + "\n")


def create(name, destination, source=ROOT):
    if not name.strip() or len(name) > 100 or "\n" in name:
        raise ValueError("Provide a nonempty project name of up to 100 characters")
    source = safe_path(source, directory=True)
    destination = safe_path(destination, missing=True, directory=True)
    if destination == source or source in destination.parents or destination in source.parents:
        raise ValueError("Choose a destination separate from the source template")
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise ValueError("Destination must be new or empty; existing files were preserved")
    owner = project_root(source)
    if destination == owner or owner in destination.parents or destination in owner.parents:
        raise ValueError("Destination must be independent of the canonical source project")
    existing_parent = destination.parent
    while not existing_parent.exists():
        existing_parent = existing_parent.parent
    if git_output(existing_parent, "rev-parse", "--show-toplevel") or any(
        os.path.lexists(parent / ".project-memory/project-id.json") for parent in (existing_parent, *existing_parent.parents)
    ):
        raise ValueError("Destination is inside an existing project")
    probe_database(memory_path(owner), read_identity(owner))
    require_skills(source)
    reusable = reusable_manifest(source)
    required = {
        "AGENTS.md", "SKILLS.md", ".gitignore", "tools/memory.py", "tools/workflow_evidence.py", "tools/workflow_commit.py",
        "tools/new_project.py", "tools/project_identity.py", "tools/skill_integrity.py",
        "docs/SPEC.md", "docs/SKILL-BASELINE.json",
    }
    if missing := required - {path.as_posix() for path in reusable}:
        raise ValueError(f"Incomplete source template: {', '.join(sorted(missing))}")
    destination.mkdir(parents=True, exist_ok=True)
    try:
        for relative, expected in reusable.items():
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            safe_path(target, missing=True)
            actual = copy_regular_file(source, relative.as_posix(), target)
            if actual != expected:
                raise ValueError(f"Source changed during copy: {relative}")
        require_skills(destination)
        create_acceptance_report(destination)
        # No parent Git repository or remote history may be used as the new project's history.
        subprocess.run(["git", "init", "--initial-branch=main", "--template=", str(destination)],
                       check=True, stdout=subprocess.DEVNULL)
        subprocess.run([sys.executable, str(destination / "tools/memory.py"), "init"],
                       cwd=destination, check=True, stdout=subprocess.DEVNULL)
        configure(destination, name, source)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise ValueError(f"Creation stopped: {error}. Partial files remain at {destination}; "
                         "inspect before retrying.") from error
    return {"project": name, "path": str(destination), "git": "new, no inherited commits",
            "memory": str(memory_path(destination)), "files_copied": len(reusable),
            "next": "Follow the new project's README.md to install dependencies and launch."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    copy = commands.add_parser("create")
    copy.add_argument("name")
    copy.add_argument("destination", type=Path)
    initial = commands.add_parser("init-config")
    initial.add_argument("--name", default=ROOT.name)
    args = parser.parse_args()
    if args.command == "init-config":
        created = configure(ROOT, args.name, ROOT)
        result = {"environment": str(ROOT / ".env"),
                  "status": "created" if created else "existing, preserved"}
    else:
        result = create(args.name, args.destination)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"new_project: {error}", file=sys.stderr)
        sys.exit(1)
