"""Unit tests for factory.graph.worktree (brief §7.1, §7.13; decision 0033).

These use real git on local bare repositories in ``tmp_path``: the steps under test are
git operations, and repeat safety is about what git leaves on disk.
"""

from __future__ import annotations

import shutil
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from factory.config import FactoryConfig, load_config
from factory.graph.worktree import (
    INITIAL_COMMIT_MESSAGE,
    HistoryRewrittenError,
    WorkspaceError,
    app_clone_source,
    changes_since,
    create_worktree,
    ensure_app_clone,
    pack_sha,
    reset_to,
    snapshot_pack,
    story_branch,
    story_slug,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "factory.yaml.example"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}
RUN = "run-1"
STORY = "PROJ-2"


def git(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def bare_repo(path: Path, *, commits_on: str | None = None) -> Path:
    """A bare repository, empty or with one commit on ``commits_on``."""
    git("init", "--quiet", "--bare", "-b", commits_on or "main", str(path))
    if commits_on:
        work = path.with_name(path.name + "-seed")
        git("clone", "--quiet", str(path), str(work))
        (work / "README.md").write_text("app\n", encoding="utf-8")
        git("add", "README.md", cwd=work)
        git("commit", "--quiet", "-m", "seed", cwd=work)
        git("push", "--quiet", "origin", f"HEAD:{commits_on}", cwd=work)
    return path


def make_config(tmp_path: Path, app_repo: str, **extra: Any) -> FactoryConfig:
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    data["workspace_root"] = str(tmp_path / "ws")
    data["pack_path"] = str(tmp_path / "pack")
    data["app_repo"] = app_repo
    data.update(extra)
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ=ENV)


@pytest.fixture
def seeded(tmp_path: Path) -> FactoryConfig:
    """Config whose app_repo has one commit on main, with the clone already made."""
    config = make_config(tmp_path, str(bare_repo(tmp_path / "origin.git", commits_on="main")))
    ensure_app_clone(config)
    return config


def make_pack(root: Path) -> Path:
    (root / "build-input" / "sub").mkdir(parents=True)
    (root / "build-input" / "00-manifest.md").write_text("# Manifest\n", encoding="utf-8")
    (root / "build-input" / "sub" / "02-rules.md").write_text("BR-01 x\n", encoding="utf-8")
    (root / "holdout").mkdir()
    (root / "holdout" / "hidden-scenarios.md").write_text("HS-01 secret\n", encoding="utf-8")
    (root / "factory-tests").mkdir()
    (root / "factory-tests" / "FT-01.md").write_text("ft\n", encoding="utf-8")
    return root


# --- app_clone_source ------------------------------------------------------------------


def test_slug_means_github() -> None:
    assert app_clone_source("acme/tldr-rust") == "https://github.com/acme/tldr-rust.git"


@pytest.mark.parametrize(
    "value",
    ["https://git.example.com/a/b.git", "ssh://git@example.com/a/b.git", "git@github.com:a/b.git"],
)
def test_urls_are_used_as_given(value: str) -> None:
    assert app_clone_source(value) == value


def test_absolute_path_is_used_as_given(tmp_path: Path) -> None:
    assert app_clone_source(str(tmp_path / "origin.git")) == str(tmp_path / "origin.git")


@pytest.mark.parametrize(
    "value", ["<your-github-org>/tldr-rust-client", "justname", "a/b/c", "../a/b", "./a/b"]
)
def test_other_values_are_refused(value: str) -> None:
    with pytest.raises(WorkspaceError, match="not owner/repo"):
        app_clone_source(value)


# --- ensure_app_clone ------------------------------------------------------------------


def test_clone_of_an_empty_repo_gets_one_local_empty_commit(tmp_path: Path) -> None:
    origin = bare_repo(tmp_path / "origin.git")
    config = make_config(tmp_path, str(origin))
    app = ensure_app_clone(config)
    assert app == config.workspace_root / "app"
    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=app) == "main"
    assert git("log", "--format=%s", cwd=app) == INITIAL_COMMIT_MESSAGE
    assert git("ls-files", cwd=app) == ""
    # Nothing was pushed: the source is still empty.
    assert git("for-each-ref", cwd=origin) == ""


