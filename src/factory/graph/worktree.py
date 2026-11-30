"""Story workspace setup: the app clone, the pack snapshot, and story worktrees (§7.13).

Every function is safe to repeat (§7.1): it checks what already exists, finishes a step a
crash interrupted, and refuses only when what it finds is not what it would have made.
Each step builds its result under a ``.partial`` name and renames it into place, so a
half-made clone or snapshot is never mistaken for a finished one. Paths are built with
:mod:`pathlib`, so ``host`` mode works on Windows and Linux (decision 0008).

Only the orchestrator writes to the app clone. Builder containers see only their story's
worktree (``/workspace``) and the pack snapshot (``/pack``, read-only).
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

from factory.config import FactoryConfig

#: Identity for the commits the orchestrator makes in the app clone.
GIT_USER_NAME = "Software Factory"
GIT_USER_EMAIL = "factory@localhost.invalid"
#: The message of the empty first commit given to an app repository with no commits.
INITIAL_COMMIT_MESSAGE = "Initial empty commit (software factory)"

_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9_.-]+")
_STORY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_SLUG_MAX = 40
_PACK_FOLDER = "build-input"


class WorkspaceError(Exception):
    """A workspace step cannot run, or found something it did not make."""


class HistoryRewrittenError(WorkspaceError):
    """A session rewrote the story branch's history instead of adding to it."""


# --- git -------------------------------------------------------------------------------


