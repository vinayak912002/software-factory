# Guard scripts (brief §7.7)

These scripts run as OpenHands `PreToolUse` hooks inside the builder container. Only exit
code 2 blocks an action, so every guard must exit 2 on any internal error (decision 0003).

The builder image copies this folder to `/opt/factory/hooks/`, owned by root and read-only
to the `builder` user, so an agent cannot change its own guards (decision 0031). The guards
themselves are added in E1-S5-T2.
