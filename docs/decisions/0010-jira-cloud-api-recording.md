# 0010 · Jira input is a recording of the real Jira Cloud REST API

- Date: 2026-11-12
- Status: Accepted (owner)
- Brief sections: 2, 3, 5, 6, 7.4, 7.14, 11
- Changes: decision 0001 (input shape and levels), decision 0009 (the LeaveFlow file); partly answers Q7

## Context

The first Jira plan file used a Jira-*like* shape (`factory-jira-plan/1`) with four issue levels. The owner wants the mock input to match the real API one-to-one, so the code that reads it is the code that will later read live Jira.

Checked against Atlassian's published OpenAPI spec for Jira Cloud REST v3 (`swagger-v3.v3.json`, version `1001.0.0-SNAPSHOT-73c38b88…`, downloaded 2026-11-12) and the ADF docs:

- `GET /rest/api/3/search/jql` is current. Parameters include `jql`, `nextPageToken`, `maxResults`, `fields`, and `expand`. It returns `SearchAndReconcileResults`: `issues`, `isLast`, `nextPageToken` (absent or null on the last page; expires in 7 days), `names`, and `schema`. By default it returns IDs only, so `fields` must be listed.
- `GET /rest/api/3/search` is marked deprecated: "Currently being removed". It is not used.
- Each issue (`IssueBean`) has `expand`, `id`, `key`, `self`, and `fields`.
- `IssueLink` has `id`, `self`, `type`, and one of `inwardIssue` or `outwardIssue`. The spec says to label an `inwardIssue` with the link type's `inward` text. So on issue X, a `Blocks` link with `inwardIssue` Y means "X is blocked by Y": **Y is a dependency of X**. Jira stores the same link on Y as an `outwardIssue`.
- Linked issues (`LinkedIssue`) carry `id`, `key`, `self`, and `fields` with `summary`, `status`, `priority`, and `issuetype`.
- Issue types carry `hierarchyLevel`: 1 for Epic, 0 for Story and Task, and −1 for sub-tasks (`subtask: true`). **A Task cannot be a child of a Story**, so the brief's four levels cannot be represented in real Jira.
- Custom fields are `customfield_<id>`. `GET /rest/api/3/field` lists them with `schema.custom` set to a type key: `…customfieldtypes:select` has `type: option`, and `…customfieldtypes:labels` has `type: array`.
- In v3, rich-text fields such as `description` are Atlassian Document Format (ADF). The ADF nodes used here are `doc`, `paragraph`, `heading` (attr `level`), `bulletList`, `listItem`, and `text`. `taskList` is not among the ADF nodes documented for Jira, so it is not used.

## Decision

1. **The Jira input is a recording of Jira Cloud REST v3 responses**, not a custom shape. The factory's Jira reader parses real API responses. It gets them from a replay transport in the MVP (no network), and from HTTP once live Jira is in scope. Both paths use the same parsing code.
2. **Levels map by `hierarchyLevel`**, never by issue-type name, because sites rename types (for example "Sub-task" vs "Subtask"):

   | Jira issue | `hierarchyLevel` | Factory level |
   |---|---|---|
   | Epic | 1 | Epic |
   | Story (parent = Epic) | 0 | Story: one branch, one pull request |
   | Sub-task (parent = Story) | −1 | Task: one RPI run |
   | `bulletList` items under a "Checklist" heading in the sub-task description | — | Subtask: checklist items in the task's plan |

3. **Factory task data lives in custom fields on the sub-task**, found by field **name** from `GET /rest/api/3/field` (IDs differ per site). The names are set in `factory.yaml` under `jira.custom_fields`:

   | Attribute | Field name | Jira type |
   |---|---|---|
   | layer | Factory layer | select (`option`) |
   | risk | Factory risk | select (`option`) |
   | files | Factory files | labels (`array` of string) |
   | AC IDs | Acceptance criteria | labels |
   | BR IDs | Business rules | labels |
   | test IDs | Factory test IDs | labels |

   Epics and Stories have these fields set to `null`.
4. **Dependencies** are `Blocks` links (matched by `type.name`) where the task holds the other issue as `inwardIssue`. A recording must store every link on both issues, as Jira does.
5. **Recording layout** (`factory-jira-recording/1`): a folder holding `recording.json` and one file per response body. `recording.json` lists each exchange as method, path, query, status, and body file. The replay transport answers only requests that match a recorded exchange exactly and fails on anything else.

   ```text
   examples/leaveflow-jira/
     recording.json            index of exchanges (baseUrl, apiVersion "3")
     field.json                GET /rest/api/3/field
     issueLinkType.json        GET /rest/api/3/issueLinkType
     search-jql-page-1.json    GET /rest/api/3/search/jql?jql=project = LF ORDER BY key ASC&fields=…&expand=names&maxResults=50
     search-jql-page-2.json    same, plus nextPageToken from page 1
   ```

6. **Tracking stays file mode**: status changes still go to `jira/changes.jsonl` (§7.14). Writing them as one-to-one API request bodies (transitions and comments) is a separate change and is not decided here.

## Details not confirmed from the spec (confirm on a real site before live use)

- The full shape of `fields.parent` when read. Atlassian's Epic Link deprecation notice shows `id`, `key`, `self`, and `fields` (summary, status, priority, issuetype), and the recording uses that.
- Default names and IDs on a new site: the "To Do" status category (`id` 2, `key` "new", "blue-gray"), the sub-task type name ("Subtask"), and the `Blocks` link texts. The recording uses the spec's example `Blocks` type (`inward` "Blocked by", `outward` "Blocks"). The factory must not depend on any of these texts.
- The real `expand` string on each issue. The factory ignores it.

## Why

Owner's choice. Parsing real API shapes from day one removes a translation layer, and moving to live Jira (Q7) then only changes the transport and the field-name mapping.
