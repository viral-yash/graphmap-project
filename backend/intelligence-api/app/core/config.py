"""Application configuration — local-first, environment-variable driven."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]  # backend/intelligence-api
PROJECT_ROOT = BASE_DIR.parents[1]  # project root
DATA_DIR = Path(os.getenv("ECIP_DATA_DIR", str(PROJECT_ROOT / "data")))

SQLITE_DB_PATH = Path(os.getenv("ECIP_DB_PATH", str(DATA_DIR / "ecip_local.db")))
OBJECT_STORE_DIR = Path(os.getenv("ECIP_OBJECT_STORE_DIR", str(DATA_DIR / "objects")))

# Security (local dev defaults — override via env before any shared deployment)
TOKEN_SECRET = os.getenv("ECIP_TOKEN_SECRET", "ecip-local-dev-secret-change-me-in-prod")
TOKEN_TTL_SECONDS = int(os.getenv("ECIP_TOKEN_TTL_SECONDS", "86400"))

# Retrieval guardrails (SRS Section 9.4)
DEFAULT_MAX_DEPTH = 3
IMPACT_MAX_DEPTH = 5
MAX_GRAPH_NODES = 200
MAX_GRAPH_EDGES = 400
MAX_SEARCH_RESULTS = 30
MAX_SCAN_FILES = int(os.getenv("ECIP_MAX_SCAN_FILES", "5000"))

# Store mode flags (future cloud/container swaps: postgres, neo4j, qdrant, s3)
GRAPH_STORE_BACKEND = os.getenv("ECIP_GRAPH_BACKEND", "local")
VECTOR_STORE_BACKEND = os.getenv("ECIP_VECTOR_BACKEND", "local")
OBJECT_STORE_BACKEND = os.getenv("ECIP_OBJECT_BACKEND", "local")
AUTO_SEED_DEMO = os.getenv("ECIP_AUTO_SEED_DEMO", "true").lower() == "true"

# Optional Java Control Plane URL (when set, Control Plane is authoritative for auth/tenants/projects)
CONTROL_PLANE_URL = os.getenv("ECIP_CONTROL_PLANE_URL", "").rstrip("/")

API_VERSION = "1.0.0"
PARSER_BUNDLE_VERSION = "parser-local-1.2"
