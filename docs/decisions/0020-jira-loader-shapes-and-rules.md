# 0020 · Jira plan loader: confirmed v3 shapes and loader rules

- Date: 2026-11-14
- Status: Accepted (made during E0-S7-T1; owner may revise)
- Brief sections: 2, 6, 7.4, 7.14
- Builds on: decisions 0010, 0011

## What was re-confirmed (rule 1.4)

Downloaded on 2026-11-14:

- Atlassian's OpenAPI spec for Jira Cloud REST v3, `https://dac-static.atlassian.com/cloud/jira/platform/swagger-v3.v3.json`. Version `1001.0.0-SNAPSHOT-73c38b88cadf4e761a2014a9282fd8e3296142d1`, the same version decision 0010 checked.
- The ADF JSON schema, `@atlaskit/adf-schema@57.7.42` `dist/json-schema/v1/full.json`.

Confirmed:

- `GET /rest/api/3/search/jql` takes `jql`, `nextPageToken`, `maxResults` (default 50), `fields`, `expand`, and more. It returns `SearchAndReconcileResults`: `issues`, `isLast`, `nextPageToken`, `names`, `schema`, `warnings`. The parameter text says `nextPageToken` "is **not included** in the response for the last page". The schema says it "will be null". The loader accepts both. `maxResults` notes the API "may return fewer items per page", so a page can hold fewer than 50 issues.
- `GET /rest/api/3/search` is still marked deprecated.
- `IssueBean`: `id`, `key`, `self`, `fields` (an open object), `expand`, and more.
- `IssueLink`: `id`, `self`, `type` (`IssueLinkType`), `inwardIssue`, `outwardIssue`. The spec's `required` list names all three of `inwardIssue`, `outwardIssue`, and `type`, but a link read from an issue carries only one side. The loader requires exactly one.
- `LinkedIssue`: `id`, `key`, `self`, `fields`. `IssueLinkType`: `id`, `name`, `inward`, `outward`, `self`. `GET /rest/api/3/issueLinkType` returns `IssueLinkTypes` (`issueLinkTypes`).
- `IssueTypeDetails`: `id`, `name`, `subtask`, `hierarchyLevel` (int32), and more.
- `GET /rest/api/3/field` returns an array of `FieldDetails`: `id`, `key`, `name`, `custom`, `schema` (`JsonTypeBean`: `type` required, plus `items`, `custom`, `customId`, `system`). `CustomFieldOption` has `self` and `value`.
- ADF: `doc`, `heading` (`attrs.level` 1 to 6, required), `bulletList` (at least one `listItem`), `listItem`, `paragraph`, and `text` (`text`, non-empty) match decision 0010. The full ADF schema does define `taskList`, but decision 0010 still applies: it is not used.

## Decisions

1. **Request shapes.** The loader sends, in order: `GET /rest/api/3/field`, `GET /rest/api/3/issueLinkType`, then `GET /rest/api/3/search/jql` with `jql=project = <KEY> ORDER BY key ASC`, `expand=names`, `maxResults=50`, and `fields=summary,issuetype,parent,description,issuelinks,status,priority,<layer>,<risk>,<files>,<ac_ids>,<br_ids>,<test_ids>`. The custom field IDs come in the order of `jira.custom_fields`. Later pages add `nextPageToken`. A recording must hold these exact queries (E0-S7-T3). `factory.jira.search_query()` builds them.
2. **Custom field resolution.** Only fields with `custom: true` match a configured name, so a system field with the same name is ignored. Two custom fields with the same name are an error. Layer and risk must have `schema.type` `option`. The other four must have `schema.type` `array` with `items` `string`.
3. **Loader versus plan checks.** The loader rejects broken *structure*:
   - bad response shapes
   - levels and parents
   - dangling or one-sided links
   - missing custom fields, or values of the wrong type
   - malformed AC, BR, and test IDs
   - a task with no AC IDs
   - a missing or empty checklist

   E0-S7-T2 owns the §7.4 *content* rules: layer and risk present, risk values, file limits and roots, test IDs naming the task's ACs, BR coverage, AC ownership, and cycles. A `null` layer or risk loads as `None` for those checks to reject.
4. **Checklist.** A task's description must have exactly one heading whose text is `Checklist`. Its items are every `listItem` of each `bulletList` after that heading, up to the next heading. An item may hold only paragraphs of `text` and `hardBreak` nodes. Marks are dropped, a hard break becomes a space, and paragraphs are joined with a space. Anything else, such as a nested list or a mention, is an error, so no content is lost without notice. A task with no description, no heading, or no items is an error.
5. **Links.** Only links whose `type.name` is `Blocks` are read. Each link ID must appear exactly twice: inward on one issue and outward on the other, pointing at each other, with matching issue IDs. A task's `depends_on` lists the keys it holds as `inwardIssue`. The loader does not check that the blocking issue is a task. The plan checks decide that.
6. **Other checks.** Every issue key must start with `<project_key>-`. An issue returned twice is an error. An Epic must not have a parent.
7. **Replay transport.** A query matches when it has the same set of key/value pairs, so order does not matter. The same request recorded twice is an error. So is a body path that is absolute, contains `..`, `\`, or `:`. A recorded non-2xx status fails the request. Transport failures reach callers of `load_plan` as `JiraPlanError`.

## Why

Points 1 and 2 make the recording deterministic, and they make it fail loudly when a site's fields differ. Point 3 keeps one owner for each rule. Point 4 follows §8: treat text as data and never drop it without a report.
