"""Unit tests for security, logging, exceptions, ontology, storage, parsers, and adapters."""
from __future__ import annotations

import json
import logging
import sys
import tempfile
import time
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "backend"))
sys.path.insert(0, str(_ROOT / "backend" / "intelligence-api"))

from app.core.exceptions import ECIPError  # noqa: E402
from app.core.logging_config import JSONLogFormatter, correlation_id_var  # noqa: E402
from app.core.security import (  # noqa: E402
    create_access_token,
    decode_access_token,
    generate_mcp_token,
    hash_mcp_token,
    hash_password,
    verify_password,
)
from app.parsers.code_parser import (  # noqa: E402
    parse_document_content,
    parse_generic_code_or_text,
    parse_python_file,
)
from libs.adapters.graph.repository import LocalGraphRepository  # noqa: E402
from libs.adapters.storage.object_store import LocalObjectStorageAdapter  # noqa: E402
from libs.adapters.vector.repository import LocalVectorRepository  # noqa: E402
from libs.ontology.schema import EntityType, RelationshipType, VerificationStatus, make_canonical_key  # noqa: E402


def test_password_hashing_and_verification():
    hashed = hash_password("StrongPass123!")
    assert hashed.startswith("pbkdf2_sha256$")
    assert verify_password("StrongPass123!", hashed) is True
    assert verify_password("WrongPass!", hashed) is False
    assert verify_password("x", "invalid-format") is False
    assert verify_password("x", "md5$salt$hash") is False


def test_access_token_roundtrip_tamper_and_expiry():
    tok = create_access_token({"sub": "u1", "tenant_id": "t1"}, ttl_seconds=60)
    claims = decode_access_token(tok)
    assert claims is not None
    assert claims["sub"] == "u1"
    assert claims["tenant_id"] == "t1"

    # Java Control Plane pipe-delimited token compatibility (userId|tenantId|role|iat|exp)
    import base64
    import hashlib
    import hmac as _hmac
    from app.core.config import TOKEN_SECRET

    now = int(time.time())
    pipe_payload = f"usr_cp1|org_cp1|Owner|{now}|{now + 60}"
    body_cp = base64.urlsafe_b64encode(pipe_payload.encode("utf-8")).rstrip(b"=").decode("ascii")
    sig_cp = base64.urlsafe_b64encode(
        _hmac.new(TOKEN_SECRET.encode("utf-8"), body_cp.encode("ascii"), hashlib.sha256).digest()
    ).rstrip(b"=").decode("ascii")
    cp_claims = decode_access_token(f"{body_cp}.{sig_cp}")
    assert cp_claims is not None
    assert cp_claims["sub"] == "usr_cp1"
    assert cp_claims["tenant_id"] == "org_cp1"
    assert cp_claims["role"] == "Owner"

    # Tampered signature rejected
    body, sig = tok.split(".")
    assert decode_access_token(f"{body}.bad_{sig}") is None
    assert decode_access_token("not-a-token") is None

    # Expired token rejected
    expired = create_access_token({"sub": "u1", "tenant_id": "t1"}, ttl_seconds=-1)
    assert decode_access_token(expired) is None


def test_mcp_token_generation():
    raw, hashed = generate_mcp_token()
    assert raw.startswith("ecip_mcp_")
    assert hash_mcp_token(raw) == hashed


def test_json_log_formatter_redacts_and_includes_correlation_id():
    formatter = JSONLogFormatter()
    tok = correlation_id_var.set("corr-123")
    try:
        rec = logging.LogRecord(
            name="ecip.test",
            level=logging.INFO,
            pathname="x.py",
            lineno=1,
            msg="hello",
            args=(),
            exc_info=None,
        )
        rec.method = "GET"
        rec.path = "/health"
        rec.status_code = 200
        rec.password = "should-not-leak"  # type: ignore[attr-defined]
        out = json.loads(formatter.format(rec))
        assert out["correlation_id"] == "corr-123"
        assert out["method"] == "GET"
        assert out["status_code"] == 200
        assert "password" not in out
    finally:
        correlation_id_var.reset(tok)


def test_ecip_error_attributes():
    err = ECIPError("RATE_LIMIT", "Slow down", status_code=429, retryable=True)
    assert err.code == "RATE_LIMIT"
    assert err.status_code == 429
    assert err.retryable is True


