"""validate_pack.py — reference validator for the smoke pack.

Adapted from the tldr-py-to-rust pack's validator: only the document list differs.

Usage:
    python -I factory-tests/validate_pack.py <pack-dir>

Checks:
  - All required documents are present in build-input/.
  - BR IDs are sequential (BR-01, BR-02, ..., no gaps, no duplicates).
  - AC IDs are sequential (AC-001, AC-002, ..., no gaps, no duplicates).
  - Every BR cited in AC table rows exists in 02-business-rules.md.
  - HS IDs are sequential in holdout/hidden-scenarios.md (without reading their content).
  - Autonomy policy limits match the values documented here.

Exits 0 and prints READY, or exits 1 and prints NOT READY with a list of problems.
"""

import re
import sys
from pathlib import Path

REQUIRED_DOCS = [
    "00-manifest.md",
    "01-project-overview.md",
    "02-business-rules.md",
    "03-acceptance-criteria.md",
    "04-technical-design.md",
    "05-test-plan.md",
    "06-release-plan.md",
    "07-autonomy-policy.md",
]

EXPECTED_LIMITS = {
    "task_budget_usd": "2.00",
    "run_hours": "24",
    "budget_usd": "150",
    "max_turns.strong": "20",
    "max_turns.moderate": "40",
    "max_turns.cheap": "60",
}

problems = []


def err(msg):
    problems.append(msg)


pack = Path(sys.argv[1])
bi = pack / "build-input"
holdout = pack / "holdout"

# 1. Required documents present
for doc in REQUIRED_DOCS:
    if not (bi / doc).is_file():
        err(f"Missing required document: build-input/{doc}")

# 2. BR IDs sequential
if (bi / "02-business-rules.md").is_file():
    text = (bi / "02-business-rules.md").read_text(encoding="utf-8")
    br_ids = re.findall(r"\*\*(BR-(\d+))\*\*", text)
    seen_br = {}
    for full, num in br_ids:
        n = int(num)
        if n in seen_br:
            err(f"Duplicate {full}")
        seen_br[n] = full
    if seen_br:
        expected = set(range(1, max(seen_br) + 1))
        missing = expected - set(seen_br.keys())
        for m in sorted(missing):
            err(f"BR ID gap: BR-{m:02d} is missing")

# 3. AC IDs sequential
if (bi / "03-acceptance-criteria.md").is_file():
    text = (bi / "03-acceptance-criteria.md").read_text(encoding="utf-8")
    ac_ids = re.findall(r"\| (AC-(\d+)) \|", text)
    seen_ac = {}
    for full, num in ac_ids:
        n = int(num)
        if n in seen_ac:
            err(f"Duplicate {full}")
        seen_ac[n] = full
    if seen_ac:
        expected = set(range(1, max(seen_ac) + 1))
        missing = expected - set(seen_ac.keys())
        for m in sorted(missing):
            err(f"AC ID gap: AC-{m:03d} is missing")

# 4. Every BR cited in AC table exists in 02-
if (bi / "02-business-rules.md").is_file() and (bi / "03-acceptance-criteria.md").is_file():
    br_text = (bi / "02-business-rules.md").read_text(encoding="utf-8")
    all_brs = set(re.findall(r"\*\*(BR-\d+)\*\*", br_text))
    ac_text = (bi / "03-acceptance-criteria.md").read_text(encoding="utf-8")
    cited_brs = set(re.findall(r"BR-\d+", ac_text))
    for br in sorted(cited_brs - all_brs):
        err(f"AC table cites {br} which is not defined in 02-business-rules.md")

# 5. holdout HS IDs sequential (count only; never read content lines)
hs_file = holdout / "hidden-scenarios.md"
if hs_file.is_file():
    hs_text = hs_file.read_text(encoding="utf-8")
    hs_ids = re.findall(r"\| (HS-(\d+)) \|", hs_text)
    seen_hs = {}
    for full, num in hs_ids:
        n = int(num)
        if n in seen_hs:
            err(f"Duplicate {full}")
        seen_hs[n] = full
    if seen_hs:
        expected = set(range(1, max(seen_hs) + 1))
        missing = expected - set(seen_hs.keys())
        for m in sorted(missing):
            err(f"HS ID gap: HS-{m:02d} is missing")
else:
    err("Missing holdout/hidden-scenarios.md")

# 6. Autonomy policy limits present
if (bi / "07-autonomy-policy.md").is_file():
    pol_text = (bi / "07-autonomy-policy.md").read_text(encoding="utf-8")
    for key, val in EXPECTED_LIMITS.items():
        pattern = re.escape(key) + r"[^|]*\|[^|]*" + re.escape(val)
        if not re.search(pattern, pol_text):
            err(f"07-autonomy-policy.md: expected limit {key} = {val} not found")

if problems:
    print("NOT READY")
    for p in problems:
        print(f"  - {p}")
    sys.exit(1)

print("READY")
