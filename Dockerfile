FROM scratch AS vocabulary
FROM node:22-bookworm-slim AS ui
WORKDIR /ecip/frontend
COPY frontend/package*.json ./
RUN --mount=type=secret,id=ca,target=/run/secrets/ca if [ -f /run/secrets/ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/ca; fi; npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
WORKDIR /ecip
ENV PYTHONDONTWRITEBYTECODE=1 ECIP_DATA_DIR=/data ECIP_SCAN_ROOT=/sources ECIP_AUTO_SEED_DEMO=false
COPY backend/intelligence-api/requirements.txt ./
RUN --mount=type=secret,id=ca,target=/run/secrets/ca if [ -f /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi; pip install --no-cache-dir -r requirements.txt && mkdir /data /sources && chown 10001:10001 /data
ENV TIKTOKEN_CACHE_DIR=/ecip/token-cache
RUN --mount=from=ui,target=/ui --mount=type=bind,target=/src --mount=from=vocabulary,target=/vocabulary \
    mkdir -p "$TIKTOKEN_CACHE_DIR" && \
    if [ -f /vocabulary/cl100k_base.tiktoken ]; then \
      cp /vocabulary/cl100k_base.tiktoken "$TIKTOKEN_CACHE_DIR/9b5ad71b2ce5302211f9c61530b329a4922fc6a4"; \
    fi && \
    python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')" && \
    chmod -R a+rX "$TIKTOKEN_CACHE_DIR" && \
    mkdir -p frontend/node_modules frontend/scripts scripts && \
    cp /ui/usr/local/bin/node /usr/local/bin/ && \
    cp -r /ui/ecip/frontend/dist frontend/ && \
    cp -r /ui/ecip/frontend/node_modules/typescript frontend/node_modules/ && \
    cp /src/frontend/scripts/imports.cjs frontend/scripts/ && \
    cp -r /src/backend backend && cp /src/scripts/prune_snapshots.py scripts/ && \
    chmod -R a+rX /ecip/backend /ecip/frontend /ecip/scripts && \
    node -e "require('./frontend/node_modules/typescript')"
WORKDIR /ecip/backend/intelligence-api
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=20s --timeout=5s --start-period=10s CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=3)"]
CMD ["python","-m","uvicorn","app.container:app","--host","0.0.0.0","--port","8000"]
