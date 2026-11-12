"""Interim check of a factory-jira-plan/1 file against a pack (stand-in until E0-S7-T2).

Usage: python -I tools/jira_mock/plan_rules.py <pack-dir> <plan.json>  (called by check_recording.py)
Reads only <pack-dir>/build-input/. Prints READY or NOT READY.
"""
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

pack, plan_path = Path(sys.argv[1]), Path(sys.argv[2])
b = pack / "build-input"
brs = re.findall(r"\*\*(BR-\d+) ", (b / "02-business-rules.md").read_text(encoding="utf-8"))
acs = re.findall(r"^\| (AC-\d+) \|", (b / "03-acceptance-criteria.md").read_text(encoding="utf-8"), re.M)
tech = (b / "06-technical-design.md").read_text(encoding="utf-8")
block = tech.split("## Code structure")[1].split("```text")[1].split("```")[0]
prefixes = [ln.split()[0] for ln in block.strip().splitlines()]
acs_text = (b / "03-acceptance-criteria.md").read_text(encoding="utf-8")
ac_br = {m[0]: set(re.findall(r"BR-\d+", m[1])) for m in re.findall(r"^\| (AC-\d+) \|.*\|(.*)\|$", acs_text, re.M)}
# Q11 (decision 0011): stands in for plan_checks.allowed_root_files in factory.yaml
import fnmatch
ALLOWED_ROOT = ["package.json", "package-lock.json", "tsconfig.json", "eslint.config.mjs", "next.config.ts",
                "Dockerfile", ".dockerignore", "docker-compose.yml", "Caddyfile", ".env.example",
                ".github/workflows/*.yml", "scripts/*.sh"]
plan = json.loads(plan_path.read_text(encoding="utf-8"))

errors, notes = [], []
err = errors.append

if plan.get("format") != "factory-jira-plan/1":
    err("format is not factory-jira-plan/1")
issues = plan["issues"]
by_key = {}
for i in issues:
    if i["key"] in by_key:
        err(f"duplicate key {i['key']}")
    by_key[i["key"]] = i
typ = lambda k: by_key[k]["fields"]["issuetype"]["name"]
parent_of = {"Story": "Epic", "Task": "Story", "Sub-task": "Task"}

for i in issues:
    k, f = i["key"], i["fields"]
    t = f["issuetype"]["name"]
    if t not in ("Epic", "Story", "Task", "Sub-task"):
        err(f"{k}: unknown issue type {t}")
        continue
    if t == "Epic":
        if "parent" in f:
            err(f"{k}: epic has a parent")
    else:
        p = f.get("parent", {}).get("key")
        if p not in by_key or typ(p) != parent_of[t]:
            err(f"{k}: {t} parent {p} is not a {parent_of[t]}")
    if (t == "Task") != ("factory" in i):
        err(f"{k}: only Tasks carry a factory block")

tasks = [i for i in issues if typ(i["key"]) == "Task"]
story_acs = defaultdict(set)
ac_stories = defaultdict(set)
deps = {}
file_tasks = defaultdict(list)
empty_br = []
for t in tasks:
    k, fb = t["key"], t["factory"]
    story = t["fields"]["parent"]["key"]
    for fld in ("layer", "files", "acIds", "brIds", "testIds", "risk"):
        if fld not in fb:
            err(f"{k}: missing {fld}")
    if fb["risk"] not in ("low", "medium", "high"):
        err(f"{k}: bad risk {fb['risk']}")
    if not 1 <= len(fb["files"]) <= 8:
        err(f"{k}: {len(fb['files'])} files (must be 1 to 8)")
    if len(set(fb["files"])) != len(fb["files"]):
        err(f"{k}: duplicate file")
    if not fb["acIds"]:
        err(f"{k}: no acIds")
    if not fb["testIds"]:
        err(f"{k}: no testIds")
    if not fb["brIds"]:
        empty_br.append(k)
    for a in fb["acIds"]:
        if a not in acs:
            err(f"{k}: unknown {a} (drift: STUCK-MISSING-INFO)")
        story_acs[story].add(a)
        ac_stories[a].add(story)
    need = set().union(*(ac_br.get(a, set()) for a in fb["acIds"]))
    for r in sorted(need - set(fb["brIds"])):
        err(f"{k}: does not cite {r}, which its ACs cite (Q12)")
    for r in fb["brIds"]:
        if r not in brs:
            err(f"{k}: unknown {r} (drift: STUCK-MISSING-INFO)")
    for tid in fb["testIds"]:
        m = re.fullmatch(r"@(AC-\d{3})(?::[a-z0-9-]+)?", tid)
        if not m or m.group(1) not in fb["acIds"]:
            err(f"{k}: testId {tid} does not tag one of the task's ACs")
    for path in fb["files"]:
        file_tasks[path].append(k)
        if path.startswith("tests/"):
            err(f"{k}: lists locked test file {path}")
        if fb["layer"] == "domain" and not path.startswith("src/domain/"):
            err(f"{k}: domain task touches {path}")
    deps[k] = []
    for ln in t["fields"].get("issuelinks", []):
        d = ln.get("inwardIssue", {}).get("key")
        if ln.get("type") != "Blocks" or d not in by_key or typ(d) != "Task":
            err(f"{k}: bad link {ln}")
        else:
            deps[k].append(d)