def _git(
    *args: str, cwd: Path | None = None, check: bool = True
) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-c", f"user.name={GIT_USER_NAME}", "-c", f"user.email={GIT_USER_EMAIL}"]
    result = subprocess.run(
        [*cmd, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    if check and result.returncode != 0:
        raise WorkspaceError(
            f"git {' '.join(args)} failed (exit {result.returncode}): "
            f"{(result.stderr or result.stdout).strip()}"
        )
    return result


def _has_ref(repo: Path, ref: str) -> bool:
    return _git("rev-parse", "--verify", "--quiet", ref, cwd=repo, check=False).returncode == 0


# --- app clone -------------------------------------------------------------------------


def app_clone_source(app_repo: str) -> str:
    """What ``git clone`` gets for ``app_repo`` (decision 0033).

    ``owner/repo`` means ``https://github.com/owner/repo.git``. A URL (``scheme://`` or
    ``git@host:path``) or an absolute local path is used as it is.
    """
    value = app_repo.strip()
    if "://" in value or value.startswith("git@"):
        return value
    if Path(value).is_absolute():
        return str(Path(value))
    if _SLUG.fullmatch(value) and ".." not in value:
        return f"https://github.com/{value}.git"
    raise WorkspaceError(
        f"app_repo {app_repo!r} is not owner/repo, a git URL, or an absolute local path"
    )


def _finish_clone(repo: Path, branch: str) -> None:
    """Make sure ``branch`` exists locally and is checked out in the clone."""
    if _has_ref(repo, f"refs/heads/{branch}"):
        return
    if _has_ref(repo, f"refs/remotes/origin/{branch}"):
        _git("checkout", "-B", branch, f"origin/{branch}", cwd=repo)
        return
    if _has_ref(repo, "HEAD"):
        raise WorkspaceError(f"app_repo has commits but no branch {branch!r} (app_default_branch)")
    # A fresh repository with no commits: give it one, locally. Nothing is pushed.
    _git("symbolic-ref", "HEAD", f"refs/heads/{branch}", cwd=repo)
    _git("commit", "--allow-empty", "-m", INITIAL_COMMIT_MESSAGE, cwd=repo)


def ensure_app_clone(config: FactoryConfig) -> Path:
    """Clone ``app_repo`` to ``<workspace_root>/app/`` unless it is already there.

    An existing clone must have the same ``origin``. Returns the clone's path.
    """
    source = app_clone_source(config.app_repo)
    branch = config.app_default_branch
    app = config.app_dir()
    if app.exists():
        if not (app / ".git").exists():
            raise WorkspaceError(f"{app} exists but is not a git clone; remove it or move it")
        origin = _git("remote", "get-url", "origin", cwd=app, check=False).stdout.strip()
        if origin != source:
            raise WorkspaceError(
                f"{app} is a clone of {origin or 'nothing'!r}, not app_repo {source!r}"
            )
        _finish_clone(app, branch)
        write_git_exclude(app, config.builder.git_exclude)
        return app

    partial = app.with_name(app.name + ".partial")
    if partial.exists():
        _rmtree(partial)
    partial.parent.mkdir(parents=True, exist_ok=True)
    _git("clone", "--quiet", source, str(partial))
    _finish_clone(partial, branch)
    partial.rename(app)
    write_git_exclude(app, config.builder.git_exclude)
    return app


def write_git_exclude(repo: Path, patterns: list[str]) -> bool:
    """Add each missing pattern to ``repo``'s ``.git/info/exclude``; ``True`` if changed.

    The exclude file is in the clone's common git folder, so every worktree made from the
    clone ignores the patterns too (decision 0092). Nothing in the repository changes.
    """
    if not patterns:
        return False
    rel = _git("rev-parse", "--git-common-dir", cwd=repo).stdout.strip()
    common = Path(rel) if Path(rel).is_absolute() else repo / rel
    path = common / "info" / "exclude"
    text = path.read_bytes().decode("utf-8") if path.exists() else ""
    present = {line.strip() for line in text.splitlines()}
    missing = [p for p in patterns if p.strip() not in present]
    if not missing:
        return False
    if text and not text.endswith("\n"):
        text += "\n"
    text += "# factory.yaml builder.git_exclude (decision 0092)\n"
    text += "".join(f"{p}\n" for p in missing)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return True


# --- pack snapshot ---------------------------------------------------------------------


def _pack_files(build_input: Path) -> list[Path]:
    if not build_input.is_dir():
        raise WorkspaceError(f"{build_input} is not a folder")
    files = []
    for path in sorted(build_input.rglob("*")):
        if path.is_symlink():
            # A link could pull holdout/ or other files outside build-input/ into /pack.
            raise WorkspaceError(f"{path} is a symbolic link; the pack must hold plain files")
        if path.is_file():
            files.append(path)
    return files


def pack_sha(pack_path: Path) -> str:
    """SHA-256 of ``<pack_path>/build-input/``: every file's relative path and content."""
    build_input = pack_path / _PACK_FOLDER
    digest = hashlib.sha256()
    for path in _pack_files(build_input):
        rel = path.relative_to(build_input).as_posix()
        digest.update(rel.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).hexdigest().encode("ascii") + b"\n")
    return digest.hexdigest()


def snapshot_pack(pack_path: Path, config: FactoryConfig) -> Path:
    """Copy ``build-input/`` to ``<workspace_root>/pack/<pack-sha>/build-input/``.

    Skips the copy if that snapshot already exists. Only ``build-input/`` is copied, never
    ``holdout/`` or ``factory-tests/``. Files are made read-only. Returns
    ``<workspace_root>/pack/<pack-sha>/``, the folder mounted at ``/pack``.
    """
    sha = pack_sha(pack_path)
    target = config.pack_snapshot_dir(sha)
    if target.exists():
        return target
    partial = target.with_name(target.name + ".partial")
    if partial.exists():
        _rmtree(partial)
    source = pack_path / _PACK_FOLDER
    for path in _pack_files(source):
        dest = partial / _PACK_FOLDER / path.relative_to(source)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        dest.chmod(stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)
    if pack_sha(partial) != sha:
        raise WorkspaceError(f"the pack changed while it was being copied from {pack_path}")
    partial.rename(target)
    return target


def _tree_digests(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in _pack_files(root)
    }


def snapshot_holdout(pack_path: Path, config: FactoryConfig) -> Path:
    """Copy the pack's ``holdout/`` to ``<workspace_root>/holdout/<pack-sha>/`` (§7.13).

    ``<pack-sha>`` is the build-input hash (:func:`pack_sha`), so a run's holdout snapshot
    sits next to its pack snapshot by the same name. Only the verifier mounts it
    (decision 0087). Files are made read-only. An existing snapshot is kept when its files
    match the pack's; a different ``holdout/`` under the same build-input raises
    :class:`WorkspaceError`, so a run never verifies against stale scenarios.
    """
    sha = pack_sha(pack_path)
    source = pack_path / "holdout"
    target = config.holdout_snapshot_dir(sha)
    wanted = _tree_digests(source)
    if target.exists():
        if _tree_digests(target) != wanted:
            raise WorkspaceError(
                f"holdout snapshot {target} does not match {source}; the pack's holdout/ "
                "changed without its build-input/ changing"
            )
        return target
    partial = target.with_name(target.name + ".partial")
    if partial.exists():
        _rmtree(partial)
    for rel in wanted:
        dest = partial / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / rel, dest)
        dest.chmod(stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)
    if _tree_digests(partial) != wanted:
        raise WorkspaceError("the pack's holdout/ changed while it was being copied")
    partial.rename(target)
    return target