def test_clone_of_a_repo_with_commits_checks_out_the_default_branch(tmp_path: Path) -> None:
    config = make_config(tmp_path, str(bare_repo(tmp_path / "o.git", commits_on="main")))
    app = ensure_app_clone(config)
    assert git("log", "--format=%s", cwd=app) == "seed"
    assert (app / "README.md").read_text(encoding="utf-8") == "app\n"


def test_clone_is_repeat_safe(tmp_path: Path) -> None:
    config = make_config(tmp_path, str(bare_repo(tmp_path / "origin.git")))
    app = ensure_app_clone(config)
    head = git("rev-parse", "HEAD", cwd=app)
    assert ensure_app_clone(config) == app
    assert git("rev-parse", "HEAD", cwd=app) == head  # no second initial commit
    assert git("rev-list", "--count", "HEAD", cwd=app) == "1"


def test_clone_with_a_non_default_branch_uses_app_default_branch(tmp_path: Path) -> None:
    origin = bare_repo(tmp_path / "o.git", commits_on="trunk")
    config = make_config(tmp_path, str(origin), app_default_branch="trunk")
    app = ensure_app_clone(config)
    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=app) == "trunk"


def test_repo_without_the_default_branch_is_refused(tmp_path: Path) -> None:
    config = make_config(tmp_path, str(bare_repo(tmp_path / "o.git", commits_on="develop")))
    with pytest.raises(WorkspaceError, match="no branch 'main'"):
        ensure_app_clone(config)
    assert not config.app_dir().exists()


def test_leftover_partial_clone_is_replaced(tmp_path: Path) -> None:
    config = make_config(tmp_path, str(bare_repo(tmp_path / "origin.git")))
    partial = config.workspace_root / "app.partial"
    partial.mkdir(parents=True)
    (partial / "junk.txt").write_text("half a clone", encoding="utf-8")
    app = ensure_app_clone(config)
    assert not partial.exists()
    assert not (app / "junk.txt").exists()


def test_clone_with_another_origin_is_refused(tmp_path: Path) -> None:
    config = make_config(tmp_path, str(bare_repo(tmp_path / "a.git")))
    ensure_app_clone(config)
    other = make_config(tmp_path, str(bare_repo(tmp_path / "b.git")))
    with pytest.raises(WorkspaceError, match="is a clone of"):
        ensure_app_clone(other)


def test_folder_that_is_not_a_clone_is_refused(tmp_path: Path) -> None:
    config = make_config(tmp_path, str(bare_repo(tmp_path / "origin.git")))
    config.app_dir().mkdir(parents=True)
    with pytest.raises(WorkspaceError, match="not a git clone"):
        ensure_app_clone(config)


def test_missing_source_fails_cleanly(tmp_path: Path) -> None:
    config = make_config(tmp_path, str(tmp_path / "nowhere.git"))
    with pytest.raises(WorkspaceError, match="git clone"):
        ensure_app_clone(config)
    assert not config.app_dir().exists()


# --- snapshot_pack ---------------------------------------------------------------------


def test_snapshot_copies_only_build_input_read_only(tmp_path: Path) -> None:
    pack = make_pack(tmp_path / "pack")
    config = make_config(tmp_path, "acme/app")
    snap = snapshot_pack(pack, config)
    assert snap == config.workspace_root / "pack" / pack_sha(pack)
    files = sorted(p.relative_to(snap).as_posix() for p in snap.rglob("*") if p.is_file())
    assert files == ["build-input/00-manifest.md", "build-input/sub/02-rules.md"]
    assert (snap / "build-input" / "sub" / "02-rules.md").read_text(encoding="utf-8") == "BR-01 x\n"
    for path in snap.rglob("*"):
        if path.is_file():
            assert not path.stat().st_mode & stat.S_IWRITE
    assert pack_sha(snap) == pack_sha(pack)


def test_snapshot_is_skipped_when_it_exists(tmp_path: Path) -> None:
    pack = make_pack(tmp_path / "pack")
    config = make_config(tmp_path, "acme/app")
    snap = snapshot_pack(pack, config)
    marker = snap / "marker"
    marker.write_text("kept", encoding="utf-8")
    assert snapshot_pack(pack, config) == snap
    assert marker.read_text(encoding="utf-8") == "kept"


