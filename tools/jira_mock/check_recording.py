"""Interim check of a Jira Cloud REST v3 recording (stand-in until E0-S7-T1/T2).

Usage: python -I tools/jira_mock/check_recording.py <pack-dir> <recording-dir>
Replays the recorded search pages like the factory loader will, maps
hierarchyLevel 1/0/-1 to epic/story/task, then runs plan_rules.py on the result.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

pack, rec_dir = Path(sys.argv[1]), Path(sys.argv[2])
rec = json.loads((rec_dir / "recording.json").read_text(encoding="utf-8"))
errors = []
err = errors.append
load = lambda name: json.loads((rec_dir / name).read_text(encoding="utf-8"))

if rec.get("format") != "factory-jira-recording/1":
    err("recording format is not factory-jira-recording/1")
ex = {(e["method"], e["path"]): e for e in rec["exchanges"] if e["path"] != "/rest/api/3/search/jql"}
searches = [e for e in rec["exchanges"] if e["path"] == "/rest/api/3/search/jql"]

# Resolve custom fields by name, as the loader will
wanted = {"Factory layer": "layer", "Factory risk": "risk", "Factory files": "files",
          "Acceptance criteria": "acIds", "Business rules": "brIds", "Factory test IDs": "testIds"}
fid = {}
for f in load(ex[("GET", "/rest/api/3/field")]["body"]):
    if f.get("custom") and f["name"] in wanted:
        fid[wanted[f["name"]]] = f["id"]
for attr in wanted.values():
    if attr not in fid:
        err(f"custom field for {attr} not in field list")
link_types = {t["name"]: t for t in load(ex[("GET", "/rest/api/3/issueLinkType")]["body"])["issueLinkTypes"]}
if "Blocks" not in link_types:
    err("no Blocks link type")

# Follow pagination exactly as a client would
issues, token, pages = [], None, 0
by_token = {e["query"].get("nextPageToken"): e for e in searches}
while True:
    e = by_token.get(token)
    if e is None:
        err(f"no recorded page for nextPageToken={token}")
        break
    body = load(e["body"])
    pages += 1
    for k in ("issues", "isLast"):
        if k not in body:
            err(f"{e['body']}: missing {k}")
    issues += body["issues"]
    if body["isLast"]:
        if body.get("nextPageToken"):
            err(f"{e['body']}: last page has a nextPageToken")
        break
    token = body.get("nextPageToken")
    if not token:
        err(f"{e['body']}: isLast false without nextPageToken")
        break
if pages != len(searches):
    err(f"{len(searches)} search pages recorded, {pages} reachable")

by_key = {}
for i in issues:
    for k in ("id", "key", "self", "fields"):
        if k not in i:
            err(f"issue missing {k}: {i.get('key')}")
    if i["key"] in by_key:
        err(f"duplicate key {i['key']}")
    if not i["self"].endswith("/rest/api/3/issue/" + i["id"]):
        err(f"{i['key']}: self does not match id")
    by_key[i["key"]] = i
ids = {i["id"]: i for i in issues}
level_name = {1: "Epic", 0: "Story", -1: "Task"}
link_seen = {}
plan = []
for i in issues:
    k, f = i["key"], i["fields"]
    it = f["issuetype"]
    lvl = it.get("hierarchyLevel")
    if lvl not in level_name:
        err(f"{k}: unsupported hierarchyLevel {lvl}")
        continue
    if (lvl == -1) != bool(it.get("subtask")):
        err(f"{k}: subtask flag does not match hierarchyLevel")
    if f["description"].get("type") != "doc" or f["description"].get("version") != 1:
        err(f"{k}: description is not an ADF doc")
    out = {"key": k, "fields": {"issuetype": {"name": level_name[lvl]}, "summary": f["summary"]}}
    if lvl < 1:
        p = f.get("parent")
        if not p or p.get("key") not in by_key:
            err(f"{k}: missing or unknown parent")
        else:
            pi = by_key[p["key"]]
            if pi["id"] != p["id"] or pi["fields"]["issuetype"]["hierarchyLevel"] != lvl + 1:
                err(f"{k}: parent {p['key']} is not one level up or id mismatch")
            out["fields"]["parent"] = {"key": p["key"]}
    elif "parent" in f:
        err(f"{k}: epic has a parent")
    blocked_by = []
    for ln in f["issuelinks"]:
        if ln["type"]["name"] != "Blocks":
            continue
        other = ln.get("inwardIssue") or ln.get("outwardIssue")
        direction = "in" if "inwardIssue" in ln else "out"
        if other["key"] not in by_key or ids.get(other["id"], {}).get("key") != other["key"]:
            err(f"{k}: link {ln['id']} to unknown issue {other['key']}")
            continue
        link_seen.setdefault(ln["id"], []).append((k, direction, other["key"]))
        if direction == "in":
            blocked_by.append(other["key"])
    if lvl == -1:
        out["fields"]["issuelinks"] = [{"type": "Blocks", "inwardIssue": {"key": d}} for d in blocked_by]
        fb = {}
        for attr, cid in fid.items():
            v = f.get(cid)
            fb[attr] = v["value"] if isinstance(v, dict) else ([] if v is None and attr not in ("layer", "risk") else v)
        out["factory"] = fb
        blocks = f["description"]["content"]
        heads = [b["content"][0]["text"] for b in blocks if b["type"] == "heading"]
        if "Checklist" not in heads:
            err(f"{k}: no Checklist heading")
        n_items = sum(len(b["content"]) for b in blocks if b["type"] == "bulletList")
        for j in range(n_items):
            plan.append({"key": f"{k}#c{j + 1}", "fields": {"issuetype": {"name": "Sub-task"}, "summary": "checklist",
                                                            "parent": {"key": k}}})
    else:
        for attr, cid in fid.items():
            if f.get(cid) is not None:
                err(f"{k}: factory field {attr} set on a non-task issue")
    plan.append(out)

# Each Blocks link must appear on both issues, inward on one and outward on the other
for lid, sides in link_seen.items():
    ok = len(sides) == 2 and {s[1] for s in sides} == {"in", "out"} and sides[0][0] == sides[1][2] and sides[1][0] == sides[0][2]
    if not ok:
        err(f"link {lid} is not recorded symmetrically: {sides}")

project_key = issues[0]["key"].rsplit("-", 1)[0] if issues else "PROJ"
project_name = rec.get("project", {}).get("name", project_key)
print(f"Recording: {pages} search pages, {len(issues)} issues, {len(link_seen)} Blocks links; custom fields {fid}")
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td) / "plan.json"
    tmp.write_text(json.dumps({"format": "factory-jira-plan/1", "project": {"key": project_key, "name": project_name},
                               "issues": plan}), encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve().parent / "plan_rules.py"), str(pack), str(tmp)],
                       capture_output=True, text=True)
    print("-- plan rules (plan_rules.py, checklist items counted as sub-tasks):")
    print(r.stdout.strip())
if errors:
    print("NOT READY (recording)")
    print("\n".join("- " + e for e in errors))
    sys.exit(1)
sys.exit(r.returncode)
