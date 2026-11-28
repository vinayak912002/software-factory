"""The five guard checks of brief §7.7, as pure functions of one tool call (decision 0032).

Each check takes the session's :class:`GuardPolicy` and one OpenHands tool call (the tool's
name and its action as a JSON object, as the SDK passes it to a ``PreToolUse`` hook) and
returns a :class:`Block`, or ``None`` to let the call run.

============  =================================================================
edit          file edits outside ``/workspace`` (scratch dirs aside), in ``.git/``, in
              locked test paths, or outside the approved plan's files
package       installs of packages not already in the lockfile
network       network tools and URLs to hosts other than the registries and the proxy
secrets       reads of ``.env`` files, ``*secret*`` paths, ``holdout/``, the environment
tests_run     running the test suite, in sessions where the test runner owns testing
============  =================================================================

Paths are resolved against the policy's workspace after following symlinks
(``os.path.realpath``), so ``../`` and links cannot reach outside it (§7.13).

Shell commands are checked by reading them, which is a best effort: an agent can still
write a script and run it. The guards are one layer. The others are the builder
container's mounts, its user, and its network (decisions 0026, 0031), and the worktree
diff the orchestrator checks after the session. Wherever the reading is unsure, the
check blocks: unbalanced quotes, ``cd`` outside a subshell, and write targets built from
variables.
"""

from __future__ import annotations

import fnmatch
import glob
import os
import re
import shlex
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

# --------------------------------------------------------------------------- tools

#: OpenHands 1.62.0 tool names (``ToolDefinition.name``) and the guards that see them.
TERMINAL_TOOL = "terminal"
FILE_EDITOR_TOOLS = frozenset({"file_editor", "planning_file_editor"})
PATCH_TOOL = "apply_patch"
SEARCH_TOOLS = frozenset({"glob", "grep"})
#: ``file_editor`` commands that change a file; ``view`` only reads.
EDIT_COMMANDS = frozenset({"create", "str_replace", "insert", "undo_edit"})

#: Test locations locked after the test review (§7.7). Entries ending in ``/`` are
#: directories; entries with ``*``, ``?``, or ``[`` are globs.
DEFAULT_TEST_PATHS: tuple[str, ...] = (
    "tests/",
    "conftest.py",
    "pytest.ini",
    "tox.ini",
    "noxfile.py",
    "jest.config.*",
    "vitest.config.*",
    ".mocharc*",
)

#: Template files that hold no secrets, so reading them is allowed.
ENV_TEMPLATES = frozenset({".env.example", ".env.sample", ".env.template"})


# --------------------------------------------------------------------------- policy


