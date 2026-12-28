"""Object Storage adapter interface + local filesystem implementation (replaces S3 locally)."""
from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from pathlib import Path


class ObjectStorageAdapter(ABC):
    @abstractmethod
    def put_object(self, key: str, data: bytes) -> tuple[str, str]:
        """Store bytes and return (storage_key, sha256_checksum)."""

    @abstractmethod
    def get_object(self, key: str) -> bytes: ...

    @abstractmethod
    def delete_object(self, key: str) -> None: ...


class LocalObjectStorageAdapter(ObjectStorageAdapter):
    """Stores uploaded documents safely under a tenant-prefixed local folder."""

    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, key: str) -> Path:
        normalized = key.lstrip("/").replace("\\", "/")
        if ".." in normalized.split("/"):
            raise ValueError("Invalid object storage key")
        target = (self.base_dir / normalized).resolve()
        if not str(target).startswith(str(self.base_dir)):
            raise ValueError("Object path escapes storage root")
        return target

    def put_object(self, key: str, data: bytes) -> tuple[str, str]:
        checksum = hashlib.sha256(data).hexdigest()
        target = self._safe_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return key, checksum

    def get_object(self, key: str) -> bytes:
        target = self._safe_path(key)
        if not target.exists():
            raise FileNotFoundError(key)
        return target.read_bytes()

    def delete_object(self, key: str) -> None:
        target = self._safe_path(key)
        if target.exists():
            target.unlink()