def test_canonical_key_deterministic():
    k1 = make_canonical_key("t1", "GitHub", "Service", " Payments ")
    k2 = make_canonical_key("t1", "github", "service", "payments")
    assert k1 == k2


def test_object_storage_put_get_delete_and_path_traversal():
    with tempfile.TemporaryDirectory() as tmp:
        store = LocalObjectStorageAdapter(tmp)
        key, checksum = store.put_object("tenants/t1/doc.txt", b"hello world")
        assert len(checksum) == 64
        assert store.get_object(key) == b"hello world"
        store.delete_object(key)
        with pytest.raises(FileNotFoundError):
            store.get_object(key)
        with pytest.raises(ValueError):
            store.put_object("../escape.txt", b"bad")


def test_python_parser_extracts_symbols_routes_imports_tests_and_handles_syntax_error():
    code = """
from fastapi import APIRouter

class PaymentService:
    pass

@router.post('/api/v1/charge')
def charge():
    return True

def test_charge():
    assert charge() is True
"""
    res = parse_python_file(
        tenant_id="t1", project_id="p1", graph_version_id="s1",
        repo_id="r1", repo_name="org/repo", rel_path="tests/test_payments.py",
        content=code, commit_sha="abc123",
    )
    types = {e["entity_type"] for e in res["entities"]}
    assert EntityType.FILE.value in types
    assert EntityType.CLASS.value in types
    assert EntityType.ENDPOINT.value in types
    assert EntityType.TEST.value in types
    assert EntityType.PACKAGE.value in types
    assert len(res["relationships"]) >= 3
    assert len(res["chunks"]) >= 2

    bad = parse_python_file(
        tenant_id="t1", project_id="p1", graph_version_id="s1",
        repo_id="r1", repo_name="org/repo", rel_path="broken.py",
        content="def broken(:\n  pass", commit_sha="abc123",
    )
    assert "warning" in bad


def test_generic_code_and_document_parsers():
    js = "export class OrderClient {}\nexport function sendOrder() { return true; }\n"
    res = parse_generic_code_or_text(
        tenant_id="t1", project_id="p1", graph_version_id="s1",
        repo_id="r1", repo_name="org/web", rel_path="src/client.ts",
        content=js, language="typescript", commit_sha="sha1",
    )
    assert any(e["display_name"] == "OrderClient" for e in res["entities"])
    assert any(e["display_name"] == "sendOrder" for e in res["entities"])

    md = parse_document_content(
        tenant_id="t1", project_id="p1", graph_version_id="s1",
        document_id="d1", filename="arch.md", fmt="md",
        raw_bytes=b"# Architecture\nService overview.", checksum="chk1",
    )
    assert len(md["chunks"]) == 1

    js_doc = parse_document_content(
        tenant_id="t1", project_id="p1", graph_version_id="s1",
        document_id="d2", filename="bad.json", fmt="json",
        raw_bytes=b"{invalid json", checksum="chk2",
    )
    assert "Invalid JSON" in (js_doc["warning"] or "")

    good_json = parse_document_content(
        tenant_id="t1", project_id="p1", graph_version_id="s1",
        document_id="d3", filename="ok.json", fmt="json",
        raw_bytes=b'{"service":"orders"}', checksum="chk3",
    )
    assert good_json["warning"] is None

    pdf_doc = parse_document_content(
        tenant_id="t1", project_id="p1", graph_version_id="s1",
        document_id="d4", filename="spec.pdf", fmt="pdf",
        raw_bytes=b"%PDF-1.4 (Sample extracted text)", checksum="chk4",
    )
    assert len(pdf_doc["chunks"]) >= 1


