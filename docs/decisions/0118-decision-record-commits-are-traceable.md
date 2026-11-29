# 0118 · Owner decision-record commits pass the merge gate's traceability check

- Date: 2026-11-28
- Status: Accepted. The owner chose the gate-side fix (option 1) over rewording the commits. Claude chose the details; flag if wrong.
- Task: E4-S4-T2
- Brief sections: 7.4, 7.10
- Changes:
  - `escalation/resume.py` (`decision_commit_subject`: `<task-or-story key>: record the owner's answer to escalation <id>`; `record_answer` uses it);
  - `checks/traceability.py` (`Commit.record_story`, `decision_record_story`; `check_traceability` fills it for commits with no leading key);
  - tests: `test_traceability.py` (+8, 1 changed), `test_escalation_resume.py` (2 changed).

## Context

FT-01 run 8 (`698bb84e-…`) answered two escalations on story TLDR-2: #18 (TLDR-3, `c61bcfce-…`) and #19 (TLDR-4, `ddbd5993-…`).
- `record_answer` committed each answer on the story branch as `Record the owner's answer to escalation <id>`, with no Jira key.
- The merge gate's traceability check (decision 0070) needs every story-branch commit that changes files to start with a plan key. It refused both commits, so the merge escalated `STUCK-POLICY` (#21, `6d698872-…`). TLDR-2 was otherwise ready to merge.
- Run 6 did not hit this, because TLDR-2 had no answered escalation there.
- The branch is pushed live, and the run has recorded its commits in many places: task `commit_sha` rows, `commit-<n>.json`, the test lock's `HEAD`, and sessions' `base_commit`. Rewording the two commits would rewrite that history (`HistoryRewrittenError`) and need a force push.

## Decision

- **From now on**, a decision record's commit subject starts with the task's key, or the story's key for a story-level escalation: `TLDR-3: record the owner's answer to escalation <id>`.
- **The gate** links a commit with no leading key to a story when:
  - the commit changes only `docs/decisions/<escalation-id>.md` files (a UUID name);
  - each of those files, read at that commit, has a `- Story: <key>` line (as `render_decision` writes it);
  - and all of them name the same story.

  That story is then checked like a leading key: it must be in the plan, and it must be the story being merged.
- Any other keyless commit is still unlinked. That covers a code file next to a record, another file under `docs/decisions/`, records of two stories, a record that names no story, and a removed record.
- Run 8 resumes with the same story branch: the gate passes on the same head, and #21 is answered with a pointer to this decision.
