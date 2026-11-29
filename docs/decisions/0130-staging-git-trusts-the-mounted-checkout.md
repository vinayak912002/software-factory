# 0130 · Staging's digest command trusts the mounted checkout

- Date: 2026-11-29
- Status: Accepted (owner).
- Task: E4-S4-T2
- Brief sections: 7.14
- Changes:
  - `factory.yaml` (local) and `factory.yaml.example`: `staging.digest_command` is `git -c safe.directory=/workspace rev-parse HEAD`.

## Context

FT-01 run 8 (`698bb84e-…`) merged its tenth story (TLDR-32, `main` = `8762960`) and reached stage 7 for the first time.

- **The failure.** `deploy_to_staging` runs `staging.digest_command` in a container of `factory-builder-rust`, as user `builder`, with the staging checkout mounted from the Windows host at `/workspace`. Git saw another owner and refused the repository (exit 128, "dubious ownership"). So `StagingError` was raised.
- **It also crashed the harness.** The FT-01 harness does not escalate a `StagingError`, so its test failed and the process ended.
- **Why it was never seen.** The smoke FT-01 runs stage 7 with a stand-in executor, not with Docker.

## Decision

- **The fix.** `-c safe.directory=/workspace` applies to that one git call only, so no global git config changes.
- **Tested in the real setup.** With the checkout mounted read-only at `/workspace`, the command printed `8762960e18d749995a20a3f3772582d1aa94a984`.
- **The later steps.** Claude dry-ran them on a copy of the checkout, on `staging-net`: `cargo build --release` passes, `./target/release/tldr --version` prints `tldr 1.0.0`, and `python3`, which the `serve` step uses, is on the image's `PATH`.
- **Run 8 restarts from staging.**
- **Not done here (flag if wrong).** The harness does not escalate a `StagingError`; it ends the process. The real factory's stage-7 node should escalate one. That is left for E4-S5 or E5.