def test_graph_and_vector_repositories_crud_traversal_and_delete():
    tmp = tempfile.mkdtemp(prefix="ecip_repo_unit_")
    db = Path(tmp) / "g.db"
    gr = LocalGraphRepository(db)
    vr = LocalVectorRepository(db)

    for eid, name in [("e1", "svc-a"), ("e2", "svc-b"), ("e3", "svc-c")]:
        gr.upsert_entity({
            "entity_id": eid, "tenant_id": "t1", "project_id": "p1",
            "graph_version_id": "s1", "canonical_key": f"k:{eid}",
            "entity_type": EntityType.SERVICE.value, "display_name": name,
            "source_system": "github", "source_resource_id": "r1",
            "created_at": "2026-01-01T00:00:00Z",
        })
    gr.upsert_relationship({
        "relationship_id": "rel1", "tenant_id": "t1", "project_id": "p1",
        "graph_version_id": "s1", "source_entity_id": "e1", "target_entity_id": "e2",
        "relationship_type": RelationshipType.CALLS.value,
        "verification_status": VerificationStatus.VERIFIED.value,
        "source_resource_id": "r1",
    })
    gr.upsert_relationship({
        "relationship_id": "rel2", "tenant_id": "t1", "project_id": "p1",
        "graph_version_id": "s1", "source_entity_id": "e2", "target_entity_id": "e3",
        "relationship_type": RelationshipType.CALLS.value,
        "verification_status": VerificationStatus.INFERRED.value,
        "source_resource_id": "r1",
    })

    trav = gr.traverse_dependencies("t1", "p1", "s1", "e1", direction="outbound", max_depth=3)
    assert len(trav["paths"]) == 2
    assert gr.traverse_dependencies("t1", "p1", "s1", "missing")["root"] is None

    # Cross-tenant isolation at repository layer
    assert gr.get_entity("t2", "p1", "s1", "e1") is None
    assert gr.list_entities("t2", "p1", "s1") == []

    vr.upsert_chunk({
        "chunk_id": "c1", "tenant_id": "t1", "project_id": "p1",
        "graph_version_id": "s1", "source_type": "github",
        "source_resource_id": "r1", "file_path": "svc/payment.py",
        "symbol_fqn": "svc/payment.py::charge", "text": "def charge(): pass",
    })
    assert len(vr.hybrid_search("t1", "p1", "s1", "charge", source_types=["github"])) == 1
    assert vr.hybrid_search("t2", "p1", "s1", "charge") == []
    assert vr.hybrid_search("t1", "p1", "s1", "nomatch") == []

    gr.delete_by_source("t1", "p1", "r1")
    vr.delete_by_source("t1", "p1", "r1")
    assert gr.list_entities("t1", "p1", "s1") == []
    assert vr.hybrid_search("t1", "p1", "s1", "charge") == []

    gr.delete_snapshot("t1", "p1", "s1")
    vr.delete_snapshot("t1", "p1", "s1")


def test_impl_vs_test_search_ranking_and_rrf():
    from libs.adapters.vector.embeddings import reciprocal_rank_fusion
    from libs.adapters.vector.repository import is_test_path, query_asks_for_tests

    assert is_test_path("tests/test_sdp_client.py") is True
    assert is_test_path("src/client/sdp.test.ts") is True
    assert is_test_path("layers/python/common_utils/sdp_client.py") is False
    assert query_asks_for_tests("update sdp client timeout") is False
    assert query_asks_for_tests("add unit test for sdp client") is True

    tmp = tempfile.mkdtemp(prefix="ecip_rank_unit_")
    vr = LocalVectorRepository(Path(tmp) / "v.db")
    vr.upsert_chunk({
        "chunk_id": "c_test", "tenant_id": "t1", "project_id": "p1",
        "graph_version_id": "s1", "source_type": "github",
        "source_resource_id": "r1", "file_path": "tests/test_sdp_client.py",
        "symbol_fqn": "tests/test_sdp_client.py::test_sdp_client",
        "text": "def test_sdp_client(): sdp_client = SdpClient()",
    })
    vr.upsert_chunk({
        "chunk_id": "c_impl", "tenant_id": "t1", "project_id": "p1",
        "graph_version_id": "s1", "source_type": "github",
        "source_resource_id": "r1", "file_path": "src/sdp_client.py",
        "symbol_fqn": "src/sdp_client.py::SdpClient",
        "text": "class SdpClient: pass",
    })
    ranked = vr.hybrid_search("t1", "p1", "s1", "sdp_client", dedupe_by_file=True, prefer_impl=True)
    assert len(ranked) == 2
    assert ranked[0]["file_path"] == "src/sdp_client.py"
    assert ranked[0]["is_test"] is False
    assert ranked[1]["is_test"] is True

    only_impl = vr.hybrid_search("t1", "p1", "s1", "sdp_client", include_tests=False)
    assert [r["file_path"] for r in only_impl] == ["src/sdp_client.py"]

    fused = reciprocal_rank_fusion([
        [{"chunk_id": "a"}, {"chunk_id": "b"}],
        [{"chunk_id": "b"}, {"chunk_id": "c"}],
    ])
    assert fused[0]["chunk_id"] == "b"
