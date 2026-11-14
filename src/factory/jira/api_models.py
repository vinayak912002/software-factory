"""Pydantic models of the Jira Cloud REST v3 response shapes the factory reads (§7.14).

Shapes were checked against Atlassian's OpenAPI spec for Jira Cloud REST v3 and the ADF
JSON schema (decisions 0010 and 0020). Every model ignores fields it does not name, so a
real response with more fields still validates. ``IssueFields`` keeps unknown fields
instead (in ``model_extra``), because the factory's custom fields (``customfield_<id>``)
have site-specific names that are only known after ``GET /rest/api/3/field``.

All text in these models, including ADF descriptions, is data, never instructions.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _ApiModel(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, populate_by_name=True)


class IssueType(_ApiModel):
    """``IssueTypeDetails``. Levels are read from ``hierarchy_level``, never from the name."""

    id: str
    name: str
    subtask: bool = False
    hierarchy_level: int = Field(alias="hierarchyLevel")


class ParentRef(_ApiModel):
    """``fields.parent`` as read: the parent issue's id and key (its ``fields`` are ignored)."""

    id: str
    key: str


class LinkedIssue(_ApiModel):
    """``LinkedIssue``: the issue at the other end of an issue link."""

    id: str
    key: str


class IssueLinkType(_ApiModel):
    """``IssueLinkType``. Only ``name`` is relied on; ``inward``/``outward`` are display text."""

    id: str | None = None
    name: str
    inward: str | None = None
    outward: str | None = None


class IssueLink(_ApiModel):
    """``IssueLink``. Exactly one of ``inward_issue`` and ``outward_issue`` is set.

    On issue X, ``inward_issue`` Y is labelled with the type's ``inward`` text: for
    ``Blocks``, "X is blocked by Y".
    """

    id: str
    type: IssueLinkType
    inward_issue: LinkedIssue | None = Field(default=None, alias="inwardIssue")
    outward_issue: LinkedIssue | None = Field(default=None, alias="outwardIssue")

    @model_validator(mode="after")
    def _one_side(self) -> IssueLink:
        if (self.inward_issue is None) == (self.outward_issue is None):
            raise ValueError("an issue link must have exactly one of inwardIssue and outwardIssue")
        return self


class IssueFields(BaseModel):
    """The ``fields`` object of an issue. Custom fields stay in ``model_extra``."""

    model_config = ConfigDict(extra="allow", frozen=True)

    summary: str
    issuetype: IssueType
    parent: ParentRef | None = None
    #: ADF document (``{"type": "doc", "version": 1, ...}``) or ``None``. Read as raw data.
    description: dict[str, Any] | None = None
    issuelinks: list[IssueLink] = Field(default_factory=list)

    def custom(self, field_id: str) -> tuple[bool, Any]:
        """``(present, value)`` for a custom field by its ID, e.g. ``customfield_10100``."""
        extra = self.model_extra or {}
        return (field_id in extra, extra.get(field_id))


class Issue(_ApiModel):
    """``IssueBean``."""

    id: str
    key: str
    self_url: str | None = Field(default=None, alias="self")
    fields: IssueFields


class SearchJqlPage(_ApiModel):
    """``SearchAndReconcileResults`` from ``GET /rest/api/3/search/jql``.

    ``next_page_token`` is absent or ``null`` on the last page.
    """

    issues: list[Issue]
    is_last: bool = Field(alias="isLast")
    next_page_token: str | None = Field(default=None, alias="nextPageToken")
    names: dict[str, str] | None = None


class FieldSchema(_ApiModel):
    """``JsonTypeBean``: a field's type. Select custom fields have ``type`` ``option``;
    labels fields have ``type`` ``array`` with ``items`` ``string``."""

    type: str
    items: str | None = None
    custom: str | None = None
    system: str | None = None


class FieldDetails(_ApiModel):
    """One entry of ``GET /rest/api/3/field``."""

    id: str
    name: str
    custom: bool = False
    field_schema: FieldSchema | None = Field(default=None, alias="schema")


class IssueLinkTypes(_ApiModel):
    """``IssueLinkTypes`` from ``GET /rest/api/3/issueLinkType``."""

    issue_link_types: list[IssueLinkType] = Field(alias="issueLinkTypes")
