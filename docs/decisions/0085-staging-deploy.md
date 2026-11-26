# 0085 · Staging steps come from factory.yaml and run in containers; a digest command names the build

- Date: 2026-11-26
- Status: Accepted (the owner chose the three options marked below; Claude chose the details, flag if wrong)
- Task: E4-S1-T1 (staging deploy script runner)
- Brief sections: 3 (stage 7), 6, 7.1, 7.13, 9
- Changes: the plan's "parse staging deploy steps from `14-release-plan.md`"

## Context

The plan said to parse the staging steps from the pack's release plan. No pack has staging steps. The smoke pack's release plan is one line ("built as a wheel"). The tldr pack's `09-release-plan.md` is a checklist whose code blocks include `cargo publish` and a GitHub release. Neither may run at staging. Stage 6 also produces no image digest yet: it ends with a merge commit on the app clone.

The owner was asked three questions:

- Where do the steps come from? The owner chose **`factory.yaml`**, over a new required pack section or both.
- Where do they run? The owner chose **Docker containers**, over host subprocesses.
- What names the build? The owner chose **a configured digest command**, over the merge commit SHA.

## Decision

- New optional `factory.yaml` section `staging` (`StagingConfig`):
  - `digest_command` (required).
  - `steps`: at least one `{name, command}`. Names are lower-case, unique, and not `digest`.
  - `image` (default `factory-builder`), `timeout_seconds` (default 900, per step), `network` (default `none`).
  - `env`: a list of variable **names**.
  - The factory's own credential names are refused in `env`: the required and optional env vars, `GITHUB_TOKEN`, `ANTHROPIC_API_KEY`, `FACTORY_CONFIG`, and `FACTORY_TEST_DATABASE_URL`. This keeps §9's rule that only the proxy holds model keys. Claude's choice, flag if wrong.
- `deploy_to_staging(config, *, run_id, image_digest=None, commit=None, executor=, environ=, on_event=, now=)`:
  1. Checkout: `runs/<run>/staging/checkout/` is a **standalone clone** of the app clone (`worktree.checkout_commit`), detached at `app_default_branch`'s commit or at the given `commit`. Claude chose a clone over a worktree, because a worktree's `.git` file points at a host path that a container cannot follow, so `git rev-parse HEAD` would fail inside it.
  2. Digest: if `image_digest` is given, that value is used. Otherwise `digest_command` runs in a container, and the last non-empty output line is the digest. A failure, a timeout, or empty output raises `StagingError`, and no step runs.
  3. Idempotency: the digest is compared with `reports/staging/current.json`, the run's last successful deploy. If they match, nothing runs, the current record comes back with `reused=True`, and a `staging_skipped` event is sent.
  4. Deploy: the checkout is cleaned (`git clean -ffdx`), then each step runs in a fresh container. The container is the test runner's hardened `docker run`: read-only root, tmpfs, non-root `builder`, no Docker socket. It mounts only the checkout, read-write at `/workspace`, and uses `staging.network`. `ContainerCommand.env_names` becomes `--env NAME`, so Docker copies each value from its own environment and no value is ever on the command line. The first step that fails or times out halts the deploy, and the later steps are recorded as `skipped`.
  5. Records in `config.staging_dir(run)` = `runs/<run>/reports/staging/`:
     - `deploy-<n>.json` (`factory-staging-deploy/1`: commit, digest and its source, status `deployed`/`failed`, each step's result, exit code, seconds, and timeout flag).
     - `deploy-<n>.log`, scrubbed line by line of the factory's secrets and of the `staging.env` values.
     - `current.json` after a full pass only.
     - The events are `staging_deployed` and `staging_failed`.
     - `n` is one more than the highest saved record. A deploy cut off before its record was saved reruns under the same number.
- Records are per run, not per workspace: a new run deploys again even with the same digest. Claude's choice, flag if wrong.

## Effect

- The owner writes each pack's staging steps in `factory.yaml`. The pack format, the readiness check, and both packs are unchanged.
- The tldr pack's steps (for example `cargo build --release` and the smoke commands) need an image with the Rust toolchain. The default `factory-builder` image has only the factory's runtime and the app's Python test tools.
- E4-S1-T2 adds the check that each `staging.env` variable is set before a deploy (FT-07 → `STUCK-PERMISSION`) and the database connectivity check (FT-13). Until then, an unset variable reaches the container unset.
- Building an actual image and its digest is still nobody's job. A pack that deploys an image sets `digest_command` to print it, or a later task passes `image_digest`.
- On a Linux host, files the container's `builder` user (UID 10001) writes into the checkout may not be removable by the orchestrator's user. Docker Desktop on Windows has no such problem. Left until a Linux server runs the factory.
