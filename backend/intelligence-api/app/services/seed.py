"""Synthetic demo workspace seed so local ECIP works immediately out-of-the-box.

Creates:
- Demo Organization: Acme Enterprise
- Demo Admin User: admin@ecip.local / ecip1234
- Workspace: Platform Engineering
- Project: Payments Platform
- Connected GitHub repo + Jira Cloud + uploaded design docs
- Published Graph Snapshot v1 with realistic multi-service dependencies,
  API endpoints, events, database tables, tests, Jira requirements, and evidence!
"""
from __future__ import annotations

import hashlib
import json
import uuid

from app.core.config import PARSER_BUNDLE_VERSION
from app.core.security import hash_password
from app.db.database import connect_db
from app.services.stores import graph_repo, vector_repo
from libs.contracts.models import utc_now_iso
from libs.ontology.schema import (
    ONTOLOGY_VERSION,
    EntityType,
    RelationshipType,
    Role,
    SnapshotStatus,
    VerificationStatus,
    make_canonical_key,
)


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def seed_demo_data() -> None:
    now = utc_now_iso()
    with connect_db() as conn:
        existing = conn.execute(
            "SELECT id FROM organizations WHERE slug=?", ("acme-enterprise",)
        ).fetchone()
        if existing:
            return

        tenant_id = "org_acme_demo"
        user_id = "usr_admin_demo"
        workspace_id = "ws_platform_demo"
        project_id = "proj_payments_demo"
        snapshot_id = "snap_v1_demo"
        conn_gh_id = "conn_github_demo"
        conn_jira_id = "conn_jira_demo"
        repo_orders_id = "repo_orders_svc"
        repo_pay_id = "repo_payments_svc"
        repo_web_id = "repo_checkout_web"

        conn.execute(
            "INSERT INTO organizations (id, name, slug, status, created_at) VALUES (?, ?, ?, 'active', ?)",
            (tenant_id, "Acme Enterprise", "acme-enterprise", now),
        )
        conn.execute(
            "INSERT INTO users (id, email_normalized, display_name, password_hash, status, created_at) VALUES (?, ?, ?, ?, 'active', ?)",
            (user_id, "admin@ecip.local", "Alex Architect", hash_password("ecip1234"), now),
        )
        conn.execute(
            "INSERT INTO organization_memberships (organization_id, user_id, role, status, created_at) VALUES (?, ?, ?, 'active', ?)",
            (tenant_id, user_id, Role.OWNER.value, now),
        )
        conn.execute(
            "INSERT INTO workspaces (id, tenant_id, name, description, status, created_at) VALUES (?, ?, ?, ?, 'active', ?)",
            (workspace_id, tenant_id, "Platform Engineering", "Core commerce and payments engineering context", now),
        )
        conn.execute(
            "INSERT INTO projects (id, tenant_id, workspace_id, name, description, context_settings_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                project_id,
                tenant_id,
                workspace_id,
                "Payments Platform",
                "Checkout, Order Orchestration, Payment Settlement, and Ledger services",
                json.dumps({"max_depth": 4, "retention_snapshots": 3}),
                now,
            ),
        )
        conn.execute(
            "INSERT INTO project_memberships (project_id, user_id, tenant_id, role_override, status) VALUES (?, ?, ?, ?, 'active')",
            (project_id, user_id, tenant_id, Role.OWNER.value),
        )

        # Source connections (secret_ref only — never plaintext credentials)
        conn.execute(
            """INSERT INTO source_connections
               (id, tenant_id, project_id, provider, name, auth_type, secret_ref, config_json, status, last_sync_at, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'connected', ?, ?)""",
            (
                conn_gh_id, tenant_id, project_id, "github", "Acme GitHub Org (PAT)",
                "fine_grained_pat", "local-vault://github/acme-pat",
                json.dumps({"org": "acme-corp", "read_only": True}), now, now,
            ),
        )
        conn.execute(
            """INSERT INTO source_connections
               (id, tenant_id, project_id, provider, name, auth_type, secret_ref, config_json, status, last_sync_at, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'connected', ?, ?)""",
            (
                conn_jira_id, tenant_id, project_id, "jira", "Acme Jira Cloud",
                "api_token", "local-vault://jira/acme-token",
                json.dumps({"site": "acme-corp.atlassian.net", "project_key": "PAY"}), now, now,
            ),
        )

        # Repositories
        repos = [
            (repo_orders_id, "1001", "acme-corp/orders-service", "main", "a1b2c3d4"),
            (repo_pay_id, "1002", "acme-corp/payments-service", "main", "e5f6a7b8"),
            (repo_web_id, "1003", "acme-corp/checkout-web", "main", "c9d0e1f2"),
        ]
        for rid, prid, fname, branch, sha in repos:
            conn.execute(
                """INSERT INTO repositories
                   (id, tenant_id, project_id, connection_id, provider_repo_id, full_name, default_branch, last_commit_sha, selected, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 'indexed', ?)""",
                (rid, tenant_id, project_id, conn_gh_id, prid, fname, branch, sha, now),
            )
    # Commit relational rows before writing to graph_repo/vector_repo adapters

    # Entities (written via graph adapter outside open relational transaction)
    ent_defs = [
        ("ent_checkout_web", EntityType.SERVICE.value, "checkout-web", "github", repo_web_id, {"runtime": "React + TypeScript", "owner": "Checkout Team"}),
        ("ent_orders_svc", EntityType.SERVICE.value, "orders-service", "github", repo_orders_id, {"runtime": "Java 21 / Spring Boot", "owner": "Orders Team"}),
        ("ent_payments_svc", EntityType.SERVICE.value, "payments-service", "github", repo_pay_id, {"runtime": "Python 3 / FastAPI", "owner": "Payments Team"}),
        ("ent_fraud_svc", EntityType.SERVICE.value, "fraud-check-service", "github", repo_pay_id, {"runtime": "Python 3", "owner": "Risk Team"}),
        ("ent_ep_create_order", EntityType.ENDPOINT.value, "POST /api/v1/orders", "github", repo_orders_id, {"method": "POST", "path": "/api/v1/orders"}),
        ("ent_ep_charge", EntityType.ENDPOINT.value, "POST /api/v1/payments/charge", "github", repo_pay_id, {"method": "POST", "path": "/api/v1/payments/charge"}),
        ("ent_ep_refund", EntityType.ENDPOINT.value, "POST /api/v1/payments/refund", "github", repo_pay_id, {"method": "POST", "path": "/api/v1/payments/refund"}),
        ("ent_topic_order_created", EntityType.EVENT.value, "order.created.v1", "github", repo_orders_id, {"broker": "Kafka", "schema": "Avro"}),
        ("ent_topic_payment_settled", EntityType.EVENT.value, "payment.settled.v1", "github", repo_pay_id, {"broker": "Kafka", "schema": "Avro"}),
        ("ent_tbl_payments", EntityType.TABLE.value, "payments_ledger", "github", repo_pay_id, {"engine": "PostgreSQL", "schema": "public"}),
        ("ent_test_charge", EntityType.TEST.value, "test_charge_idempotency", "github", repo_pay_id, {"framework": "pytest", "path": "tests/test_charge.py"}),
        ("ent_test_order_flow", EntityType.TEST.value, "OrderCheckoutIntegrationTest", "github", repo_orders_id, {"framework": "JUnit5", "path": "src/test/OrderCheckoutIntegrationTest.java"}),
        ("ent_jira_pay_142", EntityType.JIRA_ISSUE.value, "PAY-142: Idempotent Payment Retry", "jira", conn_jira_id, {"issue_key": "PAY-142", "status": "In Progress"}),
        ("ent_doc_rfc", EntityType.DOCUMENT.value, "RFC-019-Payment-Retries.md", "document", "doc_rfc_019", {"format": "md", "summary": "Idempotency key design for payment charges"}),
        ("ent_team_payments", EntityType.TEAM.value, "Payments Team", "github", repo_pay_id, {"channel": "#team-payments"}),
    ]

    for eid, etype, name, src_sys, res_id, attrs in ent_defs:
        graph_repo.upsert_entity({
            "entity_id": eid,
            "tenant_id": tenant_id,
            "project_id": project_id,
            "graph_version_id": snapshot_id,
            "canonical_key": make_canonical_key(tenant_id, src_sys, etype, eid),
            "entity_type": etype,
            "display_name": name,
            "source_system": src_sys,
            "source_resource_id": res_id,
            "source_external_id": name,
            "source_version": "e5f6a7b8" if res_id == repo_pay_id else "a1b2c3d4",
            "freshness_state": "current",
            "parser_version": PARSER_BUNDLE_VERSION,
            "attributes": attrs,
            "created_at": now,
        })

    # Evidence records
    ev_defs = [
        ("ev_web_order", "github", repo_web_id, "acme-corp/checkout-web", "src/api/ordersClient.ts", 14, 28, "c9d0e1f2", "export async function submitOrder(payload) { return fetch('/api/v1/orders', { method: 'POST', body: JSON.stringify(payload) }); }", "tree-sitter-ts"),
        ("ev_order_pay", "github", repo_orders_id, "acme-corp/orders-service", "src/main/java/PaymentClient.java", 42, 61, "a1b2c3d4", "public ChargeResult chargeOrder(ChargeReq req) { return restTemplate.postForObject(paymentsUrl + '/api/v1/payments/charge', req, ChargeResult.class); }", "tree-sitter-java"),
        ("ev_order_event", "github", repo_orders_id, "acme-corp/orders-service", "src/main/java/OrderPublisher.java", 18, 35, "a1b2c3d4", "kafkaTemplate.send(\"order.created.v1\", order.getId(), eventPayload);", "tree-sitter-java"),
        ("ev_pay_consume", "github", repo_pay_id, "acme-corp/payments-service", "app/consumers/order_consumer.py", 9, 27, "e5f6a7b8", "@consumer.subscribe('order.created.v1')\ndef handle_order_created(event): return payment_service.prepare_charge(event)", "python-ast"),
        ("ev_pay_charge", "github", repo_pay_id, "acme-corp/payments-service", "app/api/payments.py", 22, 48, "e5f6a7b8", "@router.post('/api/v1/payments/charge')\ndef charge_payment(req: ChargeRequest): return ledger.record_charge(req.idempotency_key, req.amount)", "python-ast"),
        ("ev_pay_db", "github", repo_pay_id, "acme-corp/payments-service", "app/db/ledger.py", 11, 29, "e5f6a7b8", "INSERT INTO payments_ledger (id, idempotency_key, amount, status) VALUES (?, ?, ?, 'SETTLED')", "python-ast"),
        ("ev_pay_settle", "github", repo_pay_id, "acme-corp/payments-service", "app/events/publisher.py", 5, 19, "e5f6a7b8", "producer.publish(topic='payment.settled.v1', payload=event.dict())", "python-ast"),
        ("ev_test_charge", "github", repo_pay_id, "acme-corp/payments-service", "tests/test_charge.py", 1, 22, "e5f6a7b8", "def test_charge_idempotency(): res1 = charge_payment(req); res2 = charge_payment(req); assert res1.id == res2.id", "python-ast"),
        ("ev_jira_142", "jira", conn_jira_id, "PAY-142", "issues/PAY-142", 1, 1, "2026-12-20T10:00:00Z", "PAY-142: Ensure POST /api/v1/payments/charge accepts Idempotency-Key header and prevents duplicate charges.", "jira-cloud"),
        ("ev_doc_rfc", "document", "doc_rfc_019", "RFC-019-Payment-Retries.md", "RFC-019-Payment-Retries.md", 1, 15, "sha256-rfc019", "# RFC-019: Payment Retry Strategy\nAll outbound charge requests must supply an Idempotency-Key stored in payments_ledger.", "doc-markdown"),
        ("ev_fraud_inferred", "github", repo_pay_id, "acme-corp/payments-service", "app/services/risk.py", 3, 18, "e5f6a7b8", "FRAUD_CHECK_URL = os.getenv('FRAUD_SERVICE_URL') # dynamic endpoint resolution", "heuristic-resolver"),
    ]

    with connect_db() as conn:
        for evid, stype, res_id, ext_id, fpath, ls, le, ver, excerpt, extractor in ev_defs:
            conn.execute(
                """INSERT INTO source_evidence
                   (evidence_id, tenant_id, project_id, source_type, source_resource_id, external_source_id,
                    source_version, locator_json, excerpt, content_hash, extractor, extractor_version, observed_at, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'current')""",
                (
                    evid, tenant_id, project_id, stype, res_id, ext_id, ver,
                    json.dumps({"repository": ext_id, "path": fpath, "line_start": ls, "line_end": le}),
                    excerpt, _sha(excerpt), extractor, PARSER_BUNDLE_VERSION, now,
                ),
            )

    for evid, stype, res_id, ext_id, fpath, ls, le, ver, excerpt, _extractor in ev_defs:
        vector_repo.upsert_chunk({
            "chunk_id": f"chk_{evid}",
            "tenant_id": tenant_id,
            "project_id": project_id,
            "graph_version_id": snapshot_id,
            "source_type": stype,
            "source_resource_id": res_id,
            "file_path": fpath,
            "symbol_fqn": f"{ext_id}::{fpath}",
            "language": "python" if fpath.endswith(".py") else ("java" if fpath.endswith(".java") else ("typescript" if fpath.endswith(".ts") else "markdown")),
            "chunk_type": "symbol" if stype == "github" else ("issue" if stype == "jira" else "doc_section"),
            "line_start": ls,
            "line_end": le,
            "source_version": ver,
            "evidence_id": evid,
            "text": excerpt,
            "metadata": {"repository": ext_id},
        })

    # Relationships
    rel_defs = [
        ("rel_web_calls_order_ep", "ent_checkout_web", "ent_ep_create_order", RelationshipType.CALLS.value, VerificationStatus.VERIFIED.value, ["ev_web_order"], repo_web_id, 0.99),
        ("rel_orders_impl_ep", "ent_orders_svc", "ent_ep_create_order", RelationshipType.IMPLEMENTS.value, VerificationStatus.VERIFIED.value, ["ev_order_pay"], repo_orders_id, 1.0),
        ("rel_orders_calls_charge", "ent_orders_svc", "ent_ep_charge", RelationshipType.CALLS.value, VerificationStatus.VERIFIED.value, ["ev_order_pay"], repo_orders_id, 0.98),
        ("rel_pay_impl_charge", "ent_payments_svc", "ent_ep_charge", RelationshipType.IMPLEMENTS.value, VerificationStatus.VERIFIED.value, ["ev_pay_charge"], repo_pay_id, 1.0),
        ("rel_pay_impl_refund", "ent_payments_svc", "ent_ep_refund", RelationshipType.IMPLEMENTS.value, VerificationStatus.VERIFIED.value, ["ev_pay_charge"], repo_pay_id, 0.95),
        ("rel_orders_pub_created", "ent_orders_svc", "ent_topic_order_created", RelationshipType.PUBLISHES.value, VerificationStatus.VERIFIED.value, ["ev_order_event"], repo_orders_id, 1.0),
        ("rel_pay_con_created", "ent_payments_svc", "ent_topic_order_created", RelationshipType.CONSUMES.value, VerificationStatus.VERIFIED.value, ["ev_pay_consume"], repo_pay_id, 1.0),
        ("rel_pay_writes_tbl", "ent_payments_svc", "ent_tbl_payments", RelationshipType.WRITES_TO.value, VerificationStatus.VERIFIED.value, ["ev_pay_db"], repo_pay_id, 1.0),
        ("rel_pay_pub_settled", "ent_payments_svc", "ent_topic_payment_settled", RelationshipType.PUBLISHES.value, VerificationStatus.VERIFIED.value, ["ev_pay_settle"], repo_pay_id, 1.0),
        ("rel_test_charge_ep", "ent_test_charge", "ent_ep_charge", RelationshipType.TESTS.value, VerificationStatus.VERIFIED.value, ["ev_test_charge"], repo_pay_id, 1.0),
        ("rel_test_order_svc", "ent_test_order_flow", "ent_orders_svc", RelationshipType.TESTS.value, VerificationStatus.VERIFIED.value, ["ev_order_pay"], repo_orders_id, 0.95),
        ("rel_jira_refs_charge", "ent_jira_pay_142", "ent_ep_charge", RelationshipType.REFERENCES.value, VerificationStatus.VERIFIED.value, ["ev_jira_142"], conn_jira_id, 0.96),
        ("rel_doc_docs_pay", "ent_payments_svc", "ent_doc_rfc", RelationshipType.DOCUMENTED_BY.value, VerificationStatus.HUMAN_CONFIRMED.value, ["ev_doc_rfc"], "doc_rfc_019", 1.0),
        ("rel_pay_calls_fraud", "ent_payments_svc", "ent_fraud_svc", RelationshipType.CALLS.value, VerificationStatus.INFERRED.value, ["ev_fraud_inferred"], repo_pay_id, 0.62),
        ("rel_pay_owned_by", "ent_payments_svc", "ent_team_payments", RelationshipType.OWNED_BY.value, VerificationStatus.VERIFIED.value, ["ev_pay_charge"], repo_pay_id, 1.0),
    ]

    for rel_id, src, tgt, rtype, vstatus, ev_ids, res_id, conf in rel_defs:
        graph_repo.upsert_relationship({
            "relationship_id": rel_id,
            "tenant_id": tenant_id,
            "project_id": project_id,
            "graph_version_id": snapshot_id,
            "source_entity_id": src,
            "target_entity_id": tgt,
            "relationship_type": rtype,
            "verification_status": vstatus,
            "evidence_ids": ev_ids,
            "source_resource_id": res_id,
            "extractor_name": "demo-seed",
            "extractor_version": PARSER_BUNDLE_VERSION,
            "source_version": "e5f6a7b8",
            "observed_at": now,
            "last_verified_at": now,
            "confidence": conf,
        })

    # Published snapshot + active pointer + sample job + audit
    with connect_db() as conn:
        conn.execute(
            """INSERT INTO graph_snapshots
               (id, tenant_id, project_id, version_no, status, source_manifest_json,
                ontology_version, parser_version, entity_count, relationship_count, created_at, published_at)
               VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                snapshot_id, tenant_id, project_id, SnapshotStatus.PUBLISHED.value,
                json.dumps({"repositories": [r[2] for r in repos], "jira_projects": ["PAY"], "documents": ["RFC-019-Payment-Retries.md"]}),
                ONTOLOGY_VERSION, PARSER_BUNDLE_VERSION, len(ent_defs), len(rel_defs), now, now,
            ),
        )
        conn.execute(
            """INSERT INTO project_active_graph (project_id, tenant_id, active_graph_snapshot_id, authz_version, updated_at)
               VALUES (?, ?, ?, 1, ?)""",
            (project_id, tenant_id, snapshot_id, now),
        )
        conn.execute(
            """INSERT INTO ingestion_jobs
               (id, tenant_id, project_id, source_connection_id, source_resource_id, job_type, idempotency_key,
                status, progress, summary_json, attempts, started_at, completed_at, created_at)
               VALUES (?, ?, ?, ?, ?, 'github_initial_sync', ?, 'COMPLETED', 100, ?, 1, ?, ?, ?)""",
            (
                "job_seed_v1", tenant_id, project_id, conn_gh_id, repo_pay_id,
                "demo:payments-platform:v1:initial",
                json.dumps({"entities": len(ent_defs), "relationships": len(rel_defs), "chunks": len(ev_defs)}),
                now, now, now,
            ),
        )
        conn.execute(
            """INSERT INTO audit_events (id, tenant_id, actor_id, action, resource_type, resource_id, metadata_json, timestamp)
               VALUES (?, ?, ?, 'graph_snapshot.published', 'graph_snapshot', ?, ?, ?)""",
            (str(uuid.uuid4()), tenant_id, user_id, snapshot_id, json.dumps({"version_no": 1}), now),
        )
