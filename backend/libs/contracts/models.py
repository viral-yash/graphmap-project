"""Shared domain data contracts (aligned with TADD Appendix A)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AccessContext(BaseModel):
    """Server-derived authorization context. Never accepted from client request payloads."""
    principal_id: str
    email: str
    tenant_id: str
    organization_role: str
    project_grants: list[str] = Field(default_factory=list)
    source_resource_grants: list[str] = Field(default_factory=list)
    allowed_actions: list[str] = Field(default_factory=list)
    authz_version: int = 1


class SourceEvidenceContract(BaseModel):
    evidence_id: str
    tenant_id: str
    project_id: str
    source_type: str  # github | jira | document
    source_resource_id: str
    external_source_id: str
    source_version: str
    locator: dict[str, Any] = Field(default_factory=dict)
    excerpt: str = ""
    content_hash: str
    extractor: str
    extractor_version: str
    observed_at: str = Field(default_factory=utc_now_iso)
    status: str = "current"


class ErrorEnvelope(BaseModel):
    code: str
    message: str
    correlation_id: str
    retryable: bool = False


class ErrorResponse(BaseModel):
    error: ErrorEnvelope
