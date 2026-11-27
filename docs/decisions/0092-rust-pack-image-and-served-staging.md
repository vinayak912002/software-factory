# 0092 · The Rust pack image, a served staging binary, and FT-01's limits

- Date: 2026-11-27
- Status: Accepted (the owner chose the staging shape, the pages source, the budget, the tiers, the image, the crates, and the staging network; Claude chose the details, flag if wrong)
- Task: E4-S4-T2
- Brief sections: 7.7, 7.9, 7.13, 7.16
- Changes: a new image (`containers/builder-rust/`), new `factory.yaml` keys (`builder`, `staging.serve`, `verifier.staging_notes`), a new Docker network (`staging-net`). No change to the pack, the brief, or an earlier decision.

## Context

FT-01 on the input pack is a real-agent build of the tldr Rust client (10 stories, 21 tasks, 49 ACs). Four things were missing:

- **No Rust toolchain.** The builder image has Python and Node only (decision 0033 left the toolchain to the owner).
- **No crates.** `builder-net` is internal (it reaches only the LLM proxy), and test runs use `--network none`, so `clap`, `reqwest`, and the others could never be fetched.
- **A CLI behind `STAGING_URL`.** The hidden-scenario runner (decision 0088) gives the tests only `STAGING_URL`. The tldr app is a command-line binary, and staging steps are one-shot containers, so nothing serves it.
- **Limits.** The local config had no `staging` or `verifier` section for this pack, and no budget was set for the run.

The owner was asked and chose:

1. **Staging shape:** binary download. Staging serves the built binary, and the tests download and run it in the verifier container (over a command service).
2. **Pages source:** the real tldr pages online (over a local pages mock).
3. **Budget:** a 5 USD cap for the run.
4. **Tiers:** all on Haiku 5.5 (decision 0083 unchanged).
5. **Toolchain:** a pack image built on `factory-builder`, selected by a new `builder.image` key (over Rust in the base image).
6. **Crates:** pre-baked into that image. The pack's dependency set is vendored at build time, and Cargo runs offline (over an egress route to crates.io).
7. **Staging network:** a non-internal `staging-net`, with a detached staging container serving the binary. The hidden-scenario run joins it.

## Decision

### The Rust pack image (`containers/builder-rust/`)

- `FROM factory-builder`. Rust 1.90.0 (minimal profile, clippy, rustfmt, `x86_64-unknown-linux-musl`) is installed as root under `/opt/rust`, read-only to `builder`. Its binaries are linked into `/usr/local/bin`, so they are on `PATH` in sessions and in test runs (`TEST_RUN_PATH`) with no rustup or `RUSTUP_HOME`.
- Build tools: gcc, libc6-dev, pkg-config, libssl-dev (reqwest's default native-tls), and musl-tools.
- Crates: `cargo vendor` of `deps/Cargo.toml` into `/opt/cargo-vendor`. `/.cargo/config.toml` replaces crates-io with that copy and sets `net.offline = true`. Cargo reads it for every project under `/`, so the worktree and the staging checkout both build offline. `CARGO_HOME` stays the tmpfs home, so Cargo's own caches are writable.
- `deps/Cargo.toml` is the dependency list from the pack's `06-technical-design.md`, plus `ctrlc` (the same file's module layout names it for `main.rs`) and reqwest's `rustls-tls` feature. *Claude: these two additions are mine. A crate outside the set fails to build, so changing the set means rebuilding the image. Flag if wrong.*
- The image build proves the set: as `builder`, a copy runs `cargo check --all-targets` offline.
- Build: `docker build -t factory-builder-rust containers/builder-rust/`, after the builder image.

### `builder` config

