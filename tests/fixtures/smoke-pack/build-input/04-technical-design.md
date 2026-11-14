# 04 — Technical design

## Code structure

All library code lives under `src/tempconv/`. Tests live under `tests/`.

## Conversion

`src/tempconv/convert.py` defines `to_fahrenheit(celsius: float) -> float`. It applies BR-01 and raises `ValueError` for inputs covered by BR-02.

## Audit log

`src/tempconv/audit.py` defines `AuditLog(path: Path)` with `record(celsius: float, fahrenheit: float) -> None`, which appends one line per BR-03. `to_fahrenheit` takes an optional `log: AuditLog | None` and records each successful conversion.
