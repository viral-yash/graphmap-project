"""Single-process local distribution with standalone auth and bundled UI."""
from fastapi.staticfiles import StaticFiles

from app.core.config import PROJECT_ROOT, TOKEN_SECRET
from app.main import app

if not TOKEN_SECRET.strip() or TOKEN_SECRET.startswith("ecip-local-dev-"):
    raise RuntimeError("Set ECIP_TOKEN_SECRET to a private random value")

app.mount("/", StaticFiles(directory=PROJECT_ROOT / "frontend/dist", html=True), name="ui")
