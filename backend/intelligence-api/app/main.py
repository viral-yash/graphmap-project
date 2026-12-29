"""ECIP Local Intelligence & API Server entrypoint (FastAPI + MCP).

Run locally:
  cd backend/intelligence-api
  .venv/Scripts/python.exe -m uvicorn app.main:app --reload --port 8000
"""
from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from pathlib import Path

# Ensure backend/ is on sys.path so `libs.*` imports resolve cleanly
_BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import router as api_v1_router
from app.core.config import API_VERSION, AUTO_SEED_DEMO, GRAPH_STORE_BACKEND, OBJECT_STORE_BACKEND, VECTOR_STORE_BACKEND
from app.core.exceptions import register_middleware_and_handlers
from app.core.logging_config import configure_logging
from app.db.database import connect_db, init_db
from libs.contracts.models import utc_now_iso
from app.mcp.server import mcp_router
from app.services.seed import seed_demo_data

configure_logging()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    # The local worker is in-process. Interrupted jobs cannot resume on restart.
    with connect_db() as db:
        db.execute("""UPDATE ingestion_jobs SET status='FAILED',error_code='SCAN_INTERRUPTED',completed_at=?
                      WHERE job_type='local_repo_scan' AND status IN ('QUEUED','RUNNING')""", (utc_now_iso(),))
        db.execute("""UPDATE graph_snapshots SET status='FAILED' WHERE status='BUILDING'
                      AND json_valid(source_manifest_json)
                      AND json_extract(source_manifest_json,'$.local_repo') IS NOT NULL""")
    if AUTO_SEED_DEMO:
        seed_demo_data()
    yield


app = FastAPI(
    title="ECIP — Enterprise Context Intelligence Platform (Local)",
    version=API_VERSION,
    description="Local-first API and MCP server for ECIP. No cloud services required.",
    lifespan=lifespan,
)

register_middleware_and_handlers(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_v1_router)
app.include_router(mcp_router)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "ecip-intelligence-api",
        "mode": "local",
        "version": API_VERSION,
        "backends": {
            "database": "sqlite (local)",
            "graph": GRAPH_STORE_BACKEND,
            "vector": VECTOR_STORE_BACKEND,
            "object_store": OBJECT_STORE_BACKEND,
        },
    }


@app.get("/ready")
def ready():
    return {"ready": True}
