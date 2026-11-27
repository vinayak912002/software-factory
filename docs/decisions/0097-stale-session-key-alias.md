# 0097 · A killed session's proxy key alias is replaced on rerun

- Date: 2026-11-27
- Status: Accepted (Claude, flag if wrong)
- Task: E4-S4-T2
- Brief sections: 7.17
- Changes: `agents/proxy_keys.py` `issue_session_key`. No change to the pack, the brief, or an earlier decision.

## Context

The owner paused FT-01 run `659086a5-…` while TLDR-5's critic session ran. The killed process never revoked that session's proxy key. On the rerun the same session name was issued again, and LiteLLM refused it: `Key with alias 'factory/<run>/TLDR-5/critic/1' already exists`. A run killed during a session could not resume.

## Decision

- When `/key/generate` answers 400 for a duplicate `key_alias`, `issue_session_key` deletes the key with that alias (`POST /key/delete {"key_aliases": [alias]}`) and issues the key again, once. Session names are unique per run, task, role, and attempt, and a killed session never saved its record, so the old key's session is gone.
- Any other client error still raises `ProxyError`. A second duplicate after the delete raises too.
- Checked on the running proxy: deleting by `key_aliases` returns `{"deleted_keys": [<alias>]}`.
- *Claude: what the killed session spent stays on the proxy's books but not in `costs`, as for any session killed before its record (decision 0089). Flag if wrong.*
