"""Factory configuration: ``factory.yaml`` plus environment variables (brief §6).

Load with :func:`load_config` (explicit path) or :func:`get_config` (cached; path from the
``FACTORY_CONFIG`` env var, default ``factory.yaml``). Every problem in the file and the
environment is collected and raised together as one :class:`ConfigError`.

The factory never reads ``ANTHROPIC_API_KEY``: only the LLM proxy holds it (§7.17).
"""

from __future__ import annotations

import functools
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, model_validator

CONFIG_ENV_VAR = "FACTORY_CONFIG"
DEFAULT_CONFIG_PATH = Path("factory.yaml")

#: Every session role in brief §7.6, by its key in ``models.roles``.
ROLES: frozenset[str] = frozenset(
    {
        "test_writer",
        "test_reviewer",
        "researcher",
        "planner",
        "critic",
        "implementer",
        "code_reviewer",
        "fix",
        "diagnosis",
        "retro",
        "holdout_test_writer",
        "release_summarizer",
    }
)

#: Environment variables the orchestrator always needs.
REQUIRED_ENV_VARS: tuple[str, ...] = ("LLM_PROXY_URL", "LLM_PROXY_ADMIN_KEY", "DATABASE_URL")
#: Needed only when ``github.dry_run`` is false.
GITHUB_ENV_VAR = "GITHUB_TOKEN"
#: Read when set; the factory runs without them.
OPTIONAL_ENV_VARS: tuple[str, ...] = (
    "LANGFUSE_HOST",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
    "SENTRY_DSN",
    "NOTIFY_WEBHOOK_URL",
)


