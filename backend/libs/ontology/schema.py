"""ECIP Core Ontology (v1.0) — aligned with SRS v1.1 & TADD Section 8.

Defines canonical entity types, directed relationship types, verification
statuses, and validation helpers. Keeps core ontology independent of any
single connector, LLM, or graph database.
"""
from __future__ import annotations

from enum import Enum
from typing import FrozenSet


ONTOLOGY_VERSION = "core-1.0"


class EntityType(str, Enum):
    # Core organizational
    ORGANIZATION = "Organization"
    WORKSPACE = "Workspace"
    PROJECT = "Project"
    TEAM = "Team"

    # Core technology
    APPLICATION = "Application"
    SERVICE = "Service"
    MODULE = "Module"
    COMPONENT = "Component"
    REPOSITORY = "Repository"
    BRANCH = "Branch"
    COMMIT = "Commit"
    FILE = "File"
    CLASS = "Class"
    INTERFACE = "Interface"
    FUNCTION = "Function"
    METHOD = "Method"
    PACKAGE = "Package"
    API = "API"
    ENDPOINT = "Endpoint"
    EVENT = "Event"
    TOPIC = "Topic"
    SCHEMA = "Schema"
    TABLE = "Table"
    COLUMN = "Column"
    TEST = "Test"
    LIBRARY = "Library"

    # Core business context
    BUSINESS_CAPABILITY = "BusinessCapability"
    BUSINESS_PROCESS = "BusinessProcess"
    BUSINESS_REQUIREMENT = "BusinessRequirement"
    POLICY = "Policy"
    DECISION = "Decision"

    # Source entities
    JIRA_PROJECT = "JiraProject"
    JIRA_ISSUE = "JiraIssue"
    DOCUMENT = "Document"
    DOCUMENT_CHUNK = "DocumentChunk"
    OPENAPI_SPEC = "OpenAPISpec"
    SOURCE_EVIDENCE = "SourceEvidence"


class RelationshipType(str, Enum):
    CONTAINS = "CONTAINS"
    IMPLEMENTS = "IMPLEMENTS"
    CALLS = "CALLS"
    INSTANTIATES = "INSTANTIATES"
    HTTP_CALLS = "HTTP_CALLS"
    DEPENDS_ON = "DEPENDS_ON"
    PUBLISHES = "PUBLISHES"
    CONSUMES = "CONSUMES"
    READS_FROM = "READS_FROM"
    WRITES_TO = "WRITES_TO"
    TESTS = "TESTS"
    REFERENCES = "REFERENCES"
    OWNED_BY = "OWNED_BY"
    DOCUMENTED_BY = "DOCUMENTED_BY"
    LINKED_TO = "LINKED_TO"
    RELATES_TO = "RELATES_TO"


class VerificationStatus(str, Enum):
    VERIFIED = "VERIFIED"
    INFERRED = "INFERRED"
    HUMAN_CONFIRMED = "HUMAN_CONFIRMED"
    STALE = "STALE"
    CONFLICTED = "CONFLICTED"


class ImpactCategory(str, Enum):
    DIRECT_VERIFIED = "DIRECT_VERIFIED"
    TRANSITIVE_VERIFIED = "TRANSITIVE_VERIFIED"
    POSSIBLE = "POSSIBLE"
    STALE = "STALE"
    UNKNOWN = "UNKNOWN"


class SnapshotStatus(str, Enum):
    BUILDING = "BUILDING"
    VALIDATING = "VALIDATING"
    READY = "READY"
    PUBLISHED = "PUBLISHED"
    RETAINED = "RETAINED"
    FAILED = "FAILED"
    DELETING = "DELETING"
    DELETED = "DELETED"


class Role(str, Enum):
    OWNER = "Owner"
    ADMIN = "Admin"
    MAINTAINER = "Maintainer"
    DEVELOPER = "Developer"
    VIEWER = "Viewer"


DEPENDENCY_TRAVERSAL_ALLOWLIST: FrozenSet[str] = frozenset({
    RelationshipType.CONTAINS.value,
    RelationshipType.IMPLEMENTS.value,
    RelationshipType.CALLS.value,
    RelationshipType.INSTANTIATES.value,
    RelationshipType.HTTP_CALLS.value,
    RelationshipType.DEPENDS_ON.value,
    RelationshipType.PUBLISHES.value,
    RelationshipType.CONSUMES.value,
    RelationshipType.READS_FROM.value,
    RelationshipType.WRITES_TO.value,
    RelationshipType.TESTS.value,
    RelationshipType.REFERENCES.value,
    RelationshipType.OWNED_BY.value,
    RelationshipType.DOCUMENTED_BY.value,
    RelationshipType.LINKED_TO.value,
    RelationshipType.RELATES_TO.value,
})


def make_canonical_key(
    tenant_id: str,
    source_system: str,
    kind: str,
    stable_identifier: str,
) -> str:
    """Build a deterministic canonical entity key (display names are never merge keys)."""
    return f"{tenant_id}::{source_system.lower()}::{kind.lower()}::{stable_identifier.strip().lower()}"
