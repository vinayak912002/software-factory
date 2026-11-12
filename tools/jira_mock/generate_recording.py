"""Write a Jira Cloud REST v3 recording of the LeaveFlow plan (decision 0010).

Usage: python -I tools/jira_mock/generate_recording.py <out-dir> <pack-dir>
Reuses the plan content (EPICS) from leaveflow_plan.py, mapped as:
  Jira Epic (hierarchyLevel 1) -> factory epic
  Jira Story (0)               -> factory story
  Jira Subtask (-1)            -> factory task; checklist = ADF bulletList under a "Checklist" heading
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from leaveflow_plan import EPICS  # noqa: E402

BASE = "https://your-domain.atlassian.net"
API = BASE + "/rest/api/3"
PAGE = 50

ISSUE_TYPES = {
    "Epic": {"self": f"{API}/issuetype/10000", "id": "10000", "description": "A big user story that needs to be broken down.",
             "iconUrl": f"{BASE}/rest/api/2/universal_avatar/view/type/issuetype/avatar/10307?size=medium",
             "name": "Epic", "subtask": False, "avatarId": 10307, "hierarchyLevel": 1},
    "Story": {"self": f"{API}/issuetype/10001", "id": "10001", "description": "Functionality or a feature expressed as a user goal.",
              "iconUrl": f"{BASE}/rest/api/2/universal_avatar/view/type/issuetype/avatar/10315?size=medium",
              "name": "Story", "subtask": False, "avatarId": 10315, "hierarchyLevel": 0},
    "Subtask": {"self": f"{API}/issuetype/10002", "id": "10002", "description": "A small piece of work that's part of a larger task.",
                "iconUrl": f"{BASE}/rest/api/2/universal_avatar/view/type/issuetype/avatar/10316?size=medium",
                "name": "Subtask", "subtask": True, "avatarId": 10316, "hierarchyLevel": -1},
}
STATUS_TODO = {"self": f"{API}/status/10000", "description": "", "iconUrl": f"{BASE}/", "name": "To Do", "id": "10000",
               "statusCategory": {"self": f"{API}/statuscategory/2", "id": 2, "key": "new", "colorName": "blue-gray",
                                  "name": "To Do"}}
PRIORITY = {"self": f"{API}/priority/3", "iconUrl": f"{BASE}/images/icons/priorities/medium.svg", "name": "Medium", "id": "3"}
LINK_TYPE = {"id": "1010", "inward": "Blocked by", "name": "Blocks", "outward": "Blocks", "self": f"{API}/issueLinkType/1010"}

SELECT = "com.atlassian.jira.plugin.system.customfieldtypes:select"
LABELS = "com.atlassian.jira.plugin.system.customfieldtypes:labels"
CUSTOM = [  # (id number, name, type key, factory attribute)
    (10100, "Factory layer", SELECT, "layer"),
    (10101, "Factory risk", SELECT, "risk"),
    (10102, "Factory files", LABELS, "files"),
    (10103, "Acceptance criteria", LABELS, "acs"),
    (10104, "Business rules", LABELS, "brs"),
    (10105, "Factory test IDs", LABELS, "tests"),
]
LAYERS = ["infra", "data", "domain", "server", "jobs", "api", "ui"]
RISKS = ["low", "medium", "high"]
OPTION_IDS = {("layer", v): str(10200 + i) for i, v in enumerate(LAYERS)}
OPTION_IDS.update({("risk", v): str(10300 + i) for i, v in enumerate(RISKS)})


def cf(n):
    return f"customfield_{n}"


def text(s):
    return {"type": "text", "text": s}


def para(s):
    return {"type": "paragraph", "content": [text(s)]}


def heading(s):
    return {"type": "heading", "attrs": {"level": 3}, "content": [text(s)]}


def doc(*blocks):
    return {"type": "doc", "version": 1, "content": list(blocks)}


def bullets(items):
    return {"type": "bulletList", "content": [{"type": "listItem", "content": [para(s)]} for s in items]}


def option(attr, value):
    oid = OPTION_IDS[(attr, value)]
    return {"self": f"{API}/customFieldOption/{oid}", "value": value, "id": oid}


def field_list():
    out = [
        {"clauseNames": ["description"], "custom": False, "id": "description", "name": "Description", "navigable": True,
         "orderable": True, "schema": {"system": "description", "type": "string"}, "searchable": True},
        {"clauseNames": ["summary"], "custom": False, "id": "summary", "key": "summary", "name": "Summary", "navigable": True,
         "orderable": True, "schema": {"system": "summary", "type": "string"}, "searchable": True},
    ]
    for num, name, typ, _ in CUSTOM:
        schema = {"custom": typ, "customId": num, "type": "option"} if typ == SELECT else \
                 {"custom": typ, "customId": num, "items": "string", "type": "array"}
        out.append({"clauseNames": [f"cf[{num}]", name], "custom": True, "id": cf(num), "key": cf(num), "name": name,
                    "navigable": True, "orderable": True, "schema": schema, "searchable": True})
    return out


def ac_brs(pack):
    """BR IDs each AC cites in 03-acceptance-criteria.md (decision 0011, Q12)."""
    import re
    text = (Path(pack) / "build-input" / "03-acceptance-criteria.md").read_text(encoding="utf-8")
    return {m[0]: set(re.findall(r"BR-\d+", m[1])) for m in re.findall(r"^\| (AC-\d+) \|.*\|(.*)\|$", text, re.M)}


def main(out_dir, pack):
    out = Path(out_dir)
    linked_brs = ac_brs(pack)
    out.mkdir(parents=True, exist_ok=True)
    issues, slug_issue, deps_of = [], {}, []
    counter = {"n": 0}

    def new_issue(kind, summary, description, parent=None):
        counter["n"] += 1
        n = counter["n"]
        iid = str(10000 + n)
        fields = {"summary": summary, "description": description, "issuetype": ISSUE_TYPES[kind],
                  "issuelinks": [], "status": STATUS_TODO}
        for num, _, _, _ in CUSTOM:
            fields[cf(num)] = None
        if parent is not None:
            fields["parent"] = linked(parent)
        issue = {"expand": "operations,versionedRepresentations,editmeta,changelog,renderedFields",
                 "id": iid, "self": f"{API}/issue/{iid}", "key": f"LF-{n}", "fields": fields}
        issues.append(issue)
        return issue

    def linked(issue):
        f = issue["fields"]
        return {"id": issue["id"], "key": issue["key"], "self": issue["self"],
                "fields": {"summary": f["summary"], "status": f["status"], "priority": PRIORITY, "issuetype": f["issuetype"]}}

    for e_name, e_desc, stories in EPICS:
        epic = new_issue("Epic", e_name, doc(para(e_desc)))
        for s_name, tasks in stories:
            acs = sorted({a for t in tasks for a in t["acs"]})
            story = new_issue("Story", s_name, doc(para("Acceptance criteria: " + ", ".join(acs) + "."),
                                                   para("One branch, one pull request.")), epic)
            for t in tasks:
                brs = set(t["brs"]).union(*(linked_brs[a] for a in t["acs"]))
                t = {**t, "brs": sorted(brs, key=lambda x: int(x[3:]))}
                d = doc(heading("Goal"), para(t["goal"]),
                        heading("Done when"),
                        para(f"The tests tagged {', '.join(t['tests'])} pass, with lint, type check, and build."),
                        heading("Checklist"), bullets(t["subs"]))
                sub = new_issue("Subtask", t["summary"], d, story)
                f = sub["fields"]
                for num, _, typ, attr in CUSTOM:
                    f[cf(num)] = option(attr, t[attr]) if typ == SELECT else (list(t[attr]) or None)
                slug_issue[t["slug"]] = sub
                deps_of.append((sub, t["deps"]))

    link_id = 20000
    for blocked, deps in deps_of:
        for slug in deps:
            blocker = slug_issue[slug]
            link_id += 1
            common = {"id": str(link_id), "self": f"{API}/issueLink/{link_id}", "type": LINK_TYPE}
            # On the blocked issue the blocker is the inward issue ("Blocked by"); on the blocker, the reverse.
            blocked["fields"]["issuelinks"].append({**common, "inwardIssue": linked(blocker)})
            blocker["fields"]["issuelinks"].append({**common, "outwardIssue": linked(blocked)})

    field_ids = ["summary", "description", "issuetype", "parent", "issuelinks", "status"] + [cf(c[0]) for c in CUSTOM]
    names = {"summary": "Summary", "description": "Description", "issuetype": "Issue Type", "parent": "Parent",
             "issuelinks": "Linked Issues", "status": "Status"}
    names.update({cf(num): name for num, name, _, _ in CUSTOM})
    query = {"jql": "project = LF ORDER BY key ASC", "fields": ",".join(field_ids), "expand": "names",
             "maxResults": str(PAGE)}

    def dump(name, body):
        (out / name).write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")

    exchanges = [
        {"method": "GET", "path": "/rest/api/3/field", "query": {}, "status": 200, "body": "field.json"},
        {"method": "GET", "path": "/rest/api/3/issueLinkType", "query": {}, "status": 200, "body": "issueLinkType.json"},
    ]
    dump("field.json", field_list())
    dump("issueLinkType.json", {"issueLinkTypes": [LINK_TYPE]})
    pages = [issues[i:i + PAGE] for i in range(0, len(issues), PAGE)]
    token = None
    for i, page in enumerate(pages, 1):
        body = {"issues": page, "names": names}
        q = dict(query)
        if token:
            q["nextPageToken"] = token
        if i < len(pages):
            token = f"CAEaAggD.mock-page-{i + 1}"
            body["nextPageToken"] = token
            body["isLast"] = False
        else:
            body["isLast"] = True
        name = f"search-jql-page-{i}.json"
        dump(name, body)
        exchanges.append({"method": "GET", "path": "/rest/api/3/search/jql", "query": q, "status": 200, "body": name})
    dump("recording.json", {"format": "factory-jira-recording/1", "baseUrl": BASE, "apiVersion": "3",
                            "exchanges": exchanges})
    print(f"wrote {out}: {len(issues)} issues, {len(pages)} search pages, {link_id - 20000} links")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
