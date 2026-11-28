# 0111 · Plan change: the factory runs by itself, behind one API

- Date: 2026-11-28
- Status: Accepted. The owner: "I want the factory to build and test by itself, I do not want to run it through you". Then: "add it to the build plan and make sure it is such so that I can make a frontend dashboard in the future and everything can be centralized there." Claude drafted the story; the owner decisions it lists are still open.
- Task: E4-S4-T2 (found during), plan change for E5
- Brief sections: 7.1, 7.10, 7.11, 7.16
- Changes:
  - `docs/build-plan.md` (new story E5-S6 with tasks T1–T3, and two coverage rows);
  - the progress log's E5 count.

## Context

A run is driven today by the FT-01 test harness's `drive()`, started through pytest, mostly by Claude. Several parts live only in that harness:
- waiting for answers and resuming after them;
- the replay past answered escalations;
- resuming a task once its re-locked tests are ready.

There is no `factory run` command, and `containers/factory/Dockerfile` is a stub.

## Decision

- **E5-S6-T1:** `factory run` drives a run end to end. Its logic moves into `factory.run`. One core, `factory.run.control` (`start_run`, `resume_run`, `stop_run`, `pending_actions`, `answer`), is the only way to act on a run.
- **E5-S6-T2:** `factory serve` is one long-running local service. It runs the driver and serves a read API at `/api/v1`, with an OpenAPI schema, from a query layer shared with `factory status`. It also streams events as SSE.
- **E5-S6-T3:** a control API, built on the same core, does all of the following:
  - start, resume, and stop runs;
  - approve plans;
  - answer escalations;
  - reopen tests;
  - give the go or no-go.

  An answer given there is mirrored to the GitHub issue, and the other way round.
- **Dashboard-ready by design.** The database is the single source of truth. A dashboard is only a client of `/api/v1`: it holds no factory logic, and every action it offers already exists in `control`. Response fields are versioned and only ever added.
- **Order:** after E4-S4-T2. E5-S6-T2 shares its metrics code with E5-S3-T1.

## Open, for the owner (asked at each task's start)

- The web framework (a new dependency), the port, local-only binding, and API authentication.
- Who may answer through the API, and whether GitHub stays the record of answers.
- The name of the run's spend-cap setting once it leaves the test harness.