def _check_app_entry(value: str) -> str:
    parts = value.rstrip("/").split("/")
    if (
        not value
        or value != value.strip()
        or "\\" in value
        or value.startswith("/")
        or ":" in parts[0]
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise ValueError(f"{value!r} must be a path relative to the app repository's root")
    return value


class GuardPolicy(BaseModel):
    """What one session may do. The factory writes it into the read-only bundle mount.

    ``editable`` lists the app files (and ``dir/`` prefixes or globs) the session may
    change: the approved plan's files for implementation and fix sessions, ``tests/``
    for the test writer, nothing for read-only roles. ``tests_locked`` blocks edits to
    ``test_paths`` even when ``editable`` names them. ``block_test_runs`` is set for
    implementation and fix sessions (§7.7). ``allowed_hosts`` are the hostnames commands
    may reach: the LLM proxy and the package registries. ``scratch_dirs`` are absolute
    directories outside the workspace that file edits may write to.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace: str = "/workspace"
    editable: tuple[str, ...] = ()
    tests_locked: bool = False
    test_paths: tuple[str, ...] = DEFAULT_TEST_PATHS
    block_test_runs: bool = False
    allowed_hosts: tuple[str, ...] = ()
    scratch_dirs: tuple[str, ...] = Field(default=("/tmp",))

    @field_validator("editable", "test_paths")
    @classmethod
    def _relative_entries(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(_check_app_entry(v) for v in values)

    @field_validator("allowed_hosts")
    @classmethod
    def _hostnames(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        for value in values:
            if not re.fullmatch(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?", value):
                raise ValueError(f"{value!r} must be a lower-case hostname, without a scheme")
        return values


@dataclass(frozen=True)
class Block:
    """Why a tool call is blocked. ``reason`` is shown to the agent."""

    guard: str
    rule: str
    reason: str
    paths: tuple[str, ...] = ()

    def as_json(self) -> dict[str, Any]:
        return {
            "guard": self.guard,
            "rule": self.rule,
            "reason": self.reason,
            "paths": list(self.paths),
        }


class CommandParseError(ValueError):
    """A shell command could not be read safely."""


# --------------------------------------------------------------------------- shell reading

_PUNCTUATION = ";&|()<>\n"
_KEYWORDS = frozenset(
    {"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "for", "case"}
    | {"esac", "select", "!", "{", "}", "time", "coproc", "function"}
)
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
_SHELLS = frozenset({"sh", "bash", "dash", "zsh", "ksh", "ash", "busybox"})
_PLAIN_WRAPPERS = frozenset({"sudo", "doas", "command", "exec", "nohup", "builtin", "nice"})
_PLAIN_WRAPPERS |= frozenset({"ionice", "stdbuf", "unbuffer", "setsid", "chronic"})
_XARGS_VALUE_OPTIONS = frozenset({"-I", "-n", "-P", "-d", "-L", "-s", "-E", "-a"})
_ENV_VALUE_OPTIONS = frozenset({"-u", "-C", "-S", "--unset", "--chdir"})
_MAX_DEPTH = 6
_CD_COMMANDS = frozenset({"cd", "pushd", "popd"})


@dataclass(frozen=True)
class ShellStep:
    """One simple command: its words, its redirections, where it runs, and whether its
    directory changes can last beyond the terminal call (``top_level``)."""

    argv: tuple[str, ...]
    redirects: tuple[tuple[str, str], ...]
    cwd: Path
    top_level: bool


def _strip_heredocs(text: str) -> str:
    """Drop here-document bodies; they are data, not commands."""
    out: list[str] = []
    pending: list[tuple[str, bool]] = []
    for line in text.split("\n"):
        if pending:
            terminator, dash = pending[0]
            if (line.lstrip("\t") if dash else line) == terminator:
                pending.pop(0)
            continue
        out.append(line)
        pending.extend((m.group(2), m.group(0).startswith("<<-")) for m in _HEREDOC.finditer(line))
    return "\n".join(out)


def _substitutions(word: str) -> list[str]:
    """The commands inside ``$(...)`` and backticks in one (quoted) word."""
    found = re.findall(r"`([^`]*)`", word)
    start = word.find("$(")
    while start != -1:
        depth, i = 1, start + 2
        while i < len(word) and depth:
            depth += {"(": 1, ")": -1}.get(word[i], 0)
            i += 1
        found.append(word[start + 2 : i - 1] if depth == 0 else word[start + 2 :])
        start = word.find("$(", i)
    return found


def _tokens(text: str) -> list[str]:
    lexer = shlex.shlex(text, posix=True, punctuation_chars=_PUNCTUATION)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    # shlex would treat a mid-word "#" (as in a URL) as a comment and hide the rest of
    # the line, which bash does not. With no comments, comment text is checked as
    # commands: a false block at worst, never a missed one.
    lexer.commenters = ""
    try:
        raw = list(lexer)
    except ValueError as exc:
        raise CommandParseError(f"cannot read the command ({exc})") from None
    # shlex joins a run of punctuation into one token, such as ")>" or "&&(". Split it
    # into shell operators so subshell parentheses are never lost inside a redirection.
    tokens: list[str] = []
    for token in raw:
        tokens += _OPERATOR_PART.findall(token) if _is_operator(token) else [token]
    return tokens


_OPERATOR_PART = re.compile(r"&>>?|[<>]+[&|]?|\|\||&&|;;|[;&|()\n]")


def _is_operator(token: str) -> bool:
    return bool(token) and all(c in _PUNCTUATION for c in token)


def _base(word: str) -> str:
    return PurePosixPath(word).name if word else word


def _skip_options(words: list[str], value_options: frozenset[str] = frozenset()) -> None:
    while words and words[0].startswith("-") and words[0] != "-":
        option = words.pop(0)
        if option in value_options and words:
            words.pop(0)
        if option == "--":
            break


class _Reader:
    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.steps: list[ShellStep] = []

    def read(self, text: str, cwd: Path, nested: bool, depth: int) -> Path:
        if depth > _MAX_DEPTH:
            raise CommandParseError("the command nests shells too deeply to check")
        tokens = _tokens(_strip_heredocs(text))
        stack: list[Path] = []
        words: list[str] = []
        redirects: list[tuple[str, str]] = []
        i = 0
        while i <= len(tokens):
            token = tokens[i] if i < len(tokens) else ";"
            if _is_operator(token) and ("<" in token or ">" in token):
                target = tokens[i + 1] if i + 1 < len(tokens) else ""
                if words and words[-1].isdigit():
                    words.pop()  # a file descriptor number such as the 2 in 2>&1
                redirects.append((token, target))
                i += 2
                continue
            if _is_operator(token):
                cwd = self._finish(words, redirects, cwd, nested or bool(stack), depth)
                words, redirects = [], []
                for char in token:
                    if char == "(":
                        stack.append(cwd)
                    elif char == ")" and stack:
                        cwd = stack.pop()
                i += 1
                continue
            words.append(token)
            for inner in _substitutions(token):
                self.read(inner, cwd, True, depth + 1)
            i += 1
        return cwd

    def _finish(
        self,
        words: list[str],
        redirects: list[tuple[str, str]],
        cwd: Path,
        nested: bool,
        depth: int,
    ) -> Path:
        argv = list(words)
        while argv and argv[0] in _KEYWORDS:
            argv.pop(0)
        if not argv and not redirects:
            return cwd
        unwrapped = self._unwrap(argv, cwd, depth)
        if unwrapped is None:
            return cwd
        argv = unwrapped
        self.steps.append(ShellStep(tuple(argv), tuple(redirects), cwd, not nested))
        if argv and argv[0] in _CD_COMMANDS:
            target = next((a for a in argv[1:] if not a.startswith("-")), "~")
            return resolve_path(target, cwd)
        return cwd

    def _unwrap(self, argv: list[str], cwd: Path, depth: int) -> list[str] | None:
        """Strip assignments and wrappers; read ``sh -c``, ``eval`` and alias bodies."""
        words = list(argv)
        while words:
            name = _base(words[0])
            if _ASSIGNMENT.match(words[0]):
                words.pop(0)
            elif name in _PLAIN_WRAPPERS:
                words.pop(0)
                _skip_options(words)
            elif name == "timeout":
                words.pop(0)
                _skip_options(words, frozenset({"-s", "-k", "--signal", "--kill-after"}))
                if words:
                    words.pop(0)
            elif name == "env":
                words.pop(0)
                while words and (words[0].startswith("-") or _ASSIGNMENT.match(words[0])):
                    option = words.pop(0)
                    if option in _ENV_VALUE_OPTIONS and words:
                        words.pop(0)
                if not words:
                    return ["env"]
            elif name == "xargs":
                words.pop(0)
                _skip_options(words, _XARGS_VALUE_OPTIONS)
            elif name in _SHELLS and "-c" in words[1:]:
                script_at = words.index("-c", 1) + 1
                if script_at < len(words):
                    self.read(words[script_at], cwd, True, depth + 1)
                return None
            elif name == "eval":
                self.read(" ".join(words[1:]), cwd, True, depth + 1)
                return None
            elif name == "alias":
                for definition in words[1:]:
                    _, sep, body = definition.partition("=")
                    if sep:
                        self.read(body, cwd, True, depth + 1)
                return words
            else:
                break
        return words


def resolve_path(raw: str, cwd: Path) -> Path:
    """``raw`` as an absolute path with every symlink followed (missing parts kept)."""
    expanded = str(Path(raw).expanduser()) if raw.startswith("~") else raw
    absolute = expanded.startswith(("/", "\\")) or bool(PureWindowsPath(expanded).drive)
    path = Path(expanded) if absolute else cwd / expanded
    return Path(os.path.realpath(path))


def shell_steps(command: str, workspace: str) -> list[ShellStep]:
    """The simple commands in ``command``, in order. Raises :class:`CommandParseError`."""
    root = Path(os.path.realpath(workspace))
    reader = _Reader(root)
    reader.read(command, root, False, 0)
    return reader.steps


def _unwrap_runner(argv: Sequence[str]) -> list[str]:
    """``uv run X``, ``poetry run X``, ``npx X``, and ``python -m X`` as ``X ...``."""
    words = list(argv)
    for _ in range(4):
        if not words:
            break
        name = _base(words[0])
        if name in {"uv", "poetry", "pdm", "pipenv", "hatch", "rye"} and words[1:2] == ["run"]:
            words = words[2:]
            _skip_options(words, _RUNNER_VALUE_OPTIONS)
        elif name in {"npx", "bunx", "pnpx"} or (
            name in {"pnpm", "yarn"} and words[1:2] == ["exec"]
        ):
            words = words[2:] if name in {"pnpm", "yarn"} else words[1:]
            _skip_options(words, frozenset({"-p", "--package"}))
        elif _is_python(name) and "-m" in words[1:3]:
            words = words[words.index("-m") + 1 :]
        else:
            break
    return words


_RUNNER_VALUE_OPTIONS = frozenset(
    {"--with", "--with-requirements", "--with-editable", "--python", "-p", "--package"}
    | {"--directory", "--project", "--env-file", "--extra", "--group", "--index", "-w"}
)


def _is_python(name: str) -> bool:
    return bool(re.fullmatch(r"python[0-9.]*|py", name))


def _operands(args: Sequence[str]) -> list[str]:
    """Arguments that are not options."""
    result: list[str] = []
    after_dashes = False
    for arg in args:
        if arg == "--" and not after_dashes:
            after_dashes = True
        elif after_dashes or not arg.startswith("-") or arg == "-":
            result.append(arg)
    return result


# --------------------------------------------------------------------------- paths


def _workspace_root(policy: GuardPolicy) -> Path:
    return Path(os.path.realpath(policy.workspace))


def workspace_relative(policy: GuardPolicy, path: Path) -> str | None:
    """``path`` (already resolved) relative to the workspace, or ``None`` if outside."""
    root = _workspace_root(policy)
    if path == root:
        return ""
    if path.is_relative_to(root):
        return path.relative_to(root).as_posix()
    return None


def matches_entries(rel: str, entries: Iterable[str]) -> bool:
    """Whether the app path ``rel`` is one of ``entries``: a file, a ``dir/``, or a glob."""
    return _matches(rel, entries)


def _matches(rel: str, entries: Iterable[str]) -> bool:
    for entry in entries:
        if entry.endswith("/"):
            if rel == entry[:-1] or rel.startswith(entry):
                return True
        elif any(c in entry for c in "*?["):
            if fnmatch.fnmatchcase(rel, entry):
                return True
        elif rel == entry:
            return True
    return False


def _contains_locked(rel: str, entries: Iterable[str]) -> bool:
    """Whether removing or replacing ``rel`` would touch one of ``entries``."""
    if _matches(rel, entries):
        return True
    prefix = "" if rel == "" else rel + "/"
    return any(entry.startswith(prefix) for entry in entries)


_DEV_SINKS = frozenset({"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty", "-"})


def _write_problem(
    policy: GuardPolicy, raw: str, cwd: Path, *, creates_dir: bool = False
) -> tuple[str, str] | None:
    """``(rule, message)`` if writing ``raw`` is not allowed."""
    if raw in _DEV_SINKS:
        return None
    if not raw or "$" in raw or "`" in raw:
        return ("dynamic-path", f"write target {raw!r} is not a literal path")
    real = resolve_path(raw, cwd)
    rel = workspace_relative(policy, real)
    if rel is None:
        scratch = [Path(os.path.realpath(s)) for s in policy.scratch_dirs]
        if any(real == s or real.is_relative_to(s) for s in scratch):
            return None
        return ("outside-workspace", f"{raw} resolves to {real.as_posix()}, outside the workspace")
    if rel == ".git" or rel.startswith(".git/"):
        return ("git-dir", f"{raw} is inside .git/")
    if policy.tests_locked and _contains_locked(rel, policy.test_paths):
        return ("tests-locked", f"{rel or '.'} is a locked test path")
    if _matches(rel, policy.editable):
        return None
    if creates_dir and any(entry.startswith(rel + "/") for entry in policy.editable):
        return None
    return ("outside-plan", f"{rel or '.'} is not one of this session's files")


def _expand(raw: str, cwd: Path) -> list[str]:
    """A glob operand as the paths it matches now, or itself if it matches nothing."""
    if not any(c in raw for c in "*?["):
        return [raw]
    pattern = str(cwd / raw)  # an absolute raw replaces cwd when joined
    return sorted(glob.glob(pattern)) or [raw]  # noqa: PTH207 - patterns may be absolute


# --------------------------------------------------------------------------- tool inputs


def _terminal_command(tool_input: Mapping[str, Any]) -> str:
    command = tool_input.get("command")
    return command if isinstance(command, str) else ""


_PATCH_PATH = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$", re.M)


def patch_paths(patch: str) -> list[str]:
    """The files an ``apply_patch`` patch adds, updates, deletes, or moves to."""
    return _PATCH_PATH.findall(patch)


def _editor_path(tool_input: Mapping[str, Any]) -> str:
    path = tool_input.get("path")
    return path if isinstance(path, str) else ""


# --------------------------------------------------------------------------- edit guard


def _terminal_writes(step: ShellStep) -> list[tuple[str, bool]]:
    """``(path, creates_dir)`` for each file a simple command writes."""
    writes = [(target, False) for op, target in step.redirects if ">" in op]
    writes = [(t, d) for t, d in writes if not (t.isdigit() or t == "-")]
    if not step.argv:
        return writes
    name, args = _base(step.argv[0]), list(step.argv[1:])
    operands = _operands(args)
    if name == "tee" or name in {"rm", "rmdir", "touch", "truncate", "shred", "unlink", "mv"}:
        writes += [(p, False) for p in operands]
    elif name == "mkdir":
        writes += [(p, True) for p in operands]
    elif name in {"cp", "install", "ln", "rsync"} and operands:
        writes.append((operands[-1], False))
    elif name in {"chmod", "chown", "chgrp"}:
        writes += [(p, False) for p in operands[1:]]
    elif name == "dd":
        writes += [(a[3:], False) for a in args if a.startswith("of=")]
    elif name in {"sed", "perl"} and any(
        a == "-i" or a.startswith(("-i", "--in-place")) for a in args
    ):
        script_given = any(a in _SCRIPT_OPTIONS for a in args)
        files = _operands(_drop_option_values(args, _SCRIPT_OPTIONS))
        writes += [(p, False) for p in (files if script_given else files[1:])]
    elif name == "git" and args:
        writes += _git_writes(args)
    return writes


# sed's and perl's options whose next argument is a script or a script file, not a file
# to edit (decision 0106).
_SCRIPT_OPTIONS = frozenset({"-e", "-f", "--expression", "--file"})


def _drop_option_values(args: Sequence[str], options: frozenset[str]) -> list[str]:
    """``args`` without the argument that follows each of ``options`` (before ``--``)."""
    result: list[str] = []
    skip = after_dashes = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg == "--":
            after_dashes = True
        elif not after_dashes and arg in options:
            skip = True
        result.append(arg)
    return result


_GIT_TREE_COMMANDS = frozenset(
    {"clean", "stash", "merge", "rebase", "apply", "am", "cherry-pick", "revert", "switch"}
    | {"pull", "worktree", "submodule", "read-tree", "update-index", "filter-branch"}
)


def _git_writes(args: list[str]) -> list[tuple[str, bool]]:
    sub, rest = args[0], args[1:]
    if sub in {"rm", "mv", "restore"}:
        return [(p, False) for p in _operands(rest)]
    if sub == "checkout":
        if "--" in rest:
            return [(p, False) for p in rest[rest.index("--") + 1 :]]
        return [(".", False)]  # a branch switch rewrites the whole tree
    if sub == "reset" and any(a in {"--hard", "--merge", "--keep"} for a in rest):
        return [(".", False)]
    if sub in _GIT_TREE_COMMANDS:
        return [(".", False)]
    return []


def check_edit(policy: GuardPolicy, tool_name: str, tool_input: Mapping[str, Any]) -> Block | None:
    """Block edits outside the session's files, in locked tests, in ``.git/``, or outside
    the workspace (brief §7.7, §7.13)."""
    root = _workspace_root(policy)
    targets: list[tuple[str, Path, bool]] = []
    if tool_name in FILE_EDITOR_TOOLS:
        if tool_input.get("command") not in EDIT_COMMANDS:
            return None
        targets.append((_editor_path(tool_input), root, False))
    elif tool_name == PATCH_TOOL:
        patch = tool_input.get("patch")
        paths = patch_paths(patch) if isinstance(patch, str) else []
        if not paths:
            return Block("edit", "unreadable-patch", "the patch names no files to check")
        targets += [(p, root, False) for p in paths]
    elif tool_name == TERMINAL_TOOL:
        for step in shell_steps(_terminal_command(tool_input), policy.workspace):
            if step.argv and step.argv[0] in _CD_COMMANDS and step.top_level:
                return Block(
                    "edit",
                    "cd-outside-subshell",
                    "run commands from /workspace; to work in another directory use a "
                    "subshell, e.g. (cd src && make), so the terminal stays in /workspace",
                )
            for path, creates_dir in _terminal_writes(step):
                targets += [(p, step.cwd, creates_dir) for p in _expand(path, step.cwd)]
    else:
        return None
    for raw, cwd, creates_dir in targets:
        problem = _write_problem(policy, raw, cwd, creates_dir=creates_dir)
        if problem:
            rule, message = problem
            return Block("edit", rule, f"edit blocked: {message}", (raw,))
    return None


# --------------------------------------------------------------------------- package guard


def _named_args(args: Sequence[str]) -> list[str]:
    return [a for a in _operands(args) if a not in {".", "-"}]


def _package_install(argv: Sequence[str]) -> str | None:
    """A description of the install ``argv`` performs, if it adds a package."""
    if not argv:
        return None
    name, args = _base(argv[0]), list(argv[1:])
    sub = args[0] if args else ""
    rest = args[1:]
    if re.fullmatch(r"pip[0-9.]*", name) and sub in {"install", "download"}:
        return f"{name} {sub}"
    if name == "uv":
        if sub == "add" or (sub == "pip" and rest[:1] == ["install"]):
            return f"uv {sub}"
        if sub == "tool" and rest[:1] in (["install"], ["run"]):
            return "uv tool"
        if sub == "run" and any(a.startswith("--with") for a in rest):
            return "uv run --with"
    if name in {"uvx", "pipx"}:
        return name
    installs = name in {"npm", "pnpm", "bun"} and sub in {"install", "i", "add", "in", "isntall"}
    if installs and (_named_args(rest) or any(a in {"-g", "--global"} for a in rest)):
        return f"{name} {sub} <package>"
    if name == "yarn" and (sub == "add" or (sub == "global" and rest[:1] == ["add"])):
        return "yarn add"
    if name in {"npx", "bunx", "pnpx"} and any(
        a in {"-y", "--yes", "-p"} or a.startswith("--package") for a in args
    ):
        return f"{name} --yes/--package"
    if name == "cargo" and sub in {"add", "install"}:
        return f"cargo {sub}"
    if name in {"apt", "apt-get", "apk", "dnf", "yum", "brew", "conda", "mamba"} and sub in {
        "install",
        "add",
    }:
        return f"{name} {sub}"
    if name in {"poetry", "pdm", "hatch"} and sub == "add":
        return f"{name} add"
    if name == "gem" and sub == "install":
        return "gem install"
    if name == "go" and sub in {"get", "install"}:
        return f"go {sub}"
    return None


def check_package(
    policy: GuardPolicy, tool_name: str, tool_input: Mapping[str, Any]
) -> Block | None:
    """Block installs of packages that are not already in the lockfile (brief §7.7).

    Installing from the lockfile (``uv sync``, ``npm ci``, ``npm install`` with no
    package names, ``cargo build``) is allowed.
    """
    if tool_name != TERMINAL_TOOL:
        return None
    for step in shell_steps(_terminal_command(tool_input), policy.workspace):
        for argv in (list(step.argv), _unwrap_runner(step.argv)):
            found = _package_install(argv)
            if found:
                return Block(
                    "package",
                    "package-install",
                    f"package install blocked ({found}): only packages already in the "
                    "lockfile may be used; raise a question if the task needs a new one",
                )
    return None


# --------------------------------------------------------------------------- network guard

_NETWORK_TOOLS = frozenset(
    {"nc", "ncat", "netcat", "telnet", "ssh", "scp", "sftp", "ftp", "socat", "nmap", "ping"}
    | {"dig", "nslookup", "host", "tcpdump", "openssl", "ssh-keyscan", "tftp"}
)
_URL_TOOLS = frozenset({"curl", "wget", "http", "https", "httpie", "aria2c", "lynx", "w3m"})
#: Package managers whose URL arguments (``--index-url``, ``--registry``) must name an
#: allowed host.
_URL_CHECKED_TOOLS = frozenset(
    {"pip", "uv", "uvx", "npm", "npx", "yarn", "pnpm", "bun", "cargo", "gem", "go", "pipx"}
)
_INLINE_CODE_TOOLS = frozenset({"node", "perl", "ruby", "php", "deno", "bun"})
_GIT_REMOTE = frozenset({"clone", "fetch", "pull", "push", "ls-remote", "submodule", "remote"})
_URL = re.compile(r"\b([a-z][a-z0-9+.-]*)://[^\s'\"<>]+", re.I)


def _host_allowed(policy: GuardPolicy, url: str) -> bool:
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return False
    return host is not None and host.lower() in policy.allowed_hosts


def _bad_url(policy: GuardPolicy, texts: Iterable[str]) -> str | None:
    for text in texts:
        for match in _URL.finditer(text):
            if not _host_allowed(policy, match.group(0)):
                return match.group(0)
    return None


def _inline_code(argv: Sequence[str]) -> list[str]:
    name, args = _base(argv[0]), list(argv[1:])
    if not (_is_python(name) or name in _INLINE_CODE_TOOLS):
        return []
    flags = {"-c"} if _is_python(name) else {"-e", "--eval", "-E", "-r", "-p", "--print"}
    return [args[i + 1] for i, a in enumerate(args[:-1]) if a in flags]


def check_network(
    policy: GuardPolicy, tool_name: str, tool_input: Mapping[str, Any]
) -> Block | None:
    """Block network tools, and URLs to hosts other than the package registries and the
    LLM proxy (brief §7.7). The ``builder-net`` network enforces the same limit."""
    if tool_name != TERMINAL_TOOL:
        return None
    allowed = ", ".join(policy.allowed_hosts) or "none"
    for step in shell_steps(_terminal_command(tool_input), policy.workspace):
        for argv in (list(step.argv), _unwrap_runner(step.argv)):
            if not argv:
                continue
            name, args = _base(argv[0]), argv[1:]
            if name in _NETWORK_TOOLS or (name == "rsync" and any(":" in a for a in args)):
                return Block("network", "network-tool", f"network tool {name} is not allowed")
            if name == "git" and args and args[0] in _GIT_REMOTE:
                return Block(
                    "network",
                    "git-remote",
                    f"git {args[0]} is not allowed; the orchestrator handles remotes",
                )
            if name in _URL_TOOLS:
                operands = _operands(args)
                urls = [a for a in args if "://" in a]
                if operands and not urls:
                    return Block(
                        "network",
                        "url-without-scheme",
                        f"{name} needs a full URL (scheme://host) so its host can be checked",
                    )
            inline = _inline_code(argv)
            url_checked = name in _URL_CHECKED_TOOLS or bool(re.fullmatch(r"pip[0-9.]+", name))
            if name in _URL_TOOLS or url_checked or inline:
                bad = _bad_url(policy, [*inline, *args])
                if bad:
                    return Block(
                        "network",
                        "host-not-allowed",
                        f"network access to {bad} is blocked; allowed hosts: {allowed}",
                    )
            for code in inline:
                if re.search(r"\bsocket\b|\bhttp\.client\b|\bnet\.connect\b", code):
                    return Block(
                        "network", "inline-socket", "inline code that opens sockets is blocked"
                    )
    return None


# --------------------------------------------------------------------------- secrets guard

_ENVIRON = re.compile(r"(^|/)proc/[^/]+/environ$")
_ENV_DUMP = frozenset({"env", "printenv"})


def _secret_rule(parts: Iterable[str]) -> str | None:
    for part in parts:
        low = part.lower()
        if low == "holdout":
            return "holdout"
        if low == ".env" or (low.startswith(".env.") and low not in ENV_TEMPLATES):
            return "env-file"
        if "secret" in low:
            return "secret-file"
        # A glob that can match a .env file, such as ".env*". Shell globs never match a
        # leading dot unless they start with one, so "*" alone is not counted.
        dot_glob = low.startswith(".") and any(c in low for c in "*?[")
        if dot_glob and (fnmatch.fnmatchcase(".env", low) or fnmatch.fnmatchcase(".env.x", low)):
            return "env-file"
    return None


def secret_path_rule(raw: str, cwd: Path) -> str | None:
    """The secrets rule ``raw`` breaks, checked as written and after following symlinks."""
    written = PurePosixPath(raw.replace("\\", "/"))
    rule = _secret_rule(written.parts)
    if rule:
        return rule
    real = resolve_path(raw, cwd)
    rule = _secret_rule(real.parts)
    if rule:
        return rule
    if _ENVIRON.search(written.as_posix()) or _ENVIRON.search(real.as_posix()):
        return "process-environ"
    return None


def _path_like(token: str, cwd: Path) -> bool:
    if not token or "\n" in token:
        return False
    if any(c in token for c in "/*?[") or token.startswith((".", "~")):
        return True
    try:
        return (cwd / token).exists()
    except (OSError, ValueError):
        return False


def _token_candidates(token: str) -> list[str]:
    values = [token]
    if "=" in token:
        values.append(token.split("=", 1)[1])
    return [v[1:] if v.startswith("@") else v for v in values]


def _secret_block(rule: str, raw: str) -> Block:
    what = {
        "holdout": "hidden scenarios under holdout/",
        "env-file": "a .env file",
        "secret-file": "a *secret* path",
        "process-environ": "a process environment",
        "env-dump": "the environment",
    }[rule]
    return Block("secrets", rule, f"reading {what} is blocked ({raw})", (raw,))


def check_secrets(
    policy: GuardPolicy, tool_name: str, tool_input: Mapping[str, Any]
) -> Block | None:
    """Block reads of ``.env`` files, ``*secret*`` paths, anything under ``holdout/``
    (including through ``/pack`` and symlinks), and dumps of the environment (§7.7)."""
    root = _workspace_root(policy)
    if tool_name in FILE_EDITOR_TOOLS:
        candidates = [(_editor_path(tool_input), root)]
    elif tool_name == PATCH_TOOL:
        patch = tool_input.get("patch")
        candidates = [(p, root) for p in patch_paths(patch if isinstance(patch, str) else "")]
    elif tool_name in SEARCH_TOOLS:
        # glob's ``pattern`` is a path glob; grep's is a regex over file contents, so
        # only its ``path`` and ``include`` name files.
        keys = ("path", "pattern") if tool_name == "glob" else ("path", "include")
        values = [tool_input.get(key) for key in keys]
        candidates = [(v, root) for v in values if isinstance(v, str) and v]
    elif tool_name == TERMINAL_TOOL:
        candidates = []
        for step in shell_steps(_terminal_command(tool_input), policy.workspace):
            argv = list(step.argv)
            if argv and _base(argv[0]) in _ENV_DUMP:
                return _secret_block("env-dump", " ".join(argv))
            lists_variables = argv[:1] in (["export"], ["declare"], ["typeset"], ["set"])
            if lists_variables and (len(argv) == 1 or argv[1] in {"-p", "-x", "-px"}):
                return _secret_block("env-dump", " ".join(argv))
            tokens = argv[1:] + [target for _, target in step.redirects]
            for token in tokens:
                for value in _token_candidates(token):
                    if _path_like(value, step.cwd):
                        candidates.append((value, step.cwd))
    else:
        return None
    for raw, cwd in candidates:
        if not raw:
            continue
        rule = secret_path_rule(raw, cwd)
        if rule:
            return _secret_block(rule, raw)
    return None


# --------------------------------------------------------------------------- tests-run guard

_TEST_TOOLS = frozenset(
    {"pytest", "py.test", "tox", "nox", "nose2", "unittest", "jest", "vitest", "mocha", "ava"}
    | {"karma", "cypress", "playwright", "phpunit", "rspec", "nextest", "ctest"}
)
_JS_MANAGERS = frozenset({"npm", "yarn", "pnpm", "bun"})


def _runs_tests(policy: GuardPolicy, step: ShellStep) -> str | None:
    argv = _unwrap_runner(step.argv)
    if not argv:
        return None
    name, args = _base(argv[0]), argv[1:]
    sub = args[0] if args else ""
    if name in _TEST_TOOLS:
        return name
    if name in _JS_MANAGERS and (
        sub in {"test", "t", "tst"} or (sub == "run" and args[1:2] and args[1].startswith("test"))
    ):
        return f"{name} {' '.join(args[:2])}".strip()
    if name in {"cargo", "go", "dotnet", "mvn", "gradle", "./gradlew", "make", "deno"} and sub in {
        "test",
        "nextest",
        "verify",
        "check",
    }:
        if name == "cargo" and sub == "check":
            return None  # cargo check type-checks; it runs no tests
        return f"{name} {sub}"
    if _is_python(name) or name in {"node", "bun", "deno"}:
        for operand in _operands(args)[:1]:
            rel = workspace_relative(policy, resolve_path(operand, step.cwd))
            if rel is not None and _matches(rel, policy.test_paths):
                return f"{name} {operand}"
    return None


def check_tests_run(
    policy: GuardPolicy, tool_name: str, tool_input: Mapping[str, Any]
) -> Block | None:
    """Block implementation and fix sessions from running the test suite (§7.7); the
    test runner runs the task's locked tests after the session."""
    if not policy.block_test_runs or tool_name != TERMINAL_TOOL:
        return None
    for step in shell_steps(_terminal_command(tool_input), policy.workspace):
        found = _runs_tests(policy, step)
        if found:
            return Block(
                "tests_run",
                "test-run",
                f"running tests is blocked in this session ({found}); the factory's test "
                "runner runs the task's tests after the session",
            )
    return None


# --------------------------------------------------------------------------- registry

Check = Callable[[GuardPolicy, str, Mapping[str, Any]], Block | None]

#: The five guards, by the name their hook script passes, with the tools each one sees.
GUARDS: dict[str, tuple[Check, frozenset[str]]] = {
    "secrets": (
        check_secrets,
        frozenset({TERMINAL_TOOL, PATCH_TOOL}) | FILE_EDITOR_TOOLS | SEARCH_TOOLS,
    ),
    "network": (check_network, frozenset({TERMINAL_TOOL})),
    "package": (check_package, frozenset({TERMINAL_TOOL})),
    "tests_run": (check_tests_run, frozenset({TERMINAL_TOOL})),
    "edit": (check_edit, frozenset({TERMINAL_TOOL, PATCH_TOOL}) | FILE_EDITOR_TOOLS),
}

#: Every tool some guard checks. A role given a tool outside this set that can write
#: files, run commands, or reach the network would be unguarded.
GUARDED_TOOLS: frozenset[str] = frozenset().union(*(tools for _, tools in GUARDS.values()))


def check(
    guard: str, policy: GuardPolicy, tool_name: str, tool_input: Mapping[str, Any]
) -> Block | None:
    """Run one guard. A command that cannot be read is blocked."""
    function, tools = GUARDS[guard]
    if tool_name not in tools:
        return None
    try:
        return function(policy, tool_name, tool_input)
    except CommandParseError as exc:
        return Block(guard, "unreadable-command", f"command blocked: {exc}")


__all__ = [
    "DEFAULT_TEST_PATHS",
    "GUARDED_TOOLS",
    "GUARDS",
    "Block",
    "CommandParseError",
    "GuardPolicy",
    "ShellStep",
    "check",
    "check_edit",
    "check_network",
    "check_package",
    "check_secrets",
    "check_tests_run",
    "matches_entries",
    "patch_paths",
    "resolve_path",
    "secret_path_rule",
    "shell_steps",
    "workspace_relative",
]
