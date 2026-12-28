"""Global exception hierarchy & FastAPI error handlers (TADD Appendix A.4).

Every error response uses the stable ErrorEnvelope:
  { "error": { "code", "message", "correlation_id", "retryable" } }
without exposing stack traces, secrets, or unauthorized resource existence.
"""
from __future__ import annotations

import logging
import time
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.logging_config import correlation_id_var

logger = logging.getLogger("ecip.api")


class ECIPError(Exception):
    """Base domain exception with stable machine-readable error code."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 500,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable


def _envelope(code: str, message: str, retryable: bool = False, status_code: int = 500) -> JSONResponse:
    cid = correlation_id_var.get()
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "correlation_id": cid,
                "retryable": retryable,
            }
        },
        headers={"X-Correlation-ID": cid},
    )


def register_middleware_and_handlers(app: FastAPI) -> None:
    """Attach correlation-ID logging middleware and global exception handlers."""

    @app.middleware("http")
    async def request_logging_middleware(request: Request, call_next):
        cid = request.headers.get("X-Correlation-ID") or str(uuid.uuid4())
        token = correlation_id_var.set(cid)
        start = time.perf_counter()
        try:
            response = await call_next(request)
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            response.headers["X-Correlation-ID"] = cid
            logger.info(
                "http_request_completed",
                extra={
                    "component": "intelligence-api",
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                },
            )
            return response
        finally:
            correlation_id_var.reset(token)

    @app.exception_handler(ECIPError)
    async def ecip_error_handler(_request: Request, exc: ECIPError):
        logger.warning(
            "domain_error",
            extra={"component": "intelligence-api", "error_code": exc.code, "status_code": exc.status_code},
        )
        return _envelope(exc.code, exc.message, retryable=exc.retryable, status_code=exc.status_code)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException):
        if isinstance(exc.detail, dict):
            code = str(exc.detail.get("code", f"HTTP_{exc.status_code}"))
            message = str(exc.detail.get("message", "Request failed."))
        else:
            code = f"HTTP_{exc.status_code}"
            message = str(exc.detail)
        logger.warning(
            "http_exception",
            extra={"component": "intelligence-api", "error_code": code, "status_code": exc.status_code},
        )
        return _envelope(code, message, retryable=exc.status_code in (429, 502, 503, 504), status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, exc: RequestValidationError):
        fields = ", ".join(
            ".".join(str(p) for p in err.get("loc", []))
            for err in exc.errors()[:5]
        )
        logger.warning(
            "request_validation_failed",
            extra={"component": "intelligence-api", "error_code": "VALIDATION_ERROR", "status_code": 422},
        )
        return _envelope(
            "VALIDATION_ERROR",
            f"Invalid request payload ({fields}).",
            retryable=False,
            status_code=422,
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception):
        logger.error(
            "unhandled_exception",
            exc_info=exc,
            extra={"component": "intelligence-api", "error_code": "INTERNAL_ERROR", "status_code": 500},
        )
        return _envelope(
            "INTERNAL_ERROR",
            "An unexpected internal error occurred. Use correlation_id when contacting support.",
            retryable=False,
            status_code=500,
        )