# --- story worktrees -------------------------------------------------------------------


def story_slug(summary: str) -> str:
    """A branch-safe slug of a story's summary: lower case, hyphens, at most 40 characters."""
    slug = re.sub(r"[^a-z0-9]+", "-", summary.lower()).strip("-")
    slug = slug[:_SLUG_MAX].rstrip("-")
    return slug or "story"


def story_branch(story_id: str, summary: str) -> str:
    """The story's branch, ``story/<story-id>-<slug>`` (§7.13)."""
    if not _STORY_ID.fullmatch(story_id) or ".." in story_id:
        raise WorkspaceError(f"story ID {story_id!r} cannot be used in a branch name")
    return f"story/{story_id}-{story_slug(summary)}"


def _worktrees(app: Path) -> dict[Path, str | None]:
    """Registered worktrees: resolved path → checked-out branch (``None`` if detached)."""
    out = _git("worktree", "list", "--porcelain", cwd=app).stdout
    found: dict[Path, str | None] = {}
    path: Path | None = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree ")).resolve()
            found[path] = None
        elif line.startswith("branch ") and path is not None:
            found[path] = line.removeprefix("branch ").removeprefix("refs/heads/")
    return found


def create_worktree(
    run_id: str,
    story_id: str,
    config: FactoryConfig,
    *,
    summary: str,
    rebuild_round: int | None = None,
) -> Path:
    """Add ``<workspace_root>/worktrees/<run-id>/<story-id>/`` on ``story/<story-id>-<slug>``.

    The branch starts from ``app_default_branch`` in the app clone, or is reused if it
    exists. A worktree already there on the same branch is returned as it is. For rebuild
    round ``n`` (decision 0137) the branch is ``story/<story-id>-<slug>-r<n>``, new from
    the default branch: the story's first branch is merged and behind it.
    """
    app = config.app_dir()
    if not (app / ".git").exists():
        raise WorkspaceError(f"no app clone at {app}; run ensure_app_clone first")
    branch = story_branch(story_id, summary)
    if rebuild_round is not None:
        branch = f"{branch}-r{rebuild_round}"
    path = config.worktrees_dir(run_id) / story_id

    _git("worktree", "prune", cwd=app)  # forget worktrees whose folders were removed
    registered = _worktrees(app)
    if path.resolve() in registered:
        on = registered[path.resolve()]
        if on != branch:
            raise WorkspaceError(f"worktree {path} is on {on or 'a detached HEAD'}, not {branch}")
        return path
    if path.exists():
        raise WorkspaceError(f"{path} exists but is not a worktree of {app}")
    if branch in registered.values():
        raise WorkspaceError(f"branch {branch} is already checked out in another worktree")

    path.parent.mkdir(parents=True, exist_ok=True)
    if _has_ref(app, f"refs/heads/{branch}"):
        _git("worktree", "add", str(path), branch, cwd=app)
    else:
        base = config.app_default_branch
        _git("worktree", "add", "-b", branch, str(path), base, cwd=app)
    return path


