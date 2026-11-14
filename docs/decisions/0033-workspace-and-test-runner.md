# 0033 · Workspace setup and the test runner; `container` mode stays out of the MVP

- Date: 2026-11-14
- Status: Accepted. Items 1 to 3 are the owner's (asked this session). The rest were made inside the task; **flag any that are wrong**.
- Brief sections: 6, 7.1, 7.13, 7.15
- Task: E1-S6-T1
- Builds on: decisions 0008 (local development first; this record settles its `container`-mode open point), 0011 (test IDs), 0030 (pack-specific settings in `factory.yaml`), 0031 (builder image)

## Owner's decisions

1. **Test and check commands come from `factory.yaml`, in a new `test_runner` section**, set per pack the way `bundles` is (decision 0030). The pack gives them only as prose. `test_command` must contain `{name}` or `{tag}`, and it runs **once per test ID**, so each ID gets its own pass or fail from the exit code, whatever the language. `checks` holds `lint`, `typecheck`, and `build`, all three required. The optional `tests_ran_regex` must match a passing test ID's output, so a filter that matches no test is a fail, not a false pass. `timeout_seconds` (default 900) applies per command, and `network` (default `none`) is the container's Docker network. Without the section, `run_task_tests` refuses to run. The §6 template in the brief and `factory.yaml.example` gain the section with `<placeholders>`.
2. **`app_repo` may be `owner/repo` (meaning `https://github.com/owner/repo.git`), any git URL (`scheme://…` or `git@…`), or an absolute local path.** Tests and dry runs can use a local bare repository. When the source has no commits (a fresh app repository), the clone gets one local empty commit on `app_default_branch`, so worktrees can branch from it. Nothing is pushed. Other values (the `<placeholder>` in the template, relative paths, `a/b/c`) are refused with a clear error.
3. **The MVP runs only in `host` mode.** `container` mode (the orchestrator itself inside Docker) stays unsupported until after the MVP, when the factory moves to Docker. `run_task_tests` refuses `runtime.orchestrator: container`. The reasons, for the later task: the orchestrator container would need the Docker engine socket, which amounts to root on the host, and the engine resolves bind-mount sources on the host, so every mount would need a mapping from the container's `workspace_root` to the host's. Confirm both in the Docker Desktop and Docker Engine docs for the versions in use when that task starts. Builder containers never get the socket in any mode (§9).

## Design (inside the task, flag if wrong)

4. **Test-name convention.** `{name}` is `ac_<number>__<slice>__`, with hyphens in the slice turned into underscores: `@AC-007:unit` → `ac_007__unit__`, `@AC-007` → `ac_007__`. A test written for `@AC-007:unit` must have a name that contains `ac_007__unit__`. Double underscores end each part, because AC numbers have no fixed width: `ac_7__` never matches `ac_70__…`, and `unit__` never matches `unit_io__`. As a substring filter (as in `cargo test <filter>` or `pytest -k`), `ac_007__` selects every slice of the AC. `{tag}` is the raw tag, for runners that select by tag. Both values are shell-quoted, and plain text replacement is used instead of `str.format`, so braces elsewhere in a command are left alone. **The E2 test writer must name tests this way.**
5. **Order and scope.** The checks run first in the order lint, typecheck, build, then the task's test IDs in Jira order, with duplicates removed. Everything runs even after a failure, so a baseline run records every failure. A task with no test IDs runs only the checks.
6. **One fresh container per command**, so each command gets its own exit code and timeout. It runs `docker run --rm --read-only --tmpfs /tmp:rw,exec,nosuid --tmpfs /home/builder:rw,exec,nosuid,uid=10001,gid=10001,mode=0700 --network <network> --user builder --workdir /workspace`, followed by the mounts, then `factory-builder sh -c <command>`. Two things were found by running the image:
   - A plain `--tmpfs /home/builder` is owned by root, and `touch $HOME/x` fails with `Permission denied`.
   - Docker's tmpfs is `noexec` by default. `/workspace` is already executable, so `exec` adds no new reach, and only setuid is turned off.

   `builder_image.UID`, `GID`, `HOME`, and `TMP` hold the values, and a unit test checks the uid against the Dockerfile. There is no `-e`, no `--env-file`, no secrets, and no socket. On timeout the container is removed with `docker rm -f <name>`, and the command counts as a fail.