# Every AC in exactly one story, and every pack AC covered
for a in acs:
    if len(ac_stories[a]) != 1:
        err(f"{a} belongs to {len(ac_stories[a])} stories")
# Each story's tasks carry a full @AC tag for every story AC (proof the story is done)
for s, sacs in story_acs.items():
    full = {tid[1:] for t in tasks if t["fields"]["parent"]["key"] == s for tid in t["factory"]["testIds"] if ":" not in tid}
    for a in sacs - full:
        err(f"{s}: no task carries the full tag @{a}")
# BR coverage
cited = {r for t in tasks for r in t["factory"]["brIds"]}
for r in brs:
    if r not in cited:
        err(f"{r} cited by no task")

# DAG
state = {}
def visit(k, stack):
    if state.get(k) == 1:
        err("dependency cycle: " + " -> ".join(stack + [k]))
        return
    if state.get(k) == 2:
        return
    state[k] = 1
    for d in deps[k]:
        visit(d, stack + [k])
    state[k] = 2
for k in deps:
    visit(k, [])

# Transitive closure, for file-conflict ordering
anc = {}
def ancestors(k):
    if k not in anc:
        anc[k] = set()
        for d in deps[k]:
            anc[k] |= {d} | ancestors(d)
    return anc[k]
story_of = {t["key"]: t["fields"]["parent"]["key"] for t in tasks}
for path, ks in file_tasks.items():
    for i, a in enumerate(ks):
        for b2 in ks[i + 1:]:
            if story_of[a] != story_of[b2] and a not in ancestors(b2) and b2 not in ancestors(a):
                err(f"{path}: {a} and {b2} in different stories with no dependency between them")

outside = sorted({p for p in file_tasks if not any(p.startswith(x) for x in prefixes)})
for p in outside:
    if not any(fnmatch.fnmatchcase(p, pat) for pat in ALLOWED_ROOT):
        err(f"{p}: outside the code structure and not an allowed root file (Q11)")

counts = defaultdict(int)
for i in issues:
    counts[typ(i["key"])] += 1
risk = defaultdict(int)
for t in tasks:
    risk[t["factory"]["risk"]] += 1
print(f"Pack: {len(brs)} BR, {len(acs)} AC. Code structure: {' '.join(prefixes)}")
print("Issues: " + ", ".join(f"{v} {k}" for k, v in counts.items()))
print("Risk: " + ", ".join(f"{v} {k}" for k, v in sorted(risk.items())))
print(f"ACs covered: {sum(1 for a in acs if len(ac_stories[a]) == 1)}/{len(acs)}; BRs cited: {len(cited & set(brs))}/{len(brs)}")
print(f"Tasks with empty brIds (their ACs cite no BR): {len(empty_br)} {empty_br}")
print(f"Allowed root files used ({len(outside)}): {outside}")
if errors:
    print("NOT READY")
    print("\n".join("- " + e for e in errors))
    sys.exit(1)
print("READY (interim check)")
