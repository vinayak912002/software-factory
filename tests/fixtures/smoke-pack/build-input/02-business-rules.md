# 02 — Business rules

**BR-01** A Celsius temperature `c` converts to Fahrenheit as `c × 9 / 5 + 32`, rounded to one decimal place (half away from zero).

**BR-02** A temperature below absolute zero (−273.15 °C) is rejected with a `ValueError`; nothing is converted.

**BR-03** Every successful conversion appends one line to the audit log: the input and the result, separated by a tab. Rejected inputs are not logged.
