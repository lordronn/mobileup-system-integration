"""Inspect a quiet Git checkout to prepare or reconcile one commit intent.

This module never commits, stages or resets user files. Git's write-tree may
write objects for the staged tree. The caller must keep the checkout quiet and
separately validate the P1 source snapshot and evidence before association.
"""

import os
from pathlib import Path
import subprocess


def _git(checkout, *args, input=None, allowed=(0,)):
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "-C", str(checkout), *args],
            input=input, capture_output=True, check=False,
        )
    except OSError as error:
        raise ValueError("Git is not available") from error
    if result.returncode not in allowed:
        raise ValueError(f"Git inspection failed: {args[0]}")
    return result


def _checkout_root(checkout):
    root = Path(checkout).resolve()
    top = _git(root, "rev-parse", "--show-toplevel").stdout.rstrip(b"\n")
    if Path(os.fsdecode(top)).resolve() != root:
        raise ValueError("Commit intent requires the exact Git checkout root")
    return root


def _identity(checkout):
    result = _git(checkout, "symbolic-ref", "-q", "HEAD", allowed=(0, 1))
    if result.returncode != 0:
        raise ValueError("Commit intent requires a checked-out branch")
    branch = os.fsdecode(result.stdout.rstrip(b"\n"))
    if not branch.startswith("refs/heads/"):
        raise ValueError("Commit intent requires a local branch")
    result = _git(checkout, "rev-parse", "--verify", "--quiet", "HEAD^{commit}", allowed=(0, 1))
    if result.returncode == 0:
        return branch, result.stdout.decode("ascii").strip()
    # A failed lookup is an unborn branch only if its reference is absent.
    exists = _git(checkout, "show-ref", "--verify", "--quiet", branch, allowed=(0, 1))
    if exists.returncode == 0:
        raise ValueError("Cannot resolve HEAD as a commit")
    return branch, None


def _check_index(checkout):
    paths = _git(checkout, "ls-files", "-v", "-z").stdout.split(b"\0")
    if any(path[:1] == b"S" or path[:1].islower() for path in paths if path):
        raise ValueError("Commit intent cannot verify skip-worktree or assume-unchanged index paths")


def _check_operation(checkout):
    # Such operations may introduce extra parents or an unexpected commit.
    for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer"):
        path = Path(os.fsdecode(_git(checkout, "rev-parse", "--git-path", name).stdout.rstrip(b"\n")))
        if (checkout / path).exists():
            raise ValueError("Finish or resolve the active Git operation before commit reconciliation")


def _staged_tree(checkout):
    _check_operation(checkout)
    _check_index(checkout)
    diff = _git(checkout, "diff", "--quiet", "--no-ext-diff", "--ignore-submodules=none", allowed=(0, 1))
    if diff.returncode != 0:
        raise ValueError("Stage all intended changes before preparing a commit")
    if _git(checkout, "ls-files", "--others", "--exclude-standard", "-z").stdout:
        raise ValueError("Stage or explicitly resolve non-ignored untracked files before preparing a commit")
    staged = _git(checkout, "diff", "--cached", "--quiet", "--no-ext-diff", "--ignore-submodules=none", allowed=(0, 1))
    if staged.returncode == 0:
        raise ValueError("There are no staged changes to commit")
    return _git(checkout, "write-tree").stdout.decode("ascii").strip()


def prepare_intent(checkout):
    """Capture the exact staged tree and parent without creating a commit."""
    checkout = _checkout_root(checkout)
    branch, parent = _identity(checkout)
    tree = _staged_tree(checkout)
    if _identity(checkout) != (branch, parent):
        raise ValueError("HEAD changed while preparing the commit intent")
    return {"branch": branch, "parent": parent, "tree": tree}


def _blocked(reason):
    return {"status": "blocked", "commit": None, "reason": reason}


def inspect_intent(checkout, intent_id, branch, parent, tree):
    """Identify only the exact HEAD commit, or the unchanged pending intent.

    The caller performs P1 and current-assignment checks. No commit is made
    or searched for on other branches; ambiguous history remains blocked.
    """
    try:
        if not isinstance(intent_id, str) or not intent_id or intent_id != intent_id.strip() or not all(c.isprintable() for c in intent_id):
            return _blocked("Commit intent ID must be a nonempty printable single line")
        checkout = _checkout_root(checkout)
        active_branch, head = _identity(checkout)
        if active_branch != branch:
            return _blocked("Current branch differs from the prepared branch")
        if head == parent:
            if _staged_tree(checkout) != tree:
                return _blocked("The staged tree differs from the prepared intent")
            if _identity(checkout) != (active_branch, head):
                return _blocked("HEAD changed while inspecting the pending intent")
            return {"status": "pending", "commit": None, "reason": "The prepared changes are staged; commit has not been observed"}
        if head is None:
            return _blocked("The previously observed parent no longer exists at HEAD")
        _check_operation(checkout)
        _check_index(checkout)
        if _git(checkout, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=none").stdout:
            return _blocked("The committed checkout must be clean before reconciliation")
        parents, actual_tree = _git(checkout, "show", "-s", "--format=%P%n%T", head).stdout.decode("ascii").splitlines()
        expected_parents = [parent] if parent is not None else []
        if parents.split() != expected_parents or actual_tree != tree:
            return _blocked("HEAD does not have the exact prepared parent and tree")
        message = _git(checkout, "show", "-s", "--format=%B", head).stdout
        marker = f"Workflow-Intent: {intent_id}".encode("utf-8")
        trailers = _git(checkout, "interpret-trailers", "--parse", input=message).stdout
        # Require one exact marker in both the raw message and parsed trailer block;
        # a body mention, another intent marker, or duplicate marker is ambiguous.
        prefix = b"workflow-intent:"
        raw_markers = [line for line in message.splitlines() if line.lstrip().lower().startswith(prefix)]
        parsed_markers = [line for line in trailers.splitlines() if line.lower().startswith(prefix)]
        if raw_markers != [marker] or parsed_markers != [marker]:
            return _blocked("HEAD lacks one unique exact Workflow-Intent trailer")
        if _identity(checkout) != (active_branch, head):
            return _blocked("HEAD changed while reconciling commit intent")
        return {"status": "match", "commit": head, "reason": "HEAD matches the prepared tree, parent, branch and intent trailer"}
    except (ValueError, OSError) as error:
        return _blocked(str(error))