class ConfigError(Exception):
    """The configuration file or environment is invalid. The message lists every problem."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("Invalid factory configuration:\n" + "\n".join(f"- {p}" for p in problems))


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RuntimeConfig(_Section):
    orchestrator: Literal["host", "container"] = "host"


class JiraCustomFields(_Section):
    layer: str = Field(min_length=1)
    risk: str = Field(min_length=1)
    files: str = Field(min_length=1)
    ac_ids: str = Field(min_length=1)
    br_ids: str = Field(min_length=1)
    test_ids: str = Field(min_length=1)


class JiraConfig(_Section):
    mode: Literal["file"]
    recording_dir: Path
    project_key: str = Field(min_length=1)
    custom_fields: JiraCustomFields


#: ``limits.story_minutes`` when the key is left out (decision 0046).
STORY_MINUTES_DEFAULT = 120
#: ``limits.context_fraction`` and ``limits.context_restarts`` when left out (decision 0039).
CONTEXT_FRACTION_DEFAULT = 0.5
CONTEXT_RESTARTS_DEFAULT = 2
#: ``limits.test_rewrites`` when left out (decision 0143): rewrites of a story's rejected
#: tests before the next rejection escalates (was a fixed 1, build plan E3-S2-T2).
TEST_REWRITES_DEFAULT = 2


class LimitsConfig(_Section):
    attempts_per_check: int = Field(gt=0)
    stories_in_progress: int = Field(gt=0)
    #: Optional, on by default (decision 0046): left out means 120; ``null`` turns the
    #: story time limit off. Task times and the task-target warning are kept either way.
    story_minutes: int | None = Field(default=STORY_MINUTES_DEFAULT, gt=0)
    task_target_minutes: int = Field(gt=0)
    run_hours: float = Field(gt=0)
    budget_usd: float = Field(gt=0)
    budget_stop_ratio: float = Field(gt=0, le=1)
    task_budget_usd: float = Field(gt=0)
    stall_minutes: int = Field(gt=0)
    #: A session ends ``stopped`` (reason ``context_limit``) once one model call's prompt
    #: reaches this share of the model's context window; a fresh session runs the same
    #: step (decision 0039).
    context_fraction: float = Field(default=CONTEXT_FRACTION_DEFAULT, gt=0, le=1)
    #: Context restarts allowed per step; the next one escalates with ``STUCK-LIMIT``.
    #: They do not use up ``attempts_per_check``. ``null`` = no cap (decision 0110): the
    #: step restarts, with the stopped session's summary, until it is done; the task
    #: budget, the story clock, and the stall watchdog still bound it.
    context_restarts: int | None = Field(default=CONTEXT_RESTARTS_DEFAULT, ge=0)
    #: Stage 4: how many times a story's rejected tests are written again; the next
    #: rejection escalates ``STUCK-RETRY-LIMIT`` (decision 0143).
    test_rewrites: int = Field(default=TEST_REWRITES_DEFAULT, ge=0)


class Prices(_Section):
    """USD per million tokens."""

    input: float = Field(ge=0)
    output: float = Field(ge=0)


class ModelTier(_Section):
    model: str = Field(min_length=1)
    effort: str = Field(min_length=1)
    max_turns: int = Field(gt=0)
    price_per_mtok: Prices


class ModelsConfig(_Section):
    tiers: dict[str, ModelTier] = Field(min_length=1)
    roles: dict[str, str]
    implementer_replan_tier: str

    @model_validator(mode="after")
    def _check_roles(self) -> ModelsConfig:
        problems: list[str] = []
        missing = sorted(ROLES - self.roles.keys())
        unknown = sorted(self.roles.keys() - ROLES)
        if missing:
            problems.append(f"roles missing: {', '.join(missing)}")
        if unknown:
            problems.append(f"unknown roles: {', '.join(unknown)}")
        for role, tier in sorted(self.roles.items()):
            if tier not in self.tiers:
                problems.append(f"role {role!r} maps to unknown tier {tier!r}")
        if self.implementer_replan_tier not in self.tiers:
            problems.append(
                f"implementer_replan_tier {self.implementer_replan_tier!r} is not a tier"
            )
        if problems:
            raise ValueError("; ".join(problems))
        return self


class PlanChecksConfig(_Section):
    allowed_root_files: list[str] = Field(default_factory=list)


class CritiqueConfig(_Section):
    high_risk_paths: list[str] = Field(default_factory=list)


def _check_pack_file(value: str, what: str) -> str:
    """A file name relative to the pack's ``build-input/``, with ``/`` separators."""
    parts = value.split("/")
    if (
        not value
        or value != value.strip()
        or "\\" in value
        or value.startswith("/")
        or ":" in parts[0]
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise ValueError(f"{what} {value!r} must be a file relative to build-input/")
    return value


class BundlesConfig(_Section):
    """Which pack text goes into context bundles (§7.5, decision 0030).

    ``design_docs`` are files (relative to ``build-input/``) whose sections are quoted in a
    task's base bundle when they name one of the task's files or linked IDs.
    ``engineering_rules`` are ``"<file>#<heading>"`` sections quoted in critique bundles.
    """

    design_docs: list[str] = Field(default_factory=list)
    engineering_rules: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_entries(self) -> BundlesConfig:
        for doc in self.design_docs:
            _check_pack_file(doc, "bundles.design_docs entry")
        for rule in self.engineering_rules:
            file, sep, heading = rule.partition("#")
            if not sep or not heading.strip():
                raise ValueError(
                    f"bundles.engineering_rules entry {rule!r} must be '<file>#<heading>'"
                )
            _check_pack_file(file, "bundles.engineering_rules file")
        return self

    def rule_sections(self) -> list[tuple[str, str]]:
        """``engineering_rules`` as ``(file, heading)`` pairs, in order."""
        pairs = []
        for rule in self.engineering_rules:
            file, _, heading = rule.partition("#")
            pairs.append((file, heading))
        return pairs


class LlmProxyConfig(_Section):
    url_for_containers: str = Field(min_length=1)
    session_key_ttl_minutes: int = Field(gt=0)


#: Registry hosts builder sessions may reach by default: PyPI, npm, and crates.io.
DEFAULT_PACKAGE_REGISTRIES: tuple[str, ...] = (
    "pypi.org",
    "files.pythonhosted.org",
    "registry.npmjs.org",
    "crates.io",
    "index.crates.io",
    "static.crates.io",
)


class GuardsConfig(_Section):
    """Builder-container guards (§7.7, decision 0032).

    ``package_registries`` are the hostnames, besides the LLM proxy, that the network
    guard lets commands reach. The ``builder-net`` network must route to them too.
    """

    package_registries: list[str] = Field(default_factory=lambda: list(DEFAULT_PACKAGE_REGISTRIES))

    @model_validator(mode="after")
    def _check_hosts(self) -> GuardsConfig:
        for host in self.package_registries:
            if not host or host != host.strip().lower() or "/" in host or ":" in host:
                raise ValueError(
                    f"guards.package_registries entry {host!r} must be a lower-case hostname "
                    "with no scheme, port, or path"
                )
        return self


#: One git ignore pattern: not blank, not a comment, not a negation, one line.
_EXCLUDE_LINE = re.compile(r"[^\s#!][^\n\r]*")


class BuilderConfig(_Section):
    """The image agent sessions and test runs use, and what git ignores (decision 0092).

    ``image`` is the builder image tag: ``factory-builder`` (Python only) or a pack image
    built on it, such as ``factory-builder-rust``. ``git_exclude`` lines go into the app
    clone's ``.git/info/exclude``, shared by every story worktree, so build output such as
    ``target/`` is never a changed file and never committed, without changing a file in
    the app repository.
    """

    image: str = Field(default="factory-builder", min_length=1)
    git_exclude: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_exclude(self) -> BuilderConfig:
        bad = [line for line in self.git_exclude if not _EXCLUDE_LINE.fullmatch(line)]
        if bad:
            raise ValueError(
                f"builder.git_exclude: each entry must be one git ignore pattern: {bad}"
            )
        return self


#: Placeholders that select the test ID in a ``test_runner.test_command`` (decision 0033).
#: The command may also use ``{files}``, the test files holding the tag (decision 0084).
TEST_COMMAND_PLACEHOLDERS: tuple[str, ...] = ("{name}", "{tag}")


class TestRunnerChecks(_Section):
    """The three check commands the test runner runs for every task (§7.8 ``checks``)."""

    lint: str = Field(min_length=1)
    typecheck: str = Field(min_length=1)
    build: str = Field(min_length=1)


class TestRunnerConfig(_Section):
    """How the test runner runs a task's locked tests and checks (§7.15, decision 0033).

    ``test_command`` runs once per test ID in the builder container under ``sh -c``, with
    ``{name}`` (``@AC-007:unit`` → ``ac_007__unit__``) or ``{tag}`` (``@AC-007:unit``)
    replaced by the shell-quoted value. ``{files}`` becomes the test files that hold the
    test ID's tag, so other test modules are not collected (decision 0084). A test ID
    passes when the command exits 0 and, if ``tests_ran_regex`` is set, the output matches
    it (so a filter matching no test fails).
    """

    __test__ = False  # not a pytest test class

    test_command: str = Field(min_length=1)
    tests_ran_regex: str | None = None
    checks: TestRunnerChecks
    timeout_seconds: int = Field(default=900, gt=0)
    network: str = Field(default="none", min_length=1)
    #: Decision 0094: formats a stage-4 round's test files before they are committed and
    #: locked (e.g. ``rustfmt --edition 2021 {files}``). Must contain ``{files}``.
    format_tests: str | None = Field(default=None, min_length=1)
    #: Decision 0100: formats an implementer or fix session's changed code before the
    #: commit (e.g. ``rustfmt --edition 2021 {files}``). Must contain ``{files}``.
    format_code: str | None = Field(default=None, min_length=1)
    #: Which files the two formatters get (path or file-name globs, e.g. ``["*.rs"]``).
    format_globs: list[str] = Field(default_factory=lambda: ["*"], min_length=1)
    #: Decision 0129: the whole test suite, run once on the story's ``HEAD`` at the merge
    #: gate (e.g. ``cargo test --all-targets``), so a test that fails only next to the
    #: others is caught before the push. ``None`` = no suite run.
    suite_command: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _check_command(self) -> TestRunnerConfig:
        for key in ("format_tests", "format_code"):
            value = getattr(self, key)
            if value is not None and "{files}" not in value:
                raise ValueError(f"test_runner.{key} must contain {{files}}")
        if not any(p in self.test_command for p in TEST_COMMAND_PLACEHOLDERS):
            raise ValueError(
                "test_runner.test_command must contain {name} or {tag}, "
                "so it runs only the selected test ID"
            )
        if self.tests_ran_regex is not None:
            try:
                re.compile(self.tests_ran_regex)
            except re.error as exc:
                raise ValueError(
                    f"test_runner.tests_ran_regex is not a valid regex: {exc}"
                ) from exc
        return self


#: The factory's own credentials; a staging container never gets them (§9, decision 0085).
FACTORY_ENV_VARS: frozenset[str] = frozenset(
    {
        *REQUIRED_ENV_VARS,
        GITHUB_ENV_VAR,
        *OPTIONAL_ENV_VARS,
        "ANTHROPIC_API_KEY",
        "FACTORY_CONFIG",
        "FACTORY_TEST_DATABASE_URL",
    }
)
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class StagingStep(_Section):
    """One staging step or health check: a name (``migrate``) and its ``sh -c`` command."""

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    command: str = Field(min_length=1)


class StagingServe(_Section):
    """The long-running staging service the factory starts after the steps (decision 0092).

    One detached container named ``name`` (also its host name on ``staging.network``) of
    ``image`` (default ``staging.image``) runs ``command`` under ``sh -c`` with the staging
    checkout mounted read-only at ``/workspace``. ``ready_command`` then runs like a health
    check, in a one-off container on the same network, retried ``staging.health_retries``
    times; a service that never gets ready fails the deploy.
    """

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    command: str = Field(min_length=1)
    ready_command: str = Field(min_length=1)
    image: str | None = Field(default=None, min_length=1)


class StagingConfig(_Section):
    """How the factory deploys the merged app to staging (stage 7, decision 0085).

    The steps come from ``factory.yaml``, not the pack: a pack's release plan is prose,
    and its commands include publishing ones that must never run at staging. Each step
    and ``digest_command`` run in a fresh container of ``image`` on the staging checkout.
    ``digest_command``'s last output line names the build; a deploy whose digest matches
    the last successful one is skipped. ``env`` lists variable *names*; their values are
    passed from the orchestrator's environment and never written to a file or argument.
    Every name must be set (and not empty) before a deploy starts (decision 0086).

    ``health`` checks (decision 0086) run before the steps, each in its own container like
    a step: a staging database or service the deploy needs. A check that fails is tried
    again up to ``health_retries`` more times, ``health_retry_seconds`` apart; one still
    failing stops the deploy with ``STUCK-PERMISSION`` (§7.10).
    """

    digest_command: str = Field(min_length=1)
    steps: list[StagingStep] = Field(min_length=1)
    image: str = Field(default="factory-builder", min_length=1)
    timeout_seconds: int = Field(default=900, gt=0)
    network: str = Field(default="none", min_length=1)
    env: list[str] = Field(default_factory=list)
    health: list[StagingStep] = Field(default_factory=list)
    health_retries: int = Field(default=3, ge=0, le=20)
    health_retry_seconds: float = Field(default=10.0, ge=0, le=600)
    serve: StagingServe | None = None

    @model_validator(mode="after")
    def _check(self) -> StagingConfig:
        names = [step.name for step in self.steps]
        duplicates = sorted({n for n in names if names.count(n) > 1})
        if duplicates:
            raise ValueError(f"staging.steps: duplicate step names {duplicates}")
        checks = [check.name for check in self.health]
        duplicates = sorted({n for n in checks if checks.count(n) > 1})
        if duplicates:
            raise ValueError(f"staging.health: duplicate check names {duplicates}")
        if "digest" in names:
            raise ValueError("staging.steps: 'digest' is reserved for digest_command")
        reserved = sorted({"serve", "ready"} & set(names))
        if reserved:
            raise ValueError(f"staging.steps: {reserved} are reserved for staging.serve")
        if self.serve is not None and self.network == "none":
            raise ValueError("staging.serve needs a staging.network the tests can reach")
        bad = [n for n in self.env if not _ENV_NAME.fullmatch(n)]
        if bad:
            raise ValueError(f"staging.env: not environment variable names: {bad}")
        own = sorted(n for n in self.env if n.upper() in FACTORY_ENV_VARS)
        if own:
            raise ValueError(
                f"staging.env: the factory's own credentials never go to staging: {own}"
            )
        return self


class VerifierConfig(_Section):
    """What the isolated holdout test writer reads besides ``holdout/`` (decision 0087).

    ``api_contract`` lists pack files (relative to ``build-input/``) or ``"<file>#<heading>"``
    sections. The orchestrator copies their exact text into ``verifier/<run-id>/api-contract/``
    (mounted at ``/api-contract``), next to ``acceptance-criteria.json``, the pack's AC IDs
    and their text, so the writer can map each hidden scenario to real ACs.

    Running those tests (E4-S2-T2, decision 0088): ``staging_url`` is the deployed app's
    address, handed to the tests as ``STAGING_URL`` (unset = ``STUCK-PERMISSION`` before
    any test runs); ``network`` is the Docker network the test container joins (left out
    = ``staging.network``; never ``builder-net``, which reaches only the LLM proxy);
    ``timeout_seconds`` bounds one test run.

    ``staging_notes`` (decision 0092) is the factory's own text on how the tests reach the
    deployed app (for a CLI: where to download the binary). It is not pack text; it goes
    into the contract as :data:`~factory.release.verifier.STAGING_NOTES_FILE`.
    """

    api_contract: list[str] = Field(default_factory=list)
    staging_notes: str | None = Field(default=None, min_length=1)
    staging_url: str | None = Field(default=None, min_length=1)
    network: str | None = Field(default=None, min_length=1)
    timeout_seconds: int = Field(default=900, gt=0)

    @model_validator(mode="after")
    def _check_entries(self) -> VerifierConfig:
        if self.network == "builder-net":
            raise ValueError(
                "verifier.network: builder-net reaches only the LLM proxy, not staging"
            )
        if self.staging_url is not None and any(c.isspace() for c in self.staging_url):
            raise ValueError("verifier.staging_url must not contain whitespace")
        for entry in self.api_contract:
            file, sep, heading = entry.partition("#")
            if sep and not heading.strip():
                raise ValueError(f"verifier.api_contract entry {entry!r} has an empty heading")
            _check_pack_file(file, "verifier.api_contract file")
        return self

    def entries(self) -> list[tuple[str, str | None]]:
        """``api_contract`` as ``(file, heading or None)`` pairs, in order."""
        pairs: list[tuple[str, str | None]] = []
        for entry in self.api_contract:
            file, sep, heading = entry.partition("#")
            pairs.append((file, heading if sep else None))
        return pairs


class EscalationConfig(_Section):
    owner: str = Field(min_length=1)
    release_approver: str = Field(min_length=1)
    poll_seconds: int = Field(gt=0)
    reminder_hours: float = Field(gt=0)  # fractions allowed (decision 0013)


class GithubConfig(_Section):
    dry_run: bool


class EnvConfig(_Section):
    """Values from environment variables. Secrets are ``SecretStr`` so they never print."""

    llm_proxy_url: str
    llm_proxy_admin_key: SecretStr
    database_url: SecretStr
    github_token: SecretStr | None = None
    langfuse_host: str | None = None
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    sentry_dsn: SecretStr | None = None
    notify_webhook_url: SecretStr | None = None


class FactoryConfig(_Section):
    pack_path: Path
    app_repo: str = Field(min_length=1)
    source_repo: str | None = None
    app_default_branch: str = Field(min_length=1)
    workspace_root: Path = Path(".factory-workspace")
    runtime: RuntimeConfig = Field(default_factory=RuntimeConfig)
    jira: JiraConfig
    limits: LimitsConfig
    models: ModelsConfig
    plan_checks: PlanChecksConfig = Field(default_factory=PlanChecksConfig)
    critique: CritiqueConfig = Field(default_factory=CritiqueConfig)
    bundles: BundlesConfig = Field(default_factory=BundlesConfig)
    llm_proxy: LlmProxyConfig
    guards: GuardsConfig = Field(default_factory=GuardsConfig)
    builder: BuilderConfig = Field(default_factory=BuilderConfig)
    test_runner: TestRunnerConfig | None = None
    staging: StagingConfig | None = None
    verifier: VerifierConfig = Field(default_factory=VerifierConfig)
    escalation: EscalationConfig
    github: GithubConfig
    env: EnvConfig

    # --- models (§7.16) -------------------------------------------------------------

    def model_for(self, role: str, replan: bool = False) -> ModelTier:
        """The tier a role runs on. ``replan=True`` moves ``implementer`` to the re-plan tier."""
        if role not in self.models.roles:
            raise ConfigError([f"unknown role {role!r}"])
        if replan and role == "implementer":
            return self.models.tiers[self.models.implementer_replan_tier]
        return self.models.tiers[self.models.roles[role]]

    # --- workspace paths (§7.13) ----------------------------------------------------

    def app_dir(self) -> Path:
        """The orchestrator's main clone of ``app_repo``."""
        return self.workspace_root / "app"

    def pack_snapshot_dir(self, pack_sha: str) -> Path:
        """The read-only snapshot of a pack's ``build-input/``; mounted at ``/pack``."""
        return self.workspace_root / "pack" / _segment(pack_sha)

    def runs_dir(self, run_id: str) -> Path:
        return self.workspace_root / "runs" / _segment(run_id)

    def logs_dir(self, run_id: str) -> Path:
        return self.runs_dir(run_id) / "logs"

    def worktrees_dir(self, run_id: str) -> Path:
        return self.workspace_root / "worktrees" / _segment(run_id)

    def bundles_dir(self, run_id: str, story_id: str) -> Path:
        return self.runs_dir(run_id) / "bundles" / _segment(story_id)

    def rpi_dir(self, run_id: str, story_id: str, task_id: str) -> Path:
        return self.runs_dir(run_id) / "rpi" / _segment(story_id) / _segment(task_id)

    def story_tests_dir(self, run_id: str, story_id: str) -> Path:
        """A story's stage-4 files: test-writer sessions and results (decision 0061)."""
        return self.runs_dir(run_id) / "tests" / _segment(story_id)

    def code_review_dir(self, run_id: str, story_id: str) -> Path:
        """A story's code-review files: reviewer sessions and rounds (decision 0068)."""
        return self.runs_dir(run_id) / "review" / _segment(story_id)

    def jira_dir(self, run_id: str) -> Path:
        return self.runs_dir(run_id) / "jira"

    def reports_dir(self, run_id: str) -> Path:
        return self.runs_dir(run_id) / "reports"

    def staging_dir(self, run_id: str) -> Path:
        """A run's staging deploy records and logs (§7.13, decision 0085)."""
        return self.reports_dir(run_id) / "staging"

    def holdout_dir(self) -> Path:
        return self.workspace_root / "holdout"

    def holdout_snapshot_dir(self, pack_sha: str) -> Path:
        """The run's hidden-scenario snapshot; mounted at ``/holdout`` in the verifier only."""
        return self.holdout_dir() / _segment(pack_sha)

    def verifier_dir(self, run_id: str) -> Path:
        return self.workspace_root / "verifier" / _segment(run_id)


def _segment(value: str) -> str:
    """Reject IDs that could escape their folder when used as a path segment."""
    if not value or value in {".", ".."} or "/" in value or "\\" in value or "\0" in value:
        raise ValueError(f"not a safe path segment: {value!r}")
    return value


def _read_env(environ: Mapping[str, str], github_dry_run: bool) -> tuple[dict[str, str], list[str]]:
    problems: list[str] = []
    values: dict[str, str] = {}
    required = list(REQUIRED_ENV_VARS)
    if not github_dry_run:
        required.append(GITHUB_ENV_VAR)
    for name in required:
        value = environ.get(name, "").strip()
        if value:
            values[name.lower()] = value
        else:
            problems.append(f"environment variable {name} is not set")
    optional = [*OPTIONAL_ENV_VARS] + ([GITHUB_ENV_VAR] if github_dry_run else [])
    for name in optional:
        value = environ.get(name, "").strip()
        if value:
            values[name.lower()] = value
    return values, problems


def _format_validation_error(error: ValidationError) -> list[str]:
    problems = []
    for item in error.errors():
        location = ".".join(str(part) for part in item["loc"]) or "<root>"
        problems.append(f"{location}: {item['msg']}")
    return problems


def _resolve(base: Path, path: Path) -> Path:
    return path if path.is_absolute() else (base / path).resolve()


def load_config(path: Path | str, environ: Mapping[str, str] | None = None) -> FactoryConfig:
    """Load and validate ``factory.yaml`` at ``path`` with the given environment.

    Relative paths in the file (``workspace_root``, ``pack_path``, ``jira.recording_dir``)
    are resolved against the config file's folder.
    """
    environ = os.environ if environ is None else environ
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError([f"cannot read config file {path}: {exc}"]) from exc
    try:
        data: Any = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError([f"{path} is not valid YAML: {exc}"]) from exc
    if not isinstance(data, dict):
        raise ConfigError([f"{path} must contain a YAML mapping at the top level"])

    problems: list[str] = []
    if "env" in data:
        problems.append("env: secrets and env values belong in environment variables, not the file")
    github = data.get("github")
    dry_run = not (isinstance(github, dict) and github.get("dry_run") is False)
    env_values, env_problems = _read_env(environ, github_dry_run=dry_run)
    problems.extend(env_problems)

    try:
        config = FactoryConfig.model_validate({**data, "env": env_values})
    except ValidationError as exc:
        # Env problems are already reported by name; skip pydantic's duplicate "env.*" errors.
        problems.extend(p for p in _format_validation_error(exc) if not p.startswith("env."))
        raise ConfigError(problems) from exc
    if problems:
        raise ConfigError(problems)

    base = path.resolve().parent
    jira = config.jira.model_copy(
        update={"recording_dir": _resolve(base, config.jira.recording_dir)}
    )
    return config.model_copy(
        update={
            "workspace_root": _resolve(base, config.workspace_root),
            "pack_path": _resolve(base, config.pack_path),
            "jira": jira,
        }
    )


@functools.cache
def get_config() -> FactoryConfig:
    """The process-wide config, loaded once. Tests call ``get_config.cache_clear()``."""
    return load_config(Path(os.environ.get(CONFIG_ENV_VAR, str(DEFAULT_CONFIG_PATH))))
