"""Expanded integration & security tests for ECIP local backend (targeting 85%+ coverage)."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# Point tests at an isolated temporary SQLite DB and object store
_TMP = tempfile.mkdtemp(prefix="ecip_test_")
os.environ["ECIP_DATA_DIR"] = _TMP
os.environ["ECIP_DB_PATH"] = str(Path(_TMP) / "test.db")
os.environ["ECIP_OBJECT_STORE_DIR"] = str(Path(_TMP) / "objects")
os.environ["ECIP_AUTO_SEED_DEMO"] = "true"

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "backend"))
sys.path.insert(0, str(_ROOT / "backend" / "intelligence-api"))

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402


def _login_demo(client: TestClient) -> dict[str, str]:
    res = client.post("/api/v1/auth/login", json={"email": "admin@ecip.local", "password": "ecip1234"})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_health_ready_and_correlation_id_header():
    with TestClient(app) as client:
        h = client.get("/health", headers={"X-Correlation-ID": "trace-abc"})
        assert h.status_code == 200
        assert h.json()["mode"] == "local"
        assert h.headers["X-Correlation-ID"] == "trace-abc"
        assert client.get("/ready").status_code == 200


def test_error_envelope_on_auth_and_validation_failures():
    with TestClient(app) as client:
        unauth = client.get("/api/v1/projects")
        assert unauth.status_code == 401
        assert unauth.json()["error"]["code"] == "UNAUTHENTICATED"
        assert "correlation_id" in unauth.json()["error"]

        bad_tok = client.get("/api/v1/projects", headers={"Authorization": "Bearer bogus"})
        assert bad_tok.status_code == 401
        assert bad_tok.json()["error"]["code"] == "INVALID_TOKEN"

        bad_login = client.post("/api/v1/auth/login", json={"email": "admin@ecip.local", "password": "wrong"})
        assert bad_login.status_code == 401
        assert bad_login.json()["error"]["code"] == "INVALID_CREDENTIALS"

        bad_payload = client.post("/api/v1/auth/login", json={"email": "only-email"})
        assert bad_payload.status_code == 422
        assert bad_payload.json()["error"]["code"] == "VALIDATION_ERROR"


def test_full_platform_workflow_and_cross_tenant_isolation():
    with TestClient(app) as client:
        headers = _login_demo(client)

        me = client.get("/api/v1/auth/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["email"] == "admin@ecip.local"

        # Workspaces & Projects CRUD
        ws_list = client.get("/api/v1/workspaces", headers=headers)
        assert ws_list.status_code == 200
        new_ws = client.post("/api/v1/workspaces", headers=headers, json={"name": "QA Workspace", "description": "Testing"})
        assert new_ws.status_code == 201
        ws_id = new_ws.json()["id"]

        bad_proj = client.post("/api/v1/projects", headers=headers, json={"workspace_id": "missing", "name": "Nope"})
        assert bad_proj.status_code == 404

        new_proj = client.post("/api/v1/projects", headers=headers, json={"workspace_id": ws_id, "name": "Empty Project"})
        assert new_proj.status_code == 201
        empty_pid = new_proj.json()["id"]

        # Empty project search & impact handle gracefully with INSUFFICIENT_EVIDENCE
        empty_search = client.post(f"/api/v1/projects/{empty_pid}/search", headers=headers, json={"query": "anything"})
        assert empty_search.status_code == 200
        assert empty_search.json()["status"] == "INSUFFICIENT_EVIDENCE"

        empty_impact = client.post(f"/api/v1/projects/{empty_pid}/impact-analyses", headers=headers, json={"change_description": "Update auth"})
        assert empty_impact.status_code == 200
        assert empty_impact.json()["status"] == "INSUFFICIENT_EVIDENCE"

        assert client.get(f"/api/v1/projects/{empty_pid}/graph", headers=headers).json()["nodes"] == []
        assert client.get(f"/api/v1/projects/{empty_pid}/entities", headers=headers).json()["items"] == []
        assert client.get(f"/api/v1/projects/{empty_pid}/entities/e1/dependencies", headers=headers).json()["root"] is None

        empty_summary = client.get(f"/api/v1/projects/{empty_pid}/summary", headers=headers)
        assert empty_summary.status_code == 200
        assert empty_summary.json()["status"] == "INSUFFICIENT_EVIDENCE"

        empty_dict = client.get(f"/api/v1/projects/{empty_pid}/dictionary", headers=headers)
        assert empty_dict.status_code == 200
        assert empty_dict.json()["status"] == "INSUFFICIENT_EVIDENCE"

        # Seeded Payments Platform project
        projects = client.get("/api/v1/projects", headers=headers).json()["items"]
        pid = next(p["id"] for p in projects if p["name"] == "Payments Platform")

        ov = client.get(f"/api/v1/projects/{pid}/overview", headers=headers)
        assert ov.status_code == 200
        assert ov.json()["counts"]["entities"] >= 10

        proj_sum = client.get(f"/api/v1/projects/{pid}/summary", headers=headers)
        assert proj_sum.status_code == 200
        assert proj_sum.json()["status"] == "OK"
        assert len(proj_sum.json()["repositories"]) >= 1
        assert len(proj_sum.json()["highlights"]["services"]) >= 1

        # Connections
        assert client.get(f"/api/v1/projects/{pid}/connections", headers=headers).status_code == 200
        created_conn = client.post(
            f"/api/v1/projects/{pid}/connections",
            headers=headers,
            json={"provider": "github", "name": "Second GitHub"},
        )
        assert created_conn.status_code == 201
        assert client.get(f"/api/v1/projects/{pid}/repositories", headers=headers).status_code == 200

        # Local repository scan with real temporary files
        repo_dir = Path(tempfile.mkdtemp(prefix="ecip_local_repo_"))
        (repo_dir / "service.py").write_text("from os import path\ndef handle_order():\n    return True\n", encoding="utf-8")
        (repo_dir / "client.ts").write_text("export function fetchOrder() { return 1; }\n", encoding="utf-8")
        (repo_dir / "README.md").write_text("# Demo Service\nHandles order ingestion and client API integration.\n", encoding="utf-8")
        (repo_dir / "image.png").write_bytes(b"binary")

        bad_scan = client.post(
            f"/api/v1/projects/{pid}/repositories/scan-local",
            headers=headers,
            json={"full_name": "local/bad", "local_path": str(repo_dir / "does-not-exist")},
        )
        assert bad_scan.status_code == 400

        scan_res = client.post(
            f"/api/v1/projects/{pid}/repositories/scan-local",
            headers=headers,
            json={"full_name": "local/demo-svc", "local_path": str(repo_dir)},
        )
        assert scan_res.status_code == 202
        assert scan_res.json()["summary"]["files_scanned"] == 3
        assert scan_res.json()["summary"]["unsupported_files"] == 1

        # Verify summary picks up README excerpt for the scanned repository
        sum_after_scan = client.get(f"/api/v1/projects/{pid}/summary", headers=headers).json()
        scanned_repo_sum = next(r for r in sum_after_scan["repositories"] if r["full_name"] == "local/demo-svc")
        assert scanned_repo_sum["summary_source"] == "readme"
        assert "order ingestion" in scanned_repo_sum["summary"].lower()

        # Document upload, list, invalid format, and delete
        bad_doc = client.post(
            f"/api/v1/projects/{pid}/documents",
            headers=headers,
            files={"file": ("malware.exe", b"nope", "application/octet-stream")},
        )
        assert bad_doc.status_code == 400

        up_doc = client.post(
            f"/api/v1/projects/{pid}/documents",
            headers=headers,
            files={"file": ("notes.md", b"# Notes\nPayment retry policy details.", "text/markdown")},
        )
        assert up_doc.status_code == 201
        doc_id = up_doc.json()["id"]
        assert any(d["id"] == doc_id for d in client.get(f"/api/v1/projects/{pid}/documents", headers=headers).json()["items"])
        assert client.delete(f"/api/v1/documents/{doc_id}", headers=headers).status_code == 200
        assert client.delete(f"/api/v1/documents/{doc_id}", headers=headers).status_code == 404

        # Graph, Entities, Dependencies, Evidence
        g = client.get(f"/api/v1/projects/{pid}/graph", headers=headers)
        assert g.status_code == 200
        assert len(g.json()["nodes"]) >= 10

        ents = client.get(f"/api/v1/projects/{pid}/entities?entity_type=Service", headers=headers).json()["items"]
        assert len(ents) >= 1
        deps = client.get(f"/api/v1/projects/{pid}/entities/{ents[0]['entity_id']}/dependencies?max_depth=2", headers=headers)
        assert deps.status_code == 200

        assert client.get(f"/api/v1/projects/{pid}/evidence/ev_pay_charge", headers=headers).status_code == 200
        assert client.get(f"/api/v1/projects/{pid}/evidence/missing-ev", headers=headers).status_code == 404

        # Search (hit + miss)
        sr = client.post(f"/api/v1/projects/{pid}/search", headers=headers, json={"query": "payments charge"})
        assert sr.status_code == 200
        assert sr.json()["status"] == "OK"
        assert len(sr.json()["chunks"]) >= 1

        sr_empty = client.post(f"/api/v1/projects/{pid}/search", headers=headers, json={"query": "xyznonexistenttoken999"})
        assert sr_empty.status_code == 200
        assert sr_empty.json()["status"] == "INSUFFICIENT_EVIDENCE"

        # Impact analysis (resolved + unresolved + explicit target + history)
        imp = client.post(
            f"/api/v1/projects/{pid}/impact-analyses",
            headers=headers,
            json={"change_description": "Update POST /api/v1/payments/charge"},
        )
        assert imp.status_code == 200
        assert len(imp.json()["impacts"]) >= 1

        imp_target = client.post(
            f"/api/v1/projects/{pid}/impact-analyses",
            headers=headers,
            json={"change_description": "Refactor internals", "target_entity_id": ents[0]["entity_id"]},
        )
        assert imp_target.status_code == 200

        imp_miss = client.post(
            f"/api/v1/projects/{pid}/impact-analyses",
            headers=headers,
            json={"change_description": "zzz"},
        )
        assert imp_miss.status_code == 200
        assert imp_miss.json()["status"] == "INSUFFICIENT_EVIDENCE"

        assert len(client.get(f"/api/v1/projects/{pid}/impact-analyses", headers=headers).json()["items"]) >= 3

        # Jobs, Snapshots, Audit
        assert len(client.get(f"/api/v1/projects/{pid}/jobs", headers=headers).json()["items"]) >= 1
        assert len(client.get(f"/api/v1/projects/{pid}/graph-versions", headers=headers).json()["items"]) >= 2
        assert len(client.get("/api/v1/audit-events", headers=headers).json()["items"]) >= 1

        # Cross-tenant isolation: register second org (and test duplicate email)
        reg2 = client.post(
            "/api/v1/auth/register",
            json={
                "email": "other@tenant.local",
                "password": "password123",
                "display_name": "Other User",
                "organization_name": "Other Org",
            },
        )
        assert reg2.status_code == 201
        dup = client.post(
            "/api/v1/auth/register",
            json={
                "email": "other@tenant.local",
                "password": "password123",
                "display_name": "Dup",
                "organization_name": "Dup Org",
            },
        )
        assert dup.status_code == 409

        other_headers = {"Authorization": f"Bearer {reg2.json()['access_token']}"}
        denied = client.get(f"/api/v1/projects/{pid}/overview", headers=other_headers)
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "ACCESS_DENIED"

        # MCP lifecycle: create token, list tools, initialize, call all 4 tools, error cases, revoke
        tok_res = client.post("/api/v1/mcp-tokens", headers=headers, json={"label": "pytest"}).json()
        mcp_tok = tok_res["token"]
        mcp_headers = {"Authorization": f"Bearer {mcp_tok}"}
        assert len(client.get("/api/v1/mcp-tokens", headers=headers).json()["items"]) >= 1
        assert client.get("/mcp/tools", headers=mcp_headers).status_code == 200

        init_res = client.post("/mcp", headers=mcp_headers, json={"jsonrpc": "2.0", "id": 0, "method": "initialize"})
        assert init_res.status_code == 200
        assert init_res.json()["result"]["serverInfo"]["name"] == "ecip-mcp-local"

        tools_res = client.post("/mcp", headers=mcp_headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert len(tools_res.json()["result"]["tools"]) == 10

        dict_res = client.get(f"/api/v1/projects/{pid}/dictionary?max_terms=20", headers=headers)
        assert dict_res.status_code == 200
        assert dict_res.json()["status"] == "OK"

        for idx, (tool_name, args) in enumerate(
            [
                ("search_enterprise_context", {"project_id": pid, "query": "order.created.v1", "compact": True}),
                ("search_enterprise_context", {"project_id": pid, "query": "order", "path_prefix": "service.py", "compact": True, "prefer_impl": True}),
                ("get_dependencies", {"project_id": pid, "entity_id": ents[0]["entity_id"], "compact": True}),
                ("analyze_change_impact", {"project_id": pid, "change_description": "Please update the payments-service logic", "compact": True, "max_impacts": 10}),
                ("get_evidence", {"project_id": pid, "evidence_id": "ev_pay_charge", "max_chars": 120}),
                ("get_project_dictionary", {"project_id": pid, "max_terms": 20}),
                ("get_change_context", {"project_id": pid, "query": "handle_order", "include_snippets": True, "include_callers": True, "include_flow": True, "max_tokens": 1200}),
                ("get_file_outline", {"project_id": pid, "file_path": "service.py"}),
                ("find_callers", {"project_id": pid, "target": "payments-service", "include_indirect": True}),
                ("trace_execution_flow", {"project_id": pid, "start": "payments-service", "direction": "both", "max_depth": 3}),
                ("get_architecture_summary", {"project_id": pid, "max_repos": 10}),
            ],
            start=2,
        ):
            r = client.post(
                "/mcp",
                headers=mcp_headers,
                json={"jsonrpc": "2.0", "id": idx, "method": "tools/call", "params": {"name": tool_name, "arguments": args}},
            )
            assert r.status_code == 200
            assert r.json()["result"]["isError"] is False
            raw_text = r.json()["result"]["content"][0]["text"]
            assert ": " not in raw_text[:60]  # compact JSON separators
            payload = __import__("json").loads(raw_text)
            if tool_name == "search_enterprise_context" and payload.get("entities"):
                assert "tenant_id" not in payload["entities"][0]
                assert "canonical_key" not in payload["entities"][0]
            if tool_name == "get_dependencies" and payload.get("root"):
                assert "deps" in payload
                assert "tenant_id" not in payload["root"]
            if tool_name == "analyze_change_impact":
                assert "impacts" in payload
                assert "evidence" not in payload
                assert payload["status"] == "OK"
            if tool_name == "get_change_context":
                assert payload["status"] == "OK"
                assert any("service.py" in f["file"] for f in payload["files"])
            if tool_name == "get_file_outline":
                assert payload["status"] == "OK"
                assert any(s["name"] == "handle_order" for s in payload["symbols"])
            if tool_name == "find_callers":
                assert payload["status"] == "OK"
                assert "direct_callers" in payload
            if tool_name == "trace_execution_flow":
                assert payload["status"] == "OK"
                assert "flows" in payload
            if tool_name == "get_architecture_summary":
                assert payload["status"] == "OK"
                assert payload["totals"]["entities"] >= 10
                assert len(payload["repos"]) >= 1

        # Verify max_tokens truncation works on compact MCP calls
        tiny_ctx = client.post(
            "/mcp",
            headers=mcp_headers,
            json={
                "jsonrpc": "2.0",
                "id": 99,
                "method": "tools/call",
                "params": {
                    "name": "analyze_change_impact",
                    "arguments": {"project_id": pid, "change_description": "payments-service", "compact": True, "max_tokens": 80},
                },
            },
        )
        assert tiny_ctx.status_code == 200
        tiny_payload = __import__("json").loads(tiny_ctx.json()["result"]["content"][0]["text"])
        assert tiny_payload.get("truncated") is True

        # Cross-tenant MCP isolation on new tool
        other_mcp_tok = client.post("/api/v1/mcp-tokens", headers=other_headers, json={"label": "other"}).json()["token"]
        denied_mcp = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {other_mcp_tok}"},
            json={"jsonrpc": "2.0", "id": 100, "method": "tools/call", "params": {"name": "get_file_outline", "arguments": {"project_id": pid, "file_path": "service.py"}}},
        )
        assert denied_mcp.status_code == 403

        bad_tool = client.post(
            "/mcp",
            headers=mcp_headers,
            json={"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "drop_db", "arguments": {"project_id": pid}}},
        )
        assert bad_tool.status_code == 400

        bad_method = client.post("/mcp", headers=mcp_headers, json={"jsonrpc": "2.0", "id": 10, "method": "unknown/method"})
        assert bad_method.json()["error"]["code"] == -32601

        assert client.delete(f"/api/v1/mcp-tokens/{tok_res['id']}", headers=headers).status_code == 200
        revoked_check = client.get("/mcp/tools", headers=mcp_headers)
        assert revoked_check.status_code == 401


def test_python_scan_preserves_method_scopes_and_imports(tmp_path):
    (tmp_path / "checkout.py").write_text(
        "import json, os as operating\nimport json\nfrom pathlib import Path\n"
        "class Card:\n    def pay(self): pass\n"
        "class Cash:\n    async def pay(self): pass\n",
        encoding="utf-8",
    )
    with TestClient(app) as client:
        headers = _login_demo(client)
        workspace = client.get("/api/v1/workspaces", headers=headers).json()["items"][0]
        project = client.post("/api/v1/projects", headers=headers, json={
            "workspace_id": workspace["id"], "name": "Python Scope",
        }).json()
        base = f"/api/v1/projects/{project['id']}"
        scan = client.post(f"{base}/repositories/scan-local", headers=headers, json={
            "full_name": "local/checkout", "local_path": str(tmp_path),
        })
        assert scan.json()["summary"]["new_relationships"] == 7
        graph = client.get(f"{base}/graph", headers=headers).json()
        names = {node["display_name"] for node in graph["nodes"]}
        assert {"Card.pay", "Cash.pay", "json", "os", "pathlib"} <= names


def test_scan_resolves_direct_python_calls(tmp_path):
    (tmp_path / "billing").mkdir()
    (tmp_path / "billing/checkout.py").write_text(
        "from .fees import charge as pay\nimport billing.fees as fees\n"
        "def submit():\n    pay()\n    pay()\n"
        "async def checkout():\n    submit()\n    fees.charge()\n"
        "def callback(pay):\n    pay()\n"
        "def unknown(obj):\n    obj.charge()\n",
        encoding="utf-8",
    )
    (tmp_path / "billing/fees.py").write_text("def charge(): pass\n", encoding="utf-8")
    with TestClient(app) as client:
        headers = _login_demo(client)
        workspace = client.get("/api/v1/workspaces", headers=headers).json()["items"][0]
        project = client.post("/api/v1/projects", headers=headers, json={
            "workspace_id": workspace["id"], "name": "Call graph",
        }).json()
        base = f"/api/v1/projects/{project['id']}"
        scan = client.post(f"{base}/repositories/scan-local", headers=headers, json={
            "full_name": "local/billing", "local_path": str(tmp_path),
        })
        assert scan.json()["status"] == "COMPLETED"
        graph = client.get(f"{base}/graph", headers=headers).json()
        names = {node["entity_id"]: node["display_name"] for node in graph["nodes"]}
        calls = [edge for edge in graph["edges"] if edge["relationship_type"] == "CALLS"]
        assert len(calls) == 3
        assert {(names[e["source_entity_id"]], names[e["target_entity_id"]]) for e in calls} == {
            ("checkout", "submit"), ("checkout", "charge"), ("submit", "charge"),
        }
        assert all(e["verification_status"] == "INFERRED" and e["evidence_ids"] for e in calls)


def _scan_project(client, name):
    headers = _login_demo(client)
    workspace = client.get("/api/v1/workspaces", headers=headers).json()["items"][0]
    project = client.post("/api/v1/projects", headers=headers, json={
        "workspace_id": workspace["id"], "name": name,
    }).json()
    base = f"/api/v1/projects/{project['id']}"

    def scan(folder):
        response = client.post(base + "/repositories/scan-local", headers=headers, json={
            "full_name": "local/" + folder.name, "local_path": str(folder),
        })
        assert response.status_code == 202, response.text
        return response.json()["snapshot_id"]

    return base, headers, scan


def test_cross_repo_call_sites_and_rescans(tmp_path):
    api, lib, duplicate = [tmp_path / name for name in ("api", "lib", "duplicate")]
    for folder in (api, lib, duplicate):
        folder.mkdir()
    (api / "handler.py").write_text(
        "from provider import Client as Remote\n"
        "def submit():\n    client = Remote()\n    client.send()\n    client.send()\n"
        "def callback(client):\n    client.send()\n"
        "class Service:\n    def __init__(self): self.transport = Remote()\n"
        "    def run(self): self.transport.send()\n", encoding="utf-8")
    for folder in (lib, duplicate):
        (folder / "provider.py").write_text(
            "class Client:\n    def send(self): self.persist()\n    def persist(self): pass\n",
            encoding="utf-8")
    with TestClient(app) as client:
        base, headers, scan = _scan_project(client, "Cross repository")
        scan(api)
        scan(lib)
        graph = client.get(base + "/graph", headers=headers).json()
        ids = {n["display_name"]: n["entity_id"] for n in graph["nodes"]}
        assert any(e["source_entity_id"] == ids["handler.py"] and
                   e["target_entity_id"] == ids["provider.py"] for e in graph["edges"])

        def trace(name, incoming=False):
            path = f"{base}/entities/{ids[name]}/flow"
            assert client.get(path).status_code == 401
            return client.get(path, headers=headers, params={"incoming": incoming}).json()

        flow = trace("submit")
        assert flow["steps"][-1]["names"] == ["submit", "Client.send", "Client.persist"]
        assert sorted(ev["locator"]["line_start"] for ev in flow["evidence"].values()) == [2, 3, 4, 5]
        assert any(s["relation"] == "INSTANTIATES" and s["names"] == ["submit", "Client"]
                   for s in flow["steps"])
        callers = trace("Client.persist", True)["steps"]
        assert flow["steps"][-1]["names"] in [step["names"] for step in callers]
        assert trace("Service.run")["steps"][0]["names"] == ["Service.run", "Client.send"]
        assert not trace("callback")["steps"]
        scan(duplicate)
        assert not trace("submit")["steps"]
        (duplicate / "provider.py").unlink()
        scan(duplicate)
        assert trace("submit")["steps"]
        (lib / "provider.py").write_text("def replaced(): pass\n", encoding="utf-8")
        scan(lib)
        assert not trace("submit")["steps"]
        assert not client.get(base + "/entities?q=Client.persist", headers=headers).json()["items"]
        summary = client.get(base + "/summary", headers=headers).json()
        assert summary["languages"] == [{"language": "python", "files": 2}]


def test_snapshot_counts_and_mixed_parser_versions(tmp_path):
    from app.db.database import connect_db
    repo = tmp_path / "bulk"
    repo.mkdir()
    (repo / "many.py").write_text("def root(): pass\n" + "".join(
        f"def action{i}(): root()\n" for i in range(520)), encoding="utf-8")
    (repo / "web.ts").write_text("export function hello() {}\n", encoding="utf-8")
    with TestClient(app) as client:
        base, headers, scan = _scan_project(client, "Uncapped totals")
        snap = scan(repo)
        with connect_db() as db:
            db.execute("UPDATE graph_entities SET parser_version='old' WHERE graph_version_id=? AND entity_type='File'", (snap,))
        overview = client.get(base + "/overview", headers=headers).json()
        assert overview["stale_repositories"] == ["local/bulk"]
        assert overview["counts"]["entities"] == overview["active_snapshot"]["entity_count"] > 500
        assert overview["counts"]["relationships"] == overview["active_snapshot"]["relationship_count"] > 1000
        assert overview["counts"]["inferred_edges"] == 520
        summary = client.get(base + "/summary", headers=headers).json()
        assert {lang["language"] for lang in summary["languages"]} == {"python", "typescript"}
        assert str(overview["counts"]["relationships"]) in summary["overview"]
        assert client.get(base + "/graph", headers=headers).json()["truncated"]
        assert client.get(base + "/graph?q=action519", headers=headers).json()["nodes"]
        scan(repo)
        refreshed = client.get(base + "/overview", headers=headers).json()
        assert not refreshed["stale_repositories"]
        assert refreshed["counts"]["entities"] == overview["counts"]["entities"]


def test_class_callers_and_injected_factory(tmp_path):
    import json
    (tmp_path / "provider.py").write_text(
        "class Base:\n    def send(self): pass\n"
        "class Client(Base):\n    def run(self): super().send()\n"
        "class Override(Base):\n    def send(self): pass\n"
        "def provide(): return Client()\n", encoding="utf-8")
    (tmp_path / "consumer.py").write_text(
        "from provider import Client, Override, provide\nfrom fastapi import Depends\n"
        "def submit(service=Depends(provide)): service.send()\n"
        "def use_factory(): provide().run()\n"
        "class Job:\n    def __init__(self, api: Client): self.api = api\n"
        "    def execute(self): self.api.run()\n"
        "def custom(): Override().send()\n"
        "def unknown(api): api.send()\n", encoding="utf-8")
    with TestClient(app) as client:
        base, headers, scan = _scan_project(client, "Class callers")
        scan(tmp_path)
        graph = client.get(base + "/graph", headers=headers).json()
        names = {n["entity_id"]: n["display_name"] for n in graph["nodes"]}
        calls = {(names[e["source_entity_id"]], names[e["target_entity_id"]])
                 for e in graph["edges"] if e["relationship_type"] == "CALLS"}
        assert {("submit", "Base.send"), ("submit", "provide"), ("Client.run", "Base.send"),
                ("use_factory", "Client.run"), ("Job.execute", "Client.run"),
                ("custom", "Override.send")} <= calls
        assert ("custom", "Base.send") not in calls
        assert not any(a == "unknown" for a, _ in calls)

        def invoke(tool, **args):
            res = client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": tool, "arguments": {"project_id": base.split("/")[-1], **args}},
            })
            return json.loads(res.json()["result"]["content"][0]["text"])

        callers = invoke("find_callers", target="Client")
        assert callers["target"]["name"] == "Client"
        assert {c["from"] for c in callers["direct_callers"]} == {"provide", "Job.execute", "use_factory"}
        assert any(c["rel"] == "INSTANTIATES" for c in callers["direct_callers"])
        trace = invoke("trace_execution_flow", start="Client")
        assert any(f["chain"] == "Client.run -> Base.send" for f in trace["flows"])


def test_static_http_route_across_services(tmp_path):
    checkout, billing = tmp_path / "checkout", tmp_path / "billing"
    checkout.mkdir()
    billing.mkdir()
    (checkout / "client.py").write_text(
        "import requests as r\n"
        "def order(): r.post('https://billing.internal/charge')\n"
        "def other(): r.post('https://billing.invalid/charge')\n"
        "def wrong(): r.get('https://billing.internal/charge')\n", encoding="utf-8")
    (billing / "service.py").write_text(
        "@app.post('/charge')\ndef charge(): save()\ndef save(): pass\n", encoding="utf-8")
    with TestClient(app) as client:
        base, headers, scan = _scan_project(client, "HTTP service calls")
        scan(checkout)
        scan(billing)
        graph = client.get(base + "/graph", headers=headers).json()
        ids = {n["display_name"]: n["entity_id"] for n in graph["nodes"]}
        http = [e for e in graph["edges"] if e["relationship_type"] == "HTTP_CALLS"]
        assert len(http) == 1 and http[0]["source_entity_id"] == ids["order"]
        flow = client.get(f"{base}/entities/{ids['order']}/flow", headers=headers).json()
        assert flow["steps"][-1]["names"] == ["order", "charge", "save"]
        assert flow["steps"][0]["status"] == "INFERRED"
        (billing / "another.py").write_text("@app.post('/charge')\ndef duplicate(): pass\n", encoding="utf-8")
        scan(billing)
        assert not client.get(f"{base}/entities/{ids['order']}/flow", headers=headers).json()["steps"]


def test_class_flow_separates_modules_and_counts_singletons(tmp_path):
    for name in ("alpha", "beta"):
        (tmp_path / f"{name}.py").write_text(
            "class Adapter:\n    def run(self): pass\n"
            "client = Adapter()\n"
            f"def {name}(): client.run()\n"
            "def shadow(client): client.run()\n", encoding="utf-8")
    with TestClient(app) as client:
        base, headers, scan = _scan_project(client, "Scoped callers")
        scan(tmp_path)
        nodes = client.get(base + "/graph", headers=headers).json()["nodes"]
        root = next(n for n in nodes if n["display_name"] == "Adapter"
                    and n["attributes"]["path"] == "alpha.py")
        result = client.get(f"{base}/entities/{root['entity_id']}/flow?incoming=true",
                            headers=headers).json()
        assert {(s["relation"], tuple(s["names"])) for s in result["steps"]} == {
            ("INSTANTIATES", ("alpha.py", "Adapter")),
            ("CALLS", ("alpha", "Adapter.run")),
        }


def test_search_module_assignments_late_body_and_syntax_errors(tmp_path):
    (tmp_path / "settings.py").write_text("SDP_CLIENT = 42\n")
    (tmp_path / "broken.py").write_text("def invalid(\nwebhook_remediation_sdp")
    (tmp_path / "ticket.py").write_text("def run():\n" + "    pass\n" * 87 + "    submit_remediation_ticket()\n")
    with TestClient(app) as client:
        base, headers, scan = _scan_project(client, "File coverage")
        scan(tmp_path)
        for term, path in [("sdp_client", "settings.py"), ("webhook_remediation_sdp", "broken.py"),
                           ("submit_remediation_ticket", "ticket.py")]:
            result = client.post(base + "/search", headers=headers, json={"query": term}).json()
            assert any(c["file_path"] == path and term in c["excerpt"].lower()
                       for c in result["chunks"]), result


def test_frontend_relative_imports_and_rescan(tmp_path):
    import shutil
    import pytest
    if not shutil.which("node") or not (_ROOT / "frontend/node_modules/typescript").exists():
        pytest.skip("Requires Node and frontend dependencies")
    (tmp_path / "Overlay").mkdir()
    (tmp_path / "Overlay/index.ts").write_text("export {ticket} from '../ticket';")
    (tmp_path / "ticket.tsx").write_text("import config from './settings.json';")
    (tmp_path / "settings.json").write_text("{}")
    test = tmp_path / "History.test.tsx"
    test.write_text("import {ticket} from './Overlay'; // import './ticket'\n")
    with TestClient(app) as client:
        base, headers, scan = _scan_project(client, "Frontend links")

        def links():
            scan(tmp_path)
            graph = client.get(base + "/graph", headers=headers).json()
            names = {n["entity_id"]: n["display_name"] for n in graph["nodes"]}
            return {(names[e["source_entity_id"]], names[e["target_entity_id"]], e["relationship_type"])
                    for e in graph["edges"] if e["relationship_type"] != "CONTAINS"}

        expected = {("Overlay/index.ts", "ticket.tsx", "DEPENDS_ON"),
                    ("ticket.tsx", "settings.json", "DEPENDS_ON")}
        assert links() == expected | {("History.test.tsx", "Overlay/index.ts", "TESTS")}
        test.write_text("")
        assert links() == expected


def test_incremental_relink_coverage_and_retention(tmp_path):
    from app.db.database import connect_db
    from scripts.prune_snapshots import prune

    first, other = tmp_path / "first", tmp_path / "other"
    first.mkdir()
    other.mkdir()
    (first / "main.py").write_text("from provider import send\ndef start(): send()\n")
    (other / "main.py").write_text("x = 1\n")
    provider = first / "provider.py"
    provider.write_text("def send(): pass\n")
    with TestClient(app) as client:
        base, headers, scan = _scan_project(client, "Incremental")
        pinned = scan(first)
        assert scan(first) == pinned
        old = scan(other)
        assert scan(first) == old
        provider.write_text("def other(): pass\n")
        response = client.post(base + "/repositories/scan-local", headers=headers,
                               json={"full_name": "local/first", "local_path": str(first)}).json()
        assert response["summary"]["files_reused"] == 1
        assert response["summary"]["timing_ms"]["total"] > 0
        active = response["snapshot_id"]
        graph = client.get(base + "/graph", headers=headers).json()
        assert not any(e["relationship_type"] == "CALLS" for e in graph["edges"])
        overview = client.get(base + "/overview", headers=headers).json()
        assert overview["active_snapshot"]["coverage"] == {
            "files": 3, "distinct_paths": 2, "without_chunks": 0, "missing_sample": []}
        tenant, project = overview["project"]["tenant_id"], overview["project"]["id"]
        with connect_db() as db:
            db.execute("""INSERT INTO impact_analyses
                VALUES ('pin',?,?,?,'check',NULL,'{}','test','now')""", (tenant, project, pinned))
            db.commit()
            from app.services.stores import vector_repo
            if vector_repo._fts_enabled:
                for sid in (pinned, old, active):
                    vector_repo.ensure_fts_indexed(tenant, project, sid)
                db.execute("""INSERT INTO vector_chunks_fts(chunk_id,tenant_id,project_id,graph_version_id,text)
                              VALUES ('foreign','foreign',?,?, 'foreign')""", (project, old))
                db.commit()
            assert prune(db, tenant, project)["candidates"] == []
            preview = prune(db, tenant, project, 0)
            assert preview["candidates"] == [old]
            assert all(preview["rows"].values())
            if vector_repo._fts_enabled:
                assert preview["rows"]["vector_chunks_fts"] == preview["rows"]["vector_chunks"]
            assert prune(db, tenant, project, 0, True)["rows"] == preview["rows"]
            assert prune(db, tenant, project, 0)["candidates"] == []
            if vector_repo._fts_enabled:
                assert not db.execute("""SELECT 1 FROM vector_chunks_fts WHERE tenant_id=?
                                         AND graph_version_id=?""", (tenant, old)).fetchone()
                assert db.execute("""SELECT 1 FROM vector_chunks_fts WHERE tenant_id='foreign'
                                     AND graph_version_id=?""", (old,)).fetchone()
                for sid in (pinned, active):
                    assert db.execute("""SELECT 1 FROM vector_chunks_fts WHERE graph_version_id=?
                                         AND vector_chunks_fts MATCH 'send'""", (sid,)).fetchone()
            assert db.execute("SELECT COUNT(*) FROM graph_snapshots WHERE id IN (?,?)",
                              (active, pinned)).fetchone()[0] == 2
        provider.write_text("def send(): return True\n")
        scan(first)
        graph = client.get(base + "/graph", headers=headers).json()
        assert any(e["relationship_type"] == "CALLS" for e in graph["edges"])


def test_browser_call_to_backend_and_removal(tmp_path):
    import shutil
    import pytest
    if not shutil.which("node") or not (_ROOT / "frontend/node_modules/typescript").exists():
        pytest.skip("Requires Node and frontend dependencies")
    web, api = tmp_path / "web", tmp_path / "api"
    web.mkdir()
    api.mkdir()
    (web / "client.ts").write_text(
        "export function submit(){ return fetch('/ticket', {method:'POST'}) }\n"
        "export function read(){ return fetch('/ticket') }\n")
    (web / "form.tsx").write_text("import {submit as send} from './client'; export const save=()=>send()")
    route = api / "route.py"
    route.write_text("@app.post('/ticket')\ndef create(): pass\n")
    with TestClient(app) as client:
        base, headers, scan = _scan_project(client, "Browser calls")
        scan(web)
        scan(api)
        graph = client.get(base + "/graph", headers=headers).json()
        ids = {n["display_name"]: n["entity_id"] for n in graph["nodes"]}
        flow = client.get(f"{base}/entities/{ids['save']}/flow", headers=headers).json()
        assert flow["steps"][-1]["names"] == ["save", "submit", "create"]
        assert not client.get(f"{base}/entities/{ids['read']}/flow", headers=headers).json()["steps"]
        route.unlink()
        scan(api)
        assert not client.get(f"{base}/entities/{ids['submit']}/flow", headers=headers).json()["steps"]


def test_typescript_method_to_parameterized_route(tmp_path):
    import shutil
    import pytest
    if not shutil.which("node") or not (_ROOT / "frontend/node_modules/typescript").exists():
        pytest.skip("Requires Node and frontend dependencies")
    api, web = tmp_path / "api", tmp_path / "web"
    api.mkdir()
    web.mkdir()
    (api / "tickets.py").write_text("@app.get('/tickets/{ticket_id}')\ndef detail(): pass\n")
    (web / "client.ts").write_text(
        "export class Tickets { load(id: string) { return fetch(`/tickets/${id}?mode=full`) } }\n")
    (web / "page.ts").write_text(
        "import {Tickets} from './client'; const client = new Tickets();\n"
        "const refresh = () => client.load('123');\n"
        "export function show(){ return refresh() }\n")
    with TestClient(app) as client:
        base, headers, scan = _scan_project(client, "Class routes")
        scan(api)
        scan(web)
        graph = client.get(base + "/graph", headers=headers).json()
        ids = {n["display_name"]: n["entity_id"] for n in graph["nodes"]}
        flow = client.get(f"{base}/entities/{ids['show']}/flow?depth=4", headers=headers).json()
        assert flow["steps"][-1]["names"] == ["show", "refresh", "Tickets.load", "detail"]
        (api / "other.py").write_text("@app.get('/tickets/{id}')\ndef other(): pass\n")
        scan(api)
        assert not client.get(f"{base}/entities/{ids['Tickets.load']}/flow", headers=headers).json()["steps"]


def test_automatic_retention_backlog_and_busy_project(tmp_path, monkeypatch):
    from app.db.database import connect_db

    monkeypatch.delenv("ECIP_RETAIN_SNAPSHOTS", raising=False)
    with TestClient(app) as client:
        base, headers, scan = _scan_project(client, "Automatic retention")
        source = tmp_path / "service.py"

        def publish(i):
            source.write_text(f"def action(): return {i}\n")
            response = client.post(base + "/repositories/scan-local", headers=headers, json={
                "full_name": "local/" + tmp_path.name, "local_path": str(tmp_path)})
            assert response.status_code == 202
            return response.json()

        first = publish(0)
        assert first["summary"]["retention"]["status"] == "disabled"
        for i in range(1, 5):
            publish(i)
        monkeypatch.setenv("ECIP_RETAIN_SNAPSHOTS", "0")
        assert publish(5)["summary"]["retention"]["status"] == "disabled"
        monkeypatch.setenv("ECIP_RETAIN_SNAPSHOTS", "2")
        with connect_db() as db:
            db.execute("UPDATE ingestion_jobs SET status='RUNNING' WHERE id=?", (first["job_id"],))
        assert publish(6)["summary"]["retention"]["status"] == "deferred"
        with connect_db() as db:
            db.execute("UPDATE ingestion_jobs SET status='COMPLETED' WHERE id=?", (first["job_id"],))
        result = publish(7)
        assert result["summary"]["retention"]["removed"] == 2
        assert result["summary"]["retention"]["remaining"] == 3
        assert scan(tmp_path) == result["snapshot_id"]
        for i in range(8, 11):
            latest = publish(i)
        overview = client.get(base + "/overview", headers=headers).json()
        assert overview["retention"] == {"retained": 2, "pinned": 0, "keep": 2}
        assert overview["active_snapshot"]["id"] == latest["snapshot_id"]


def test_incremental_edits_match_forced_rebuild(tmp_path):
    from app.db.database import connect_db

    def contents(sid):
        with connect_db() as db:
            return [sorted(tuple(row) for row in db.execute(
                f"SELECT {fields} FROM {table} WHERE graph_version_id=?", (sid,)
            )) for table, fields in [
                ("graph_entities", "entity_id,display_name,entity_type,attributes_json"),
                ("graph_relationships", "source_entity_id,target_entity_id,relationship_type,verification_status"),
                ("vector_chunks", "file_path,symbol_fqn,line_start,line_end,text")]]

    for i in range(24):
        (tmp_path / f"mod{i}.py").write_text(f"def f{i}(): return {i}\n")
    (tmp_path / "entry.py").write_text("from mod0 import f0\ndef run(): return f0()\n")
    with TestClient(app) as client:
        base, headers, scan = _scan_project(client, "Incremental equivalence")
        scan(tmp_path)
        for count in (1, 5, 20):
            for i in range(count):
                (tmp_path / f"mod{i}.py").write_text(f"def changed{i}(): return {count}\n")
            if count == 20:
                (tmp_path / "mod21.py").unlink()
                (tmp_path / "mod22.py").rename(tmp_path / "renamed.py")
            request = {"full_name": "local/" + tmp_path.name, "local_path": str(tmp_path)}
            partial = client.post(base + "/repositories/scan-local", headers=headers, json=request).json()
            assert partial["summary"]["files_reused"] == 25 - count - (2 if count == 20 else 0)
            full = client.post(base + "/repositories/scan-local", headers=headers,
                               json={**request, "force": True}).json()
            assert full["summary"]["files_reused"] == 0
            assert contents(partial["snapshot_id"]) == contents(full["snapshot_id"])


def _named_links(client, base, headers):
    graph = client.get(base + "/graph", headers=headers).json()
    names = {n["entity_id"]: n["display_name"] for n in graph["nodes"]}
    return {(names[e["source_entity_id"]], names[e["target_entity_id"]], e["relationship_type"])
            for e in graph["edges"]}


def test_react_to_spring_and_java_dispatch(tmp_path):
    api, web = tmp_path / "java", tmp_path / "ui"
    api.mkdir()
    web.mkdir()
    (api / "Service.java").write_text("""
        package business;
        public class Service {
            public void save(String id) { persist(id); }
            public void persist(String id) {}
            public void persist() {}
        }
    """)
    (api / "Controller.java").write_text("""
        package example;
        import business.Service;
        @RequestMapping("/v1")
        class Controller {
            private Service service;
            @PostMapping("/tickets/{id}")
            void create(String id) { this.service.save(id); }
        }
    """)
    (web / "client.ts").write_text("""
        interface Api { send(id: string): void }
        export class Client implements Api {
            send(id: string) { return fetch(`/v1/tickets/${id}`, {method:'POST'}); }
        }
        const client: Api = new Client();
        export function submit(){ client.send("abc"); }
    """)
    (web / "App.tsx").write_text("""
        import {submit} from './client';
        export function Page() { useEffect(() => submit(), []); return null; }
        export function Button() { return <button onClick={submit}/>; }
    """)
    with TestClient(app) as client:
        base, headers, scan = _scan_project(client, "Browser to Spring")
        scan(web)
        scan(api)
        edges = _named_links(client, base, headers)
        assert ("Page", "submit", "CALLS") in edges
        assert ("Button", "submit", "CALLS") in edges
        assert ("submit", "Client.send", "CALLS") in edges
        assert ("Client.send", "Controller.create", "HTTP_CALLS") in edges
        assert ("Controller.create", "Service.save", "CALLS") in edges
        assert ("Service.save", "Service.persist", "CALLS") in edges


def test_gateway_and_router_prefix(tmp_path):
    import json
    web, api = tmp_path / "web", tmp_path / "backend"
    web.mkdir()
    api.mkdir()
    (web / "client.js").write_text("""
        export function ping() { return fetch('/v2/ping'); }
        export function detail(id) { return fetch(`/items/${id}`); }
        export function wrong() { return fetch('/ping'); }
    """)
    (api / "routes.py").write_text(
        "router = APIRouter(prefix='/v2')\n@router.get('/ping')\ndef status(): pass\ndef handler(event, ctx): pass\n")
    template = api / "template.json"
    template.write_text(json.dumps({"Resources": {"Item": {"Type": "AWS::Serverless::Function",
        "Properties": {"Handler": "routes.handler", "Events": {"Get": {"Type": "HttpApi",
            "Properties": {"Method": "GET", "Path": "/items/{item_id}"}}}}}}}))
    with TestClient(app) as client:
        base, headers, scan = _scan_project(client, "Gateway")
        scan(api)
        scan(web)

        def links():
            return {(src, dst) for src, dst, kind in _named_links(client, base, headers) if kind == "HTTP_CALLS"}

        assert links() == {("ping", "status"), ("detail", "handler")}
        template.unlink()
        scan(api)
        assert links() == {("ping", "status")}


def test_background_scan_job_and_storage_reuse(tmp_path, monkeypatch):
    from app.db.database import connect_db
    monkeypatch.setenv("ECIP_SCAN_ROOT", str(tmp_path))
    (tmp_path / "client.py").write_text("def start(): end()\ndef end(): pass\n")
    with TestClient(app) as client:
        base, headers, _ = _scan_project(client, "Background")
        url = base + "/repositories/scan-local"
        req = dict(full_name="local/bg", background=True, force=True, local_path=str(tmp_path))
        assert client.post(url, headers=headers, json={**req, "local_path": str(tmp_path.parent)}).status_code == 403
        counts = []
        for _ in range(2):
            response = client.post(url, headers=headers, json=req)
            assert response.status_code == 202 and response.json()["status"] == "QUEUED"
            path = base + "/jobs/" + response.json()["job_id"]
            assert client.get(path).status_code == 401
            job = client.get(path, headers=headers).json()
            assert job["status"] == "COMPLETED" and job["summary"]["snapshot_id"]
            with connect_db() as db:
                counts.append(tuple(db.execute(f"SELECT COUNT(*) FROM {table} WHERE project_id=?",
                                               (base.split("/")[-1],)).fetchone()[0]
                                    for table in ("source_evidence", "python_facts")))
        assert counts[0] == counts[1] and all(counts[0])
        (tmp_path / "client.py").write_text("def updated(): pass\n")
        scan_result = client.post(url, headers=headers, json={**req, "background": False}).json()
        assert scan_result["status"] == "COMPLETED"
        with connect_db() as db:
            assert db.execute("SELECT COUNT(*) FROM python_facts WHERE project_id=?",
                              (base.split("/")[-1],)).fetchone()[0] == 2


def test_failed_scan_releases_project_without_replacing_active(tmp_path, monkeypatch):
    from app.services import scan_cache
    from app.db.database import connect_db
    (tmp_path / "thing.py").write_text("def hello(): pass\n")
    with TestClient(app, raise_server_exceptions=False) as client:
        base, headers, scan = _scan_project(client, "Recoverable scan")
        active = scan(tmp_path)
        url = base + "/repositories/scan-local"
        request = dict(full_name="local/" + tmp_path.name, local_path=str(tmp_path), background=True)
        with monkeypatch.context() as change:
            def unavailable(*args):
                raise OSError("sample failure")
            change.setattr(scan_cache, "inventory", unavailable)
            job = client.post(url, headers=headers, json=request).json()["job_id"]
        assert client.get(base + "/jobs/" + job, headers=headers).json()["status"] == "FAILED"
        assert scan(tmp_path) == active
        with connect_db() as db:
            assert db.execute("SELECT status FROM graph_snapshots WHERE id=?", (active,)).fetchone()[0] == "PUBLISHED"
