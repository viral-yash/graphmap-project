"""ECIP Ingestion Worker (local placeholder aligned with TADD Section 11).

When running with SQS/Redis in a future containerized or cloud setup, this
worker polls queued ingestion jobs and executes the idempotent stages:
Accept -> Fetch -> Normalize -> Parse -> Resolve -> Stage -> Validate -> Publish.
"""
from __future__ import annotations

import logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("ecip.worker")


def main() -> None:
    logger.info("ECIP Ingestion Worker (local mode) ready.")
    logger.info("In local single-process mode, scans execute directly via intelligence-api.")


if __name__ == "__main__":
    main()
