"""Read-only integrity check of the entire project-owned skill directory.

The reviewed baseline is versioned in Git. No trust, refresh or install action
is provided. This checks local project files, not upstream links, global skills
or the native loader. A trusted checkout and a quiet filesystem are required.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import unicodedata

from project_identity import safe_path

BASELINE = Path("docs/SKILL-BASELINE.json")
SCOPE = PurePosixPath(".agents/skills")
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_REVISION = re.compile(r"[0-9a-f]{40,64}\Z")


def _alias(name):
    return unicodedata.normalize("NFC", name).casefold()


def _relative(value):
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError("Expected a nonempty relative manifest path")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or path.as_posix() != value:
        raise ValueError(f"Noncanonical manifest path: {value}")
    return path


def _exact_stat(fd, name):
    if name not in os.listdir(fd):
        raise ValueError(f"Missing or non-exact directory entry: {name}")
    return os.stat(name, dir_fd=fd, follow_symlinks=False)


def _identity(value):
    return (value.st_dev, value.st_ino, value.st_mode, value.st_nlink,
            value.st_size, value.st_mtime_ns, value.st_ctime_ns)


def _open_directory(fd, name):
    before = _exact_stat(fd, name)
    if not stat.S_ISDIR(before.st_mode):
        raise ValueError(f"Expected directory without symlinks: {name}")
    opened = os.open(name, _DIR_FLAGS, dir_fd=fd)
    if _identity(os.fstat(opened)) != _identity(before):
        os.close(opened)
        raise ValueError(f"Directory changed during check: {name}")
    return opened


def _read_file(fd, name, *, keep_bytes=False):
    before = _exact_stat(fd, name)
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise ValueError(f"Expected singly-linked regular file without symlinks: {name}")
    digest = hashlib.sha256()
    chunks = []
    size = 0
    with os.fdopen(os.open(name, _FILE_FLAGS, dir_fd=fd), "rb") as handle:
        if _identity(os.fstat(handle.fileno())) != _identity(before):
            raise ValueError(f"File changed during check: {name}")
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            size += len(chunk)
            digest.update(chunk)
            if keep_bytes:
                chunks.append(chunk)
        if _identity(os.fstat(handle.fileno())) != _identity(before):
            raise ValueError(f"File changed during check: {name}")
    if _identity(_exact_stat(fd, name)) != _identity(before) or size != before.st_size:
        raise ValueError(f"File changed during check: {name}")
    return ({"sha256": digest.hexdigest(), "size": size, "mode": stat.S_IMODE(before.st_mode)},
            b"".join(chunks) if keep_bytes else None)


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Duplicate manifest key: {key}")
        obj[key] = value
    return obj


def _load_baseline(root_fd):
    docs_fd = _open_directory(root_fd, "docs")
    try:
        _, data = _read_file(docs_fd, BASELINE.name, keep_bytes=True)
    finally:
        os.close(docs_fd)
    manifest = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
    if (not isinstance(manifest, dict)
            or set(manifest) != {"version", "scope", "provenance", "skills", "files"}
            or type(manifest["version"]) is not int or manifest["version"] != 1
            or manifest["scope"] != SCOPE.as_posix()):
        raise ValueError("Invalid skill baseline version or scope")
    provenance = manifest["provenance"]
    if (not isinstance(provenance, dict)
            or not isinstance(provenance.get("source_revision"), str)
            or not _REVISION.fullmatch(provenance["source_revision"])
            or not isinstance(provenance.get("approval_manifest_sha256"), str)
            or not _DIGEST.fullmatch(provenance["approval_manifest_sha256"])
            or not isinstance(provenance.get("note"), str) or not provenance["note"]):
        raise ValueError("Missing reviewed baseline provenance")
    skills, files = manifest["skills"], manifest["files"]
    if (not isinstance(skills, list) or not all(isinstance(name, str) for name in skills)
            or skills != sorted(set(skills)) or not isinstance(files, list)):
        raise ValueError("Invalid or unsorted baseline inventory")
    expected = {}
    dirs = {SCOPE.as_posix()}
    for entry in files:
        if (not isinstance(entry, dict) or set(entry) != {"path", "sha256", "size", "mode"}
                or not isinstance(entry["sha256"], str) or not _DIGEST.fullmatch(entry["sha256"])
                or type(entry["size"]) is not int or entry["size"] < 0
                or type(entry["mode"]) is not int or entry["mode"] not in (0o644, 0o755)):
            raise ValueError("Invalid skill baseline file entry")
        path = _relative(entry["path"])
        if not path.is_relative_to(SCOPE) or len(path.parts) <= len(SCOPE.parts):
            raise ValueError(f"Manifest path outside skill scope: {path}")
        if path.as_posix() in expected:
            raise ValueError(f"Duplicate skill path: {path}")
        expected[path.as_posix()] = {key: entry[key] for key in ("sha256", "size", "mode")}
        for parent in path.parents:
            if parent.is_relative_to(SCOPE):
                dirs.add(parent.as_posix())
    if list(expected) != sorted(expected) or dirs.intersection(expected):
        raise ValueError("Unsorted or conflicting skill baseline paths")
    aliases = {}
    for name in sorted(set(expected) | dirs):
        key = _alias(name)
        if key in aliases and aliases[key] != name:
            raise ValueError(f"Case/Unicode alias in skill baseline: {name}")
        aliases[key] = name
    found_skills = sorted(path.parts[2] for path in map(PurePosixPath, expected)
                          if len(path.parts) == 4 and path.name == "SKILL.md")
    if not skills or skills != found_skills:
        raise ValueError("Skill names do not match baseline SKILL.md files")
    return manifest, expected, dirs


def _walk_tree(fd, parent, expected, expected_dirs, found, found_dirs, differences):
    before = os.fstat(fd)
    names = sorted(os.listdir(fd))
    aliases = {}
    for name in names:
        path = (parent / name).as_posix()
        key = _alias(name)
        if key in aliases and aliases[key] != name:
            differences.append({"path": path, "problem": "alias", "other": aliases[key]})
        aliases[key] = name
        try:
            if path in expected_dirs:
                child_fd = _open_directory(fd, name)
                found_dirs.add(path)
                try:
                    _walk_tree(child_fd, PurePosixPath(path), expected, expected_dirs,
                               found, found_dirs, differences)
                finally:
                    os.close(child_fd)
            elif path in expected:
                actual, _ = _read_file(fd, name)
                found.add(path)
                if actual != expected[path]:
                    differences.append({"path": path, "problem": "modified",
                                        "expected": expected[path], "actual": actual})
            else:
                # Unknown files may contain private material. Never open them.
                differences.append({"path": path, "problem": "unexpected"})
        except (ValueError, OSError) as error:
            differences.append({"path": path, "problem": "unsafe-or-unreadable", "detail": str(error)})
    if names != sorted(os.listdir(fd)) or _identity(before) != _identity(os.fstat(fd)):
        differences.append({"path": parent.as_posix(), "problem": "changed-during-check"})


def verify_skills(checkout):
    """Compare the project-owned skill tree with its reviewed manifest."""
    result = {"passed": False, "baseline": None, "skill_count": 0, "files_checked": 0, "differences": []}
    differences = result["differences"]
    try:
        root = safe_path(checkout, directory=True)
        root_fd = os.open(root, _DIR_FLAGS)
        try:
            manifest, expected, expected_dirs = _load_baseline(root_fd)
            result["baseline"] = manifest["provenance"]
            result["skill_count"] = len(manifest["skills"])
            agents_fd = _open_directory(root_fd, ".agents")
            try:
                skill_fd = _open_directory(agents_fd, "skills")
                try:
                    found, found_dirs = set(), {SCOPE.as_posix()}
                    _walk_tree(skill_fd, SCOPE, expected, expected_dirs, found, found_dirs, differences)
                finally:
                    os.close(skill_fd)
            finally:
                os.close(agents_fd)
            result["files_checked"] = len(found)
            for path in sorted(set(expected) - found):
                differences.append({"path": path, "problem": "missing-or-unreadable"})
            for path in sorted(expected_dirs - found_dirs):
                differences.append({"path": path, "problem": "missing-or-unreadable-directory"})
            final_manifest, _, _ = _load_baseline(root_fd)
            if final_manifest != manifest:
                differences.append({"path": BASELINE.as_posix(), "problem": "changed-during-check"})
        finally:
            os.close(root_fd)
    except (ValueError, OSError) as error:
        differences.append({"path": BASELINE.as_posix() if result["baseline"] is None else SCOPE.as_posix(),
                            "problem": "invalid-or-unreadable", "detail": str(error)})
    result["passed"] = not differences
    return result


def require_skills(checkout):
    result = verify_skills(checkout)
    if not result["passed"]:
        raise ValueError("Project skill integrity blocked: " + json.dumps(result["differences"], ensure_ascii=True))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check",))
    parser.add_argument("--checkout", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    result = verify_skills(args.checkout)
    print(json.dumps(result, indent=2, ensure_ascii=True))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