- `builder.image` (default `factory-builder`) is the image of every `BuilderContainerExecutor` session (when no `image=` is passed) and of every test run.
- `builder.git_exclude` lines go into the app clone's `.git/info/exclude` (`worktree.write_git_exclude`, called by `ensure_app_clone`, repeat-safe). The file is in the clone's common git folder, so every story worktree ignores `target/`. Cargo output is then never a changed file: it is not out of plan, not in a record, and not committed. Nothing in the app repository changes, and `reset_to`'s `git clean -fd` keeps the ignored build cache.

### `staging.serve`

- Config: `{name, command, ready_command, image?}`. `name` is the container name and the host name on `staging.network`. `image` defaults to `staging.image`.
- A serve section needs a `staging.network` other than `none`. `serve` and `ready` are reserved step names.
- `deploy_to_staging` changes as follows:
  - It removes the service before it cleans the checkout.
  - After every step passes, it starts the service (`ServiceRunner.start`, default `DockerServices`). That is `docker_run_args` with `-d`: read-only root, non-root, the checkout read-only at `/workspace`, `staging.env` passed by name.
  - It runs `ready_command` like a health check (`health_retries`), and records both as steps `serve` and `ready`.
  - If the service never gets ready, the deploy is `failed` and the container is removed.
  - On a reused deploy whose service is gone (an engine restart), it starts the service again, or raises `StagingError`.
- `stop_staging_service(config)` removes the service at the run's end, with event `staging_service_stopped`.

### The verifier

- `verifier.staging_notes` is the operator's text on how tests reach the app. It goes into the API contract as `staging.md` under a header saying it is not spec text. For tldr: download `$STAGING_URL/tldr`, then `chmod` and run it with `subprocess`, with a temporary cache.
- The hidden-scenario container's `/tmp` and home are tmpfs `rw,exec,nosuid`, as in the builder. Docker's tmpfs default is `noexec`, and a downloaded binary got `Permission denied`.
- *Claude: the scenario container now runs app code it downloaded. It is still the verifier user, with a read-only root, no capabilities, and three mounts, on `staging-net`. Flag if wrong.*

### The tldr run's config (local `factory.yaml`, git-ignored)

- `builder.image: factory-builder-rust`, `git_exclude: [target/]`.
- Staging:
  - steps `cargo build --release` and `./target/release/tldr --version`, on `staging-net`;
  - `serve` is `python3 -m http.server 8000` over `target/release`, as `tldr-staging`;
  - `verifier.staging_url: http://tldr-staging:8000`.
- *Claude: staging uses the glibc release build. The musl build needs OpenSSL for musl (reqwest's native-tls), and the verifier image has the same Debian base and libssl. The static musl targets of `09-release-plan.md` belong to production (E4-S5). Flag if wrong.*
- *Claude: `verifier.api_contract` is `02-business-rules.md`, `04-source-codebase.md#main() dispatch`, `05-equivalence-criteria.md#Allowed deviations`, and `06-technical-design.md#Module layout`. Flag if wrong.*
- *Claude: lint is `cargo clippy --all-targets -- -D warnings -A non_snake_case`. rustc flags the factory's test names (`ac_001__unit__…`, decision 0033) as not snake case, so every task's lint would fail. Every other warning still fails. Flag if wrong.*
- **Budget:** `limits.budget_usd` stays 150. The pack's `10-autonomy-policy.md` sets 150, and readiness reports any other value as `STUCK-CONFLICT`, so a 5 in the config would stop the run at stage 1. The owner's 5 USD cap is the FT-01 test's: `FACTORY_FT01_SPEND_CAP_USD` (default 5), checked before every session against this run's `costs` rows. A session-count backstop is 600.
- **Story time:** `limits.story_minutes: 240` (was 120), the owner's choice for this run. The pack does not fix it, and a three-task Rust story with cold builds may need more than two hours of factory time.
- `staging-net`: `docker network create staging-net`, not internal. `builder-net` is unchanged.

## Consequences

- A Rust pack needs three images built in order: builder, Rust pack, verifier.
- Agents can use only the vendored crates. That is the pack's own list, so plans that follow the design build.
