"""Write the smoke pack's Jira Cloud v3 recording to ``tests/fixtures/smoke-pack/jira/``.

Usage: ``uv run python -I tests/fixtures/smoke-pack/make_recording.py``

The response shapes (issue types, status, priority, custom fields, link types) are copied
from ``tests/fixtures/jira/ready-recording``, as the tldr recording's generator does
(decision 0020). The plan: one epic, one story, and two sub-task tasks; the second is
``risk: high`` and is blocked by the first. Jira stores the ``Blocks`` link on both issues.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE.parents[1] / "fixtures" / "jira" / "ready-recording"
OUT = HERE / "jira"
KEY = "SMOKE"
BASE = "https://example.atlassian.net"
CUSTOM_FIELDS = (
    "Factory layer",
    "Factory risk",
    "Factory files",
    "Acceptance criteria",
    "Business rules",
    "Factory test IDs",
)
LAYERS = {"core": "10201"}
RISKS = {"low": "10300", "medium": "10301", "high": "10302"}

EPIC = ("Temperature conversion", "Convert temperatures and record each conversion.")
STORY = ("Convert Celsius to Fahrenheit", "Conversion with validation, plus the audit log.")
TASKS: list[dict[str, Any]] = [
    {
        "summary": "Celsius to Fahrenheit conversion",
        "layer": "core",
        "risk": "low",
        "files": ["src/tempconv/__init__.py", "src/tempconv/convert.py"],
        "acs": ["AC-001", "AC-002", "AC-003"],
        "brs": ["BR-01", "BR-02"],
        "tests": ["@AC-001", "@AC-002", "@AC-003"],
        "blocked_by": [],
        "checklist": [
            "Add to_fahrenheit(celsius) applying BR-01, rounded to one decimal",
            "Raise ValueError below absolute zero (BR-02)",
        ],
    },
    {
        "summary": "Audit log of conversions",
        "layer": "core",
        "risk": "high",
        "files": ["src/tempconv/audit.py", "src/tempconv/convert.py"],
        "acs": ["AC-004"],
        "brs": ["BR-03"],
        "tests": ["@AC-004"],
        "blocked_by": [0],
        "checklist": [
            "Add AuditLog(path).record(celsius, fahrenheit) appending one tab-separated line",
            "Record each successful conversion from to_fahrenheit; never a rejected one",
        ],
    },
]


def _read(name: str) -> Any:
    return json.loads((TEMPLATES / name).read_text(encoding="utf-8"))


def _paragraph(text: str) -> dict[str, Any]:
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


def _write(name: str, data: Any) -> None:
    (OUT / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    page = _read("search-jql-page-1.json")
    templates: dict[int, dict[str, Any]] = {}
    for issue in page["issues"] + _read("search-jql-page-2.json")["issues"]:
        templates.setdefault(issue["fields"]["issuetype"]["hierarchyLevel"], issue)
    issuetype = {level: templates[level]["fields"]["issuetype"] for level in (1, 0, -1)}
    status = templates[1]["fields"]["status"]
    priority = templates[1]["fields"]["priority"]
    names: dict[str, str] = page["names"]
    field_ids = [key for key in names if key.startswith("customfield_")]
    assert tuple(names[key] for key in field_ids) == CUSTOM_FIELDS

    records: list[dict[str, Any]] = []
    for level, (summary, text) in ((1, EPIC), (0, STORY)):
        records.append({"level": level, "summary": summary, "text": text})
    for task in TASKS:
        records.append({"level": -1, "summary": task["summary"], "task": task})
    for n, record in enumerate(records, 1):
        record.update(id=str(10000 + n), key=f"{KEY}-{n}")
    epic, story, *tasks = records
    story["parent"] = epic
    for record in tasks:
        record["parent"] = story

    def ref(record: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": record["id"],
            "key": record["key"],
            "self": f"{BASE}/rest/api/3/issue/{record['id']}",
            "fields": {
                "summary": record["summary"],
                "status": copy.deepcopy(status),
                "priority": copy.deepcopy(priority),
                "issuetype": copy.deepcopy(issuetype[record["level"]]),
            },
        }

    links: dict[str, list[dict[str, Any]]] = {record["key"]: [] for record in records}
    link_type = {
        "id": "10000",
        "name": "Blocks",
        "inward": "Blocked by",
        "outward": "Blocks",
        "self": f"{BASE}/rest/api/3/issueLinkType/10000",
    }
    link_id = 20000
    for record in tasks:
        for index in record["task"]["blocked_by"]:
            blocker = tasks[index]
            link_id += 1
            base = {
                "id": str(link_id),
                "self": f"{BASE}/rest/api/3/issueLink/{link_id}",
                "type": link_type,
            }
            links[record["key"]].append({**copy.deepcopy(base), "inwardIssue": ref(blocker)})
            links[blocker["key"]].append({**copy.deepcopy(base), "outwardIssue": ref(record)})

    issues = []
    for record in records:
        spec = record.get("task")
        if spec is None:
            description = {"type": "doc", "version": 1, "content": [_paragraph(record["text"])]}
            values: list[Any] = [None] * len(field_ids)
        else:
            checklist = [
                {"type": "listItem", "content": [_paragraph(c)]} for c in spec["checklist"]
            ]
            description = {
                "type": "doc",
                "version": 1,
                "content": [
                    _paragraph(spec["summary"] + "."),
                    {
                        "type": "heading",
                        "attrs": {"level": 3},
                        "content": [{"type": "text", "text": "Checklist"}],
                    },
                    {"type": "bulletList", "content": checklist},
                ],
            }
            layer, risk = LAYERS[spec["layer"]], RISKS[spec["risk"]]
            values = [
                {
                    "self": f"{BASE}/rest/api/3/customFieldOption/{layer}",
                    "id": layer,
                    "value": spec["layer"],
                },
                {
                    "self": f"{BASE}/rest/api/3/customFieldOption/{risk}",
                    "id": risk,
                    "value": spec["risk"],
                },
                spec["files"],
                spec["acs"],
                spec["brs"] or None,
                spec["tests"],
            ]
        fields: dict[str, Any] = {
            "summary": record["summary"],
            "issuetype": copy.deepcopy(issuetype[record["level"]]),
        }
        if "parent" in record:
            fields["parent"] = ref(record["parent"])
        fields.update(
            description=description,
            issuelinks=links[record["key"]],
            status=copy.deepcopy(status),
            priority=copy.deepcopy(priority),
        )
        fields.update(zip(field_ids, values, strict=True))
        issues.append(
            {
                "expand": templates[1]["expand"],
                "id": record["id"],
                "self": f"{BASE}/rest/api/3/issue/{record['id']}",
                "key": record["key"],
                "fields": fields,
            }
        )

    OUT.mkdir(exist_ok=True)
    for name in ("field.json", "issueLinkType.json"):
        (OUT / name).write_bytes((TEMPLATES / name).read_bytes())
    _write("search-jql-page-1.json", {"isLast": True, "names": names, "issues": issues})
    fields_query = "summary,issuetype,parent,description,issuelinks,status,priority," + ",".join(
        field_ids
    )
    exchange = {"method": "GET", "query": {}, "status": 200}
    _write(
        "recording.json",
        {
            "format": "factory-jira-recording/1",
            "baseUrl": BASE,
            "apiVersion": "3",
            "exchanges": [
                {**exchange, "path": "/rest/api/3/field", "body": "field.json"},
                {**exchange, "path": "/rest/api/3/issueLinkType", "body": "issueLinkType.json"},
                {
                    **exchange,
                    "path": "/rest/api/3/search/jql",
                    "query": {
                        "jql": f"project = {KEY} ORDER BY key ASC",
                        "fields": fields_query,
                        "expand": "names",
                        "maxResults": "50",
                    },
                    "body": "search-jql-page-1.json",
                },
            ],
        },
    )
    for record in records:
        print(record["key"], record["summary"])


if __name__ == "__main__":
    main()