def test_leftover_partial_snapshot_is_replaced(tmp_path: Path) -> None:
    pack = make_pack(tmp_path / "pack")
    config = make_config(tmp_path, "acme/app")
    partial = config.workspace_root / "pack" / f"{pack_sha(pack)}.partial"
    (partial / "build-input").mkdir(parents=True)
    junk = partial / "build-input" / "junk.md"
    junk.write_text("x", encoding="utf-8")
    junk.chmod(stat.S_IREAD)  # read-only leftovers must still be removed
    snap = snapshot_pack(pack, config)
    assert not partial.exists()
    assert not (snap / "build-input" / "junk.md").exists()


def test_pack_sha_follows_content_and_paths(tmp_path: Path) -> None:
    pack = make_pack(tmp_path / "pack")
    first = pack_sha(pack)
    assert len(first) == 64 and pack_sha(pack) == first
    (pack / "holdout" / "hidden-scenarios.md").write_text("changed", encoding="utf-8")
    assert pack_sha(pack) == first  # holdout is not part of the snapshot
    (pack / "build-input" / "00-manifest.md").write_text("# Manifest v2\n", encoding="utf-8")
    second = pack_sha(pack)
    assert second != first
    (pack / "build-input" / "00-manifest.md").rename(pack / "build-input" / "00-other.md")
    assert pack_sha(pack) not in {first, second}


def test_pack_without_build_input_is_refused(tmp_path: Path) -> None:
    with pytest.raises(WorkspaceError, match="not a folder"):
        pack_sha(tmp_path)


def test_symlink_in_pack_is_refused(tmp_path: Path) -> None:
    pack = make_pack(tmp_path / "pack")
    link = pack / "build-input" / "leak.md"
    try:
        link.symlink_to(pack / "holdout" / "hidden-scenarios.md")
    except OSError:
        pytest.skip("this machine cannot create symbolic links")
    config = make_config(tmp_path, "acme/app")
    with pytest.raises(WorkspaceError, match="symbolic link"):
        snapshot_pack(pack, config)
    assert not (config.workspace_root / "pack").exists()


# --- worktrees -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("summary", "slug"),
    [
        ("Cache pages", "cache-pages"),
        ("  Render: {{param}} & `code`!  ", "render-param-code"),
        ("Ünïcode only ✓", "n-code-only"),
        ("!!!", "story"),
        ("a" * 50, "a" * 40),
        ("word " * 10, "word-word-word-word-word-word-word-word"),
    ],
)
def test_story_slug(summary: str, slug: str) -> None:
    assert story_slug(summary) == slug


def test_story_branch() -> None:
    assert story_branch("PROJ-2", "Cache pages") == "story/PROJ-2-cache-pages"
    for bad in ["", "../x", "a/b", "-x", "a b"]:
        with pytest.raises(WorkspaceError):
            story_branch(bad, "x")


def test_worktree_is_created_on_the_story_branch(seeded: FactoryConfig) -> None:
    path = create_worktree(RUN, STORY, seeded, summary="Cache pages")
    assert path == seeded.workspace_root / "worktrees" / RUN / STORY
    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=path) == "story/PROJ-2-cache-pages"
    main = git("rev-parse", "main", cwd=seeded.app_dir())
    assert git("rev-parse", "HEAD", cwd=path) == main
    assert (path / "README.md").exists()
    # The app clone itself stays on the default branch.
    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=seeded.app_dir()) == "main"


def test_worktree_is_repeat_safe(seeded: FactoryConfig) -> None:
    path = create_worktree(RUN, STORY, seeded, summary="Cache pages")
    (path / "work.txt").write_text("in progress", encoding="utf-8")
    assert create_worktree(RUN, STORY, seeded, summary="Cache pages") == path
    assert (path / "work.txt").read_text(encoding="utf-8") == "in progress"


def test_removed_worktree_is_recreated_on_the_existing_branch(seeded: FactoryConfig) -> None:
    path = create_worktree(RUN, STORY, seeded, summary="Cache pages")
    (path / "new.txt").write_text("x", encoding="utf-8")
    git("add", "new.txt", cwd=path)
    git("commit", "--quiet", "-m", "story work", cwd=path)
    head = git("rev-parse", "HEAD", cwd=path)
    git("worktree", "remove", "--force", str(path), cwd=seeded.app_dir())
    again = create_worktree(RUN, STORY, seeded, summary="Cache pages")
    assert git("rev-parse", "HEAD", cwd=again) == head  # the branch's commits are kept


