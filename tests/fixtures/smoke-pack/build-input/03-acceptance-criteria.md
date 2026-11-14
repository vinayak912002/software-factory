# 03 — Acceptance criteria

| ID | Criterion | Rules |
|---|---|---|
| AC-001 | Converting 100 °C returns 212.0 °F. | BR-01 |
| AC-002 | Converting 36.6 °C returns 97.9 °F. | BR-01 |
| AC-003 | Converting −300 °C raises `ValueError` and returns nothing. | BR-02 |
| AC-004 | After two successful conversions, the audit log has exactly two lines, each `<input>\t<result>`. | BR-03 |
