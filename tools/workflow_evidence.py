"""Content identities for the files and evidence used by workflow checks.

Scope: Git index paths and non-ignored untracked paths in a single checkout,
including relevant normative files. Reserved runtime, private, and output paths
are excluded even if tracked. The report exclusions keep acceptance recording
from changing the identity of the code it just verified. HEAD, timestamps and
absolute checkout location are not part of the identity. Existing relevant
symlinks, non-regular files and submodule directories are unsupported and
rejected, not followed. This is a reproducible content snapshot, not an atomic
filesystem freeze: keep the checkout quiet while creating and checking it.
"""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import subprocess
import unicodedata

from project_identity import safe_path

SNAPSHOT_VERSION = 1
RUNTIME_DIRECTORIES = {
    ".git", ".project-memory", "node_modules", ".nuxt", ".output",
    "dist", "coverage", "test-results", "playwright-report", "__pycache__",
    ".cache", "artifacts", "evidence",
}
ROOT_RUNTIME_DIRECTORIES = {".codex-state", ".data", "backups", "reports"}
PRIVATE_NAMES = {"credentials", "secrets", "tokens", "private-key", ".ssh", ".aws", ".gnupg"}
PRIVATE_FILES = {".npmrc", ".pypirc", ".netrc", ".ds_store", ".envrc"}
RUNTIME_SUFFIXES = (".sqlite", ".sqlite3", ".sqlite-wal", ".sqlite-shm",
                    ".sqlite3-wal", ".sqlite3-shm", ".log")


def _relative_path(value):
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("Expected a nonempty project-relative file path")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or path.as_posix() != value:
        raise ValueError(f"Not a normalized project-relative path: {value}")
    if not path.parts:
        raise ValueError("Expected a file path")
    if unicodedata.normalize("NFC", value) != value:
        raise ValueError("File path must use exact normalized Unicode spelling")
    return path


def _private_path(path):
    for part in path.parts:
        name = unicodedata.normalize("NFC", part).casefold()
        if ((name.startswith(".env") and part != ".env.example")
                or name in PRIVATE_FILES or name in PRIVATE_NAMES
                or PurePosixPath(name).stem in PRIVATE_NAMES
                or name.endswith(RUNTIME_SUFFIXES[:-1])):
            return True
    return False


def _excluded(path):
    return (
        any(part.casefold() in RUNTIME_DIRECTORIES for part in path.parts)
        or path.parts[0].casefold() in ROOT_RUNTIME_DIRECTORIES
        or path.parts[:4] == ("apps", "backend", "src", "generated")
        or _private_path(path)
        or path.name.lower().endswith(".log")
        or (len(path.parts) == 2 and path.parts[0] == "docs"
            and path.name.endswith("ACCEPTANCE.md"))
    )


def _git(checkout, *args):
    try:
        return subprocess.check_output(
            ["git", "-C", str(checkout), *args], stderr=subprocess.PIPE,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        raise ValueError(f"Could not inspect Git checkout: {checkout}") from error


def _tracked_paths(checkout):
    output = _git(checkout, "rev-parse", "--show-toplevel")
    top = Path(os.fsdecode(output.rstrip(b"\n"))).resolve()
    if top != checkout:
        raise ValueError("Snapshot requires the exact Git checkout root")
    output = _git(checkout, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return sorted({os.fsdecode(path) for path in output.split(b"\0") if path})


def _stat_identity(file_stat):
    return (file_stat.st_dev, file_stat.st_ino, file_stat.st_mode,
            file_stat.st_nlink, file_stat.st_size, file_stat.st_mtime_ns, file_stat.st_ctime_ns)


def _exact_stat(directory_fd, name):
    file_stat = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
    # On case-insensitive filesystems stat/open can resolve another spelling.
    # The spelling of each component is part of the source/evidence identity.
    if name not in os.listdir(directory_fd):
        raise ValueError(f"File path spelling does not match directory entry: {name}")
    return file_stat


def _read_regular(root, path, missing_ok=False, output=None):
    """Hash a file with no-follow opens for every path component."""
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory_fd = os.open(root, directory_flags)
    try:
        try:
            for part in path.parts[:-1]:
                _exact_stat(directory_fd, part)
                next_fd = os.open(part, directory_flags, dir_fd=directory_fd)
                os.close(directory_fd)
                directory_fd = next_fd
            before = _exact_stat(directory_fd, path.name)
        except FileNotFoundError:
            if missing_ok:
                return None
            raise ValueError(f"Evidence file is missing: {path}") from None
        if not stat.S_ISREG(before.st_mode):
            raise ValueError(f"Expected a regular file without symlinks: {path}")
        if before.st_nlink != 1:
            raise ValueError(f"Hard-linked file is not supported: {path}")
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path.name, flags, dir_fd=directory_fd), "rb") as file:
            if _stat_identity(os.fstat(file.fileno())) != _stat_identity(before):
                raise ValueError(f"File changed during snapshot: {path}")
            digest = hashlib.sha256()
            size = 0
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                size += len(chunk)
                digest.update(chunk)
                if output is not None:
                    output.write(chunk)
            after = os.fstat(file.fileno())
            current = _exact_stat(directory_fd, path.name)
        if (_stat_identity(after) != _stat_identity(before)
                or _stat_identity(current) != _stat_identity(before)
                or size != before.st_size):
            raise ValueError(f"File changed during snapshot: {path}")
        return {"path": path.as_posix(), "sha256": digest.hexdigest(),
                "size": size, "mode": stat.S_IMODE(before.st_mode)}
    except OSError as error:
        raise ValueError(f"Cannot safely read regular file: {path}") from error
    finally:
        os.close(directory_fd)


