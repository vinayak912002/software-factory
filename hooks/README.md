# Guard scripts (brief §7.7, decision 0032)

These scripts run as OpenHands `PreToolUse` hooks inside the builder container. Only exit
code 2 blocks an action, so every guard exits 2 on any internal error (decision 0003), and
each hook command ends in `|| exit 2`.

| Script | Blocks |
|---|---|
| `guard_edit.py` | edits outside the session's files, in locked tests, in `.git/`, or outside `/workspace` |
| `guard_package.py` | installs of packages not already in the lockfile |
| `guard_network.py` | network tools, and URLs to hosts other than the package registries and the LLM proxy |
| `guard_secrets.py` | reads of `.env` files, `*secret*` paths, `holdout/`, and the environment |
| `guard_tests_run.py` | implementation and fix sessions running the test suite |
| `guard_verifier.py` | verifier container only (decision 0087): any tool but `file_editor`, `glob`, `grep`, and `finish`, reads outside `/holdout`, `/api-contract`, and `/verifier/tests`, and writes outside `/verifier/tests` |

Each script is a shim. The checks live in `factory.agents.guard_checks`, and the hook wiring
in `factory.agents.guards` (`guard_hook_config()`). `guard_verifier.py` is the verifier's own:
`factory.agents.verifier_guard` (`verifier_hook_config()`), and no builder session runs it. Each script reads the session's policy
from `/bundle/guard-policy.json`.

The builder image copies this folder to `/opt/factory/hooks/`, owned by root and read-only
to the `builder` user, so an agent cannot change its own guards (decision 0031). Rebuild
the image after changing anything here.
