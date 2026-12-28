# ECIP — Enterprise Context Intelligence Platform (Local-First Baseline)

Local-first implementation aligned with `Enterprise_Context_Intelligence_Platform_SRS.docx` and `Enterprise_Context_Intelligence_Platform_TADD.docx`.

> **Current Phase:** Local development only. **No cloud deployment** (AWS/ECS/RDS/S3/CDK) is configured yet.

## Folder Structure

```text
project/
├── frontend/                     # React + TypeScript + Vite web application
│   └── src/
│       ├── api/                  # REST API client wrapper
│       ├── components/           # Reusable UI components (GraphCanvas)
│       ├── types/                # Shared TypeScript interfaces
│       ├── App.tsx               # Main dashboard (Overview, Graph, Search, Impact, Sources, Jobs, Audit/MCP)
│       └── styles.css            # Design system
├── backend/                      # Completely separate backend directory
│   ├── intelligence-api/         # Python + FastAPI + MCP server (runs locally today)
│   │   ├── app/
│   │   │   ├── api/v1/           # REST API v1 routes + server-derived AccessContext auth
│   │   │   ├── core/             # Config & stdlib PBKDF2/HMAC security
│   │   │   ├── db/               # SQLite local schema (mirrors PostgreSQL TADD §7.2)
│   │   │   ├── mcp/              # Read-only MCP JSON-RPC 2.0 endpoint (/mcp)
│   │   │   ├── parsers/          # Python AST + Java/JS/TS/Doc structural extractors
│   │   │   └── services/         # Retrieval, GraphRAG, Impact Analysis, Demo Seed
│   │   └── requirements.txt
│   ├── control-plane/            # Java 21 / Spring Boot module placeholder (TADD ADR-001)
│   ├── ingestion-worker/         # Async worker placeholder (local scans run in-process)
│   └── libs/                     # Shared Python packages
│       ├── ontology/             # Canonical entities, relationships, statuses, RBAC roles
│       ├── contracts/            # Pydantic AccessContext, Evidence, ErrorEnvelope contracts
│       └── adapters/             # Pluggable interfaces (graph, vector, object storage)
├── infra/
│   └── local/                    # Optional docker-compose.yml (PostgreSQL, Neo4j, Qdrant, MinIO)
├── scripts/
│   └── start-local.ps1           # One-command Windows local startup
├── tests/
│   └── integration/              # Automated pytest verification (auth, isolation, graph, search, MCP)
└── docs/                         # Architecture decisions & API notes
```

## Quick Start (Local, No Docker Required)

### Option 1: One-command startup (Windows PowerShell)
```powershell
.\scripts\start-local.ps1
```

### Option 2: Manual startup
**Terminal 1 — Backend (FastAPI + MCP):**
```powershell
cd backend\intelligence-api
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```
- API Docs (Swagger): http://localhost:8000/docs
- Health Check: http://localhost:8000/health
- MCP Endpoint: `POST http://localhost:8000/mcp`

**Terminal 2 — Frontend (React + Vite):**
```powershell
cd frontend
npm.cmd run dev
```
- Web App: http://localhost:5173

## Demo Credentials
A synthetic **Acme Enterprise → Payments Platform** workspace is auto-seeded on first start:
- **Email:** `admin@ecip.local`
- **Password:** `ecip1234`

You can also register a new isolated organization/tenant directly on the login screen.

## Running Backend Tests
```powershell
backend\intelligence-api\.venv\Scripts\python.exe -m pytest tests -v
```