7. **Mounts.** The story worktree is mounted read-write at `/workspace`, and the pack snapshot read-only at `/pack`. **No `/bundle`**: no session runs in a test container, so there is no bundle. That is within §7.13's "only three things". Mounts use `--mount type=bind,source=<pathlib host path>`, which takes Windows paths such as `D:\…` (spaces included) on Docker Desktop. A path containing `,` or `=` is refused, because those break `--mount`. `MSYS_NO_PATHCONV=1` is set for the docker CLI, in case it is run from Git Bash.
8. **Log and result.**
   - Log path: `config.logs_dir(run) / <story> / <task>.<label>.log`. `label` names the run within the task, such as `baseline` or `attempt-2`, and uses lower-case letters, digits, and hyphens.
   - Each command's script, full output, and result go into the log. The log is written atomically, and rerunning a label rewrites its log (§7.1).
   - `TestRunResult` gives pass or fail per test ID and per check, the log path relative to `workspace_root` (the form bundles use), the failures, and `to_json()` with plain values for run state and handoff records.
9. **Fingerprints.** Each failure's excerpt (its last 40 output lines, plus a timeout or "no test ran" reason) goes through a `Fingerprinter` (`Callable[[str], str]`, the §7.10 interface). The default, `stub_fingerprint`, is the SHA-256 of the stripped text. E2-S1-T1 passes the real normalizer, so no new file was made for the stub.
10. **Workspace steps are repeat-safe.** Each step builds under a `.partial` name and renames into place, removing any leftover `.partial` first.
    - `ensure_app_clone`: an existing clone must have the same `origin`. A folder that is not a clone is refused, never deleted.
    - `snapshot_pack`: the snapshot is `<workspace_root>/pack/<pack-sha>/build-input/`, mounted at `/pack`, which is the layout `spec_server_config()` and the bundles' `/pack/build-input/` paths expect. The pack SHA is the SHA-256 over every `build-input/` file's relative POSIX path and content hash, so it fits `runs.pack_sha` (64 characters). Only `build-input/` is copied, and the files are made read-only. A symbolic link anywhere in `build-input/` is refused, so it cannot pull `holdout/` into `/pack`. The snapshot is re-hashed before the rename, and an existing snapshot is skipped.
    - `create_worktree`: the branch is `story/<story-id>-<slug>`, where the slug is the lower-cased summary with runs of other characters as `-`, at most 40 characters (`story` if empty). It starts from `app_default_branch`, or the branch is reused if it exists. Stale worktree entries are pruned first. A worktree already on the branch is returned as it is. A worktree on another branch, a branch checked out elsewhere, or a folder in the way is refused.
    - The orchestrator's commits use `Software Factory <factory@localhost.invalid>`.

## Consequences

- **The builder image has no Rust toolchain** (Python 3.12 and Node.js 24 only, decision 0031), so the tldr pack's `cargo` commands cannot run in it yet. The owner must decide how a pack's toolchain gets into the image (a per-pack image or base, or a toolchain list in `factory.yaml`) before a Rust pack runs end to end. The smoke pack (E1-S6-T3) can use Python.
- **Dependency downloads.** With `network: none`, tests cannot fetch packages, and `HOME` is a fresh tmpfs for each command, so caches don't persist. A pack whose build downloads dependencies needs registry egress (open since decision 0031) or vendored dependencies.
- The local `factory.yaml` still has a placeholder `app_repo`. `ensure_app_clone` refuses it until the owner sets a real repository.
- Graph wiring (the baseline and test-run steps in the RPI chain) is E1-S6-T2.