def validate_local_file(root, path, *, source=False):
    """Validate a local reference without following aliases or private paths."""
    relative = _relative_path(path)
    if (_private_path(relative) or any(part.casefold() == ".git" for part in relative.parts)
            or any(part.casefold() == ".project-memory" for part in relative.parts)
            or (source and _excluded(relative))):
        raise ValueError(f"Private or reserved file is not permitted: {relative}")
    return _read_regular(safe_path(root, directory=True), relative)


def copy_regular_file(root, path, destination):
    """Copy a validated regular source to an exclusively created destination."""
    relative = _relative_path(path)
    before = validate_local_file(root, path, source=True)
    target = safe_path(destination, missing=True)
    with target.open("xb") as output:
        after = _read_regular(safe_path(root, directory=True), relative, output=output)
    if before != after:
        raise ValueError(f"Source changed during copy: {path}")
    Path(destination).chmod(after["mode"] & 0o777)
    return after


def snapshot(checkout):
    """Return an ordered manifest and SHA-256 identity of a checkout's inputs."""
    checkout = safe_path(checkout, directory=True)
    files = []
    paths = _tracked_paths(checkout)
    for name in paths:
        path = _relative_path(name)
        if _excluded(path):
            continue
        entry = _read_regular(checkout, path, missing_ok=True)
        if entry is not None:
            files.append(entry)
    # A concurrently added/staged file must not silently escape the snapshot.
    if paths != _tracked_paths(checkout):
        raise ValueError("Git path list changed during snapshot; retry on a quiet checkout")
    payload = {"version": SNAPSHOT_VERSION, "files": files}
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    return {"digest": hashlib.sha256(encoded).hexdigest(), **payload}


def artifact_manifest(canonical_root, paths):
    """Read only named ordinary files below canonical artifacts/ or evidence/."""
    root = safe_path(canonical_root, directory=True)
    if not isinstance(paths, (list, tuple)) or not all(isinstance(path, str) for path in paths):
        raise ValueError("Expected a list of evidence paths")
    files = []
    for name in sorted(set(paths)):
        path = _relative_path(name)
        if (len(path.parts) < 2 or path.parts[0] not in {"artifacts", "evidence"}
                or _private_path(path) or any(
                    part.casefold() in RUNTIME_DIRECTORIES | ROOT_RUNTIME_DIRECTORIES | {".env.example"}
                    for part in path.parts[1:])):
            raise ValueError(f"Expected non-private evidence under artifacts/ or evidence/: {path}")
        entry = _read_regular(root, path)
        files.append({key: entry[key] for key in ("path", "sha256", "size")})
    return files


def validate_artifacts(canonical_root, manifest):
    """Raise ValueError for malformed, missing, or changed evidence; else True."""
    if not isinstance(manifest, list):
        raise ValueError("Expected an evidence manifest list")
    paths = []
    for entry in manifest:
        if (not isinstance(entry, dict) or set(entry) != {"path", "sha256", "size"}
                or not isinstance(entry["path"], str) or not isinstance(entry["sha256"], str)
                or len(entry["sha256"]) != 64 or any(c not in "0123456789abcdef" for c in entry["sha256"])
                or type(entry["size"]) is not int or entry["size"] < 0):
            raise ValueError("Invalid evidence manifest entry")
        paths.append(entry["path"])
    if len(paths) != len(set(paths)):
        raise ValueError("Duplicate evidence manifest path")
    current = artifact_manifest(canonical_root, paths)
    if current != sorted(manifest, key=lambda entry: entry["path"]):
        raise ValueError("Evidence content or size has changed")
    return True
