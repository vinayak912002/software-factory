"""The pack checklist: warnings about behaviour a business rule leaves unsaid (decision 0134).

``factory check`` runs it after the readiness verdict. It costs nothing (no model call) and
never fails readiness: each warning is a hint for the pack author, found by keywords.

Each rule looks at one business rule (``BR-*``) at a time:

- ``env-invalid``: the rule names an environment variable (a backticked ``UPPER_CASE``
  name with an underscore) but never says what an invalid, unset, or unknown value does;
- ``network-errors``: the rule downloads or fetches something but never says what a
  missing resource (404), a timeout, or a network failure does;
- ``archive-paths``: the rule extracts an archive (zip, bundle, tar) but never says what
  an entry whose path is unsafe or escapes the target does;
- ``file-content``: the rule reads a stored or local file but never says what an empty,
  missing, or unreadable (bad encoding) file does.

The keywords are deliberately broad. A rule passes a check when it, or another rule that
shares one of its trigger words (for ``env-invalid``: names the same variable), mentions
one of the check's "answer" words: a pack often answers one rule in another (BR-08's
download, BR-34's missing bundle). Run 8 of FT-01 (decision 0133) found five gaps of these
kinds only at the hidden-scenario stage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from factory.spec.index import SpecIndex

#: A backticked environment variable name: ``TLDR_CACHE_MAX_AGE``, ``XDG_DATA_DIRS``.
_ENV_VAR = re.compile(r"`([A-Z][A-Z0-9]*_[A-Z0-9_]+)(?:=[^`]*)?`")


@dataclass(frozen=True)
class ChecklistRule:
    """One check: it applies when any ``triggers`` word is in the rule, and passes when
    any ``answers`` word is too (both matched case-insensitively as substrings)."""

    code: str
    triggers: tuple[str, ...]
    answers: tuple[str, ...]
    message: str
    #: True: any rule that mentions any trigger word may answer (one topic per pack).
    topic: bool = False


#: The checks other than ``env-invalid``, in the order their warnings are listed.
RULES: tuple[ChecklistRule, ...] = (
    ChecklistRule(
        "network-errors",
        ("download", "fetch", "http", "url", "network request", "over the network"),
        (
            "404",
            "not found",
            "network error",
            "timeout",
            "timed out",
            "unreachable",
            "offline",
            "fails",
            "failure",
            "fetch-error",
            "error message",
        ),
        "fetches or downloads something but does not say what a missing resource (404), "
        "a timeout, or a network failure does",
    ),
    ChecklistRule(
        "archive-paths",
        ("zip", "archive", "tarball", "extract", "bundle entr"),
        ("..", "traversal", "unsafe", "escape", "absolute", "outside"),
        "extracts an archive but does not say what an entry with an unsafe path "
        "(absolute, `..`) does",
        topic=True,
    ),
    ChecklistRule(
        "line-endings",
        ("render", "prints the page", "displays the page"),
        ("crlf", "line ending", "carriage return", "\\r"),
        "renders text but does not say how CRLF line endings are handled",
        topic=True,
    ),
    ChecklistRule(
        "file-content",
        ("cached page", "cache file", "page file", "local file", "reads a", "reads the"),
        (
            "empty",
            "missing",
            "does not exist",
            "not exist",
            "corrupt",
            "not valid",
            "utf-8",
            "encoding",
            "unreadable",
            "cannot be read",
        ),
        "reads a stored or local file but does not say what an empty, missing, or "
        "unreadable file does",
    ),
)
#: Words that answer ``env-invalid``: what an invalid value does. A default alone does
#: not: it says what an unset value does.
ENV_ANSWERS = (
    "invalid",
    "unrecognised",
    "unrecognized",
    "unknown",
    "not a ",
    "ignored",
    "not valid",
    "error",
    "regardless",
    "falls back",
    "falling back",
)


@dataclass(frozen=True)
class ChecklistWarning:
    """One warning: the rule ID, the check's code, and what is unsaid."""

    rule_id: str
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.rule_id} [{self.code}]: {self.message}"


def pack_checklist(index: SpecIndex) -> list[ChecklistWarning]:
    """The checklist's warnings for every business rule of ``index``, in ID order."""
    ids = sorted(i for i in index.all_ids() if i.startswith("BR-"))
    texts = {ident: index.get_by_id(ident).text for ident in ids}
    lows = {ident: text.casefold() for ident, text in texts.items()}
    names_of = {ident: set(_ENV_VAR.findall(text)) for ident, text in texts.items()}

    def answered(answers: tuple[str, ...], shares: set[str], low_of: dict[str, str]) -> bool:
        return any(any(w in low_of[other] for w in answers) for other in shares)

    warnings: list[ChecklistWarning] = []
    topic_hits: dict[str, list[str]] = {}
    for ident in ids:
        low = lows[ident]
        names = names_of[ident]
        if names:
            same = {other for other in ids if names_of[other] & names}
            if not answered(ENV_ANSWERS, same, lows):
                listed = ", ".join(f"`{n}`" for n in sorted(names))
                warnings.append(
                    ChecklistWarning(
                        ident,
                        "env-invalid",
                        f"names {listed} but does not say what an invalid or unset value does",
                    )
                )
        for rule in RULES:
            hits = {w for w in rule.triggers if w in low}
            if not hits:
                continue
            words = set(rule.triggers) if rule.topic else hits
            same = {other for other in ids if any(w in lows[other] for w in words)}
            if not answered(rule.answers, same, lows):
                if rule.topic:
                    topic_hits.setdefault(rule.code, []).append(ident)
                else:
                    warnings.append(ChecklistWarning(ident, rule.code, rule.message))
    # A topic check warns once, naming every rule it applies to.
    for rule in RULES:
        if rule.code in topic_hits:
            warnings.append(
                ChecklistWarning(", ".join(topic_hits[rule.code]), rule.code, rule.message)
            )
    return warnings


__all__ = ["ENV_ANSWERS", "RULES", "ChecklistRule", "ChecklistWarning", "pack_checklist"]