def checkout_commit(source: Path, dest: Path, commit: str, *, clean: bool = False) -> Path:
    """A standalone clone of ``source`` at ``dest``, detached at ``commit`` (decision 0085).

    Unlike a worktree, the clone has its own ``.git`` folder, so git works inside a
    container that mounts only ``dest``. Repeat-safe: an existing clone of ``source`` is
    fetched and moved to ``commit``; ``clean=True`` also removes untracked and ignored
    files, such as an earlier build's output.
    """
    origin = str(source.resolve())
    if dest.exists():
        if not (dest / ".git").is_dir():
            raise WorkspaceError(f"{dest} exists but is not a git clone; remove it or move it")
        got = _git("remote", "get-url", "origin", cwd=dest, check=False).stdout.strip()
        if got != origin:
            raise WorkspaceError(f"{dest} is a clone of {got or 'nothing'!r}, not {origin!r}")
        _git("fetch", "--quiet", "origin", cwd=dest)
    else:
        partial = dest.with_name(dest.name + ".partial")
        if partial.exists():
            _rmtree(partial)
        partial.parent.mkdir(parents=True, exist_ok=True)
        _git("clone", "--quiet", "--no-checkout", origin, str(partial))
        partial.rename(dest)
    _git("checkout", "--quiet", "--force", "--detach", commit, cwd=dest)
    if clean:
        _git("clean", "-ffdxq", cwd=dest)
    return dest


def _rmtree(path: Path) -> None:
    """Remove a folder this module made, including read-only files (Windows)."""

    def unlock(func: Callable[[str], object], target: str, _exc: BaseException) -> None:
        Path(target).chmod(stat.S_IWRITE | stat.S_IREAD)
        func(target)

    shutil.rmtree(path, onexc=unlock)


def commit_file(worktree: Path, rel_path: str, message: str) -> str | None:
    """Commit only ``rel_path`` on the worktree's branch, as the orchestrator.

    Returns the new commit's SHA, or ``None`` when the file is already committed as it
    is (a rerun). Every other change in the worktree, staged or not, is left as it was.
    Nothing is pushed. A git failure raises :class:`WorkspaceError`.
    """
    _git("add", "--", rel_path, cwd=worktree)
    staged = _git("diff", "--cached", "--quiet", "--", rel_path, cwd=worktree, check=False)
    if staged.returncode == 0:
        return None
    _git("commit", "--quiet", "-m", message, "--", rel_path, cwd=worktree)
    return _git("rev-parse", "HEAD", cwd=worktree).stdout.strip()


def commit_paths(worktree: Path, rel_paths: Sequence[str], message: str) -> str | None:
    """Commit only ``rel_paths`` (added, changed, or removed), as the orchestrator.

    Like :func:`commit_file` for several paths: returns the new commit's SHA, or ``None``
    when they are already committed as they are. Other changes are left as they were.
    """
    if not rel_paths:
        return None
    _git("add", "--all", "--", *rel_paths, cwd=worktree)
    staged = _git("diff", "--cached", "--quiet", "--", *rel_paths, cwd=worktree, check=False)
    if staged.returncode == 0:
        return None
    _git("commit", "--quiet", "-m", message, "--", *rel_paths, cwd=worktree)
    return _git("rev-parse", "HEAD", cwd=worktree).stdout.strip()


def last_commit_of(worktree: Path, rel_paths: Sequence[str]) -> str | None:
    """The newest commit on ``HEAD`` that touched one of ``rel_paths``, or ``None``."""
    if not rel_paths:
        return None
    out = _git("log", "-1", "--format=%H", "--", *rel_paths, cwd=worktree).stdout.strip()
    return out or None


def head_commit(worktree: Path) -> str:
    """The worktree's ``HEAD`` commit SHA."""
    return _git("rev-parse", "HEAD", cwd=worktree).stdout.strip()


def dirty_paths(worktree: Path, rel_paths: Sequence[str]) -> list[str]:
    """Those of ``rel_paths`` whose content differs from ``HEAD``: changed, added, or
    removed, staged or not. Paths that do not exist and are not tracked are left out."""
    if not rel_paths:
        return []
    out = _git(
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=all",
        "--no-renames",
        "--",
        *rel_paths,
        cwd=worktree,
    ).stdout
    wanted = set(rel_paths)
    found = {entry[3:] for entry in out.split("\0") if len(entry) > 3}
    return sorted(found & wanted)


def fold_commits(worktree: Path, base: str) -> bool:
    """Undo the commits made on top of ``base``, keeping their changes staged.

    For a session that committed although the orchestrator commits (decision 0067):
    ``git reset --soft base`` moves the branch back and leaves every change in the index
    and the files, so the orchestrator's one commit holds them. Nothing is pushed, and
    the undone commits stay in the reflog. Returns ``False`` when ``HEAD`` is ``base``.
    Raises :class:`HistoryRewrittenError` when ``base`` is not an ancestor of ``HEAD``
    (the branch's history was rewritten, not added to).
    """
    if head_commit(worktree) == base:
        return False
    _check_ancestor(worktree, base)
    _git("reset", "--quiet", "--soft", base, cwd=worktree)
    return True


