# 0101 · Run 6's TLDR-6 stage-4 escalation reset

- Date: 2026-11-27
- Status: Accepted (owner's choice: continue run 6 rather than reset the GitHub repository)
- Task: E4-S4-T2
- Changes: database rows of run `b19a1ff6-…` only.

Run `b19a1ff6-…` merged TLDR-2 on GitHub (PR #3). A fresh run would build on that `main`, so the owner chose to continue this run. TLDR-6's stage-4 escalation `d03144be-…` (`STUCK-RETRY-LIMIT`: two writer rounds stopped by the context guard) was set `resolved`, with its `answer` naming decisions 0100 and 0101, and TLDR-6's story row set back to `ready`. No file was deleted. Under decision 0100 the two saved rounds are context restarts 1 and 2, and round 3 continues from the test files they left.

The first rerun after the reset ran no session: the stage-3 rebuild read TLDR-3 and TLDR-4 as `pending` from their rows, although both were committed and merged in PR #3. So TLDR-6, which waits on them, never became ready. Nothing wrote a finished task's status to its row (decision 0102 fixes that). Both rows were set to `done` (each has its `commit_sha`).

After decision 0100 the replayed walk continued past the two context stops, and stage 4 stopped later instead: three test-reviewer sessions gave no usable verdict (a context stop, a failed session that raised a `STUCK-CONFLICT` question about the pack's AC-037 tags, and a timeout). That stop has the story's first escalation ID, `d03144be-…`, which this reset had resolved. So the row was reopened for the new stop (`STUCK-RETRY-LIMIT`, question = the new reason), the story row set to `escalated` again, and the owner answers it (decision 0103).