def test_deleted_worktree_folder_is_pruned_and_recreated(seeded: FactoryConfig) -> None:
    path = create_worktree(RUN, STORY, seeded, summary="Cache pages")
    shutil.rmtree(path)
    again = create_worktree(RUN, STORY, seeded, summary="Cache pages")
    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=again) == "story/PROJ-2-cache-pages"


def test_worktree_on_another_branch_is_refused(seeded: FactoryConfig) -> None:
    create_worktree(RUN, STORY, seeded, summary="Cache pages")
    with pytest.raises(WorkspaceError, match="not story/PROJ-2-render"):
        create_worktree(RUN, STORY, seeded, summary="Render")


def test_branch_checked_out_elsewhere_is_refused(seeded: FactoryConfig) -> None:
    create_worktree(RUN, STORY, seeded, summary="Cache pages")
    with pytest.raises(WorkspaceError, match="already checked out"):
        create_worktree("run-2", STORY, seeded, summary="Cache pages")


def test_folder_in_the_way_is_refused(seeded: FactoryConfig) -> None:
    path = seeded.worktrees_dir(RUN) / STORY
    path.mkdir(parents=True)
    with pytest.raises(WorkspaceError, match="not a worktree"):
        create_worktree(RUN, STORY, seeded, summary="Cache pages")


def test_worktree_needs_the_app_clone(tmp_path: Path) -> None:
    config = make_config(tmp_path, "acme/app")
    with pytest.raises(WorkspaceError, match="ensure_app_clone"):
        create_worktree(RUN, STORY, config, summary="x")


def test_unsafe_run_id_is_refused(seeded: FactoryConfig) -> None:
    with pytest.raises(ValueError, match="safe path segment"):
        create_worktree("..", STORY, seeded, summary="x")


def test_reset_to_drops_commits_and_uncommitted_work(seeded: FactoryConfig) -> None:
    """A killed implementation's work is thrown away (decision 0089); ignored files stay."""
    path = create_worktree(RUN, STORY, seeded, summary="Cache pages")
    (path / ".gitignore").write_text("*.log\n", encoding="utf-8")
    git("add", ".gitignore", cwd=path)
    git("commit", "-qm", "ignore logs", cwd=path)
    base = git("rev-parse", "HEAD", cwd=path)
    (path / "a.txt").write_text("a\n", encoding="utf-8")
    git("add", "a.txt", cwd=path)
    git("commit", "-qm", "wip", cwd=path)
    (path / "README.md").write_text("changed\n", encoding="utf-8")
    (path / "src").mkdir()
    (path / "src" / "new.py").write_text("x = 1\n", encoding="utf-8")
    (path / "build.log").write_text("ignored\n", encoding="utf-8")

    assert changes_since(path, base) == ["README.md", "a.txt", "src/new.py"]
    reset_to(path, base)
    assert git("rev-parse", "HEAD", cwd=path) == base
    assert git("status", "--porcelain", "--untracked-files=all", cwd=path) == ""
    assert (path / "README.md").read_text(encoding="utf-8") == "app\n"
    assert not (path / "src").exists() and not (path / "a.txt").exists()
    assert (path / "build.log").exists()
    assert changes_since(path, base) == []
    reset_to(path, base)  # repeat-safe


def test_reset_to_refuses_a_rewritten_branch(seeded: FactoryConfig) -> None:
    path = create_worktree(RUN, STORY, seeded, summary="Cache pages")
    (path / "a.txt").write_text("a\n", encoding="utf-8")
    git("add", "a.txt", cwd=path)
    git("commit", "-qm", "a", cwd=path)
    base = git("rev-parse", "HEAD", cwd=path)
    git("reset", "-q", "--hard", "HEAD~1", cwd=path)
    (path / "b.txt").write_text("b\n", encoding="utf-8")
    git("add", "b.txt", cwd=path)
    git("commit", "-qm", "b", cwd=path)
    for step in (changes_since, reset_to):
        with pytest.raises(HistoryRewrittenError):
            step(path, base)
    assert (path / "b.txt").exists()