def _check_ancestor(worktree: Path, base: str) -> None:
    ancestor = _git("merge-base", "--is-ancestor", base, "HEAD", cwd=worktree, check=False)
    if ancestor.returncode != 0:
        raise HistoryRewrittenError(
            f"the branch was rewritten: {base[:12]} is no longer an ancestor of HEAD "
            f"{head_commit(worktree)[:12]}"
        )


def changes_since(worktree: Path, base: str) -> list[str]:
    """Every path that differs from commit ``base``: changed by a commit on top of it, or
    changed, added, or removed and not committed (untracked files included, ignored ones
    not). Raises :class:`HistoryRewrittenError` when ``base`` is not an ancestor of
    ``HEAD``."""
    _check_ancestor(worktree, base)
    committed = changed_between(worktree, base, "HEAD")
    out = _git(
        "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", cwd=worktree
    ).stdout
    dirty = {entry[3:] for entry in out.split("\0") if len(entry) > 3}
    return sorted({*committed, *dirty})


def reset_to(worktree: Path, base: str) -> None:
    """Put the worktree back at commit ``base`` (decision 0089): drop the commits on top
    of it and every uncommitted change, untracked files included (ignored files stay).

    For an implementation session the factory was killed in: its half-done work is
    thrown away before the task is planned again. Nothing is pushed; dropped commits stay
    in the reflog. Raises :class:`HistoryRewrittenError` when ``base`` is not an ancestor
    of ``HEAD``.
    """
    _check_ancestor(worktree, base)
    _git("reset", "--quiet", "--hard", base, cwd=worktree)
    _git("clean", "--quiet", "--force", "-d", cwd=worktree)


def commit_subjects(repo: Path, ref: str = "HEAD") -> list[str]:
    """The subject line of every commit reachable from ``ref``, newest first."""
    out = _git("log", "--format=%s", ref, cwd=repo).stdout
    return [line for line in out.splitlines() if line]


def head_message(worktree: Path) -> str:
    """The full message of ``HEAD``, without its trailing newline."""
    return _git("log", "-1", "--format=%B", cwd=worktree).stdout.strip()


def parent_commit(worktree: Path) -> str | None:
    """``HEAD``'s first parent, or ``None`` for a root commit."""
    out = _git("rev-parse", "--verify", "--quiet", "HEAD^", cwd=worktree, check=False)
    return out.stdout.strip() or None


def changed_between(worktree: Path, base: str, head: str) -> list[str]:
    """The paths whose content differs between commits ``base`` and ``head``."""
    out = _git("diff", "--name-only", "--no-renames", "-z", base, head, cwd=worktree).stdout
    return sorted(path for path in out.split("\0") if path)


def head_branch(worktree: Path) -> str:
    """The branch checked out in the worktree (``HEAD`` when it is detached)."""
    return _git("rev-parse", "--abbrev-ref", "HEAD", cwd=worktree).stdout.strip()


def merge_base(worktree: Path, ref: str) -> str:
    """The commit where ``HEAD`` branched from ``ref``: their best common ancestor."""
    return _git("merge-base", ref, "HEAD", cwd=worktree).stdout.strip()


def commits_between(worktree: Path, base: str, head: str) -> list[tuple[str, str]]:
    """``(sha, subject)`` of each commit in ``base..head``, oldest first."""
    out = _git("log", "--reverse", "--format=%H%x00%s%x00", f"{base}..{head}", cwd=worktree)
    parts = out.stdout.split("\0")
    return [
        (parts[i].strip(), parts[i + 1]) for i in range(0, len(parts) - 1, 2) if parts[i].strip()
    ]


def diff_between(worktree: Path, base: str, head: str, rel_paths: Sequence[str]) -> str:
    """The unified diff of ``rel_paths`` from commit ``base`` to ``head`` (empty for none)."""
    if not rel_paths:
        return ""
    args = ("diff", "--no-color", "--no-ext-diff", "--no-renames", base, head, "--")
    return _git(*args, *rel_paths, cwd=worktree).stdout
